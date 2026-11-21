#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Put the shim in front of the built kernel and pin the private image's inputs."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess

from stock import shim
from stock.identity import image_id


def sha(data):
    return hashlib.sha256(data).hexdigest()


def kernel_reservation(elf):
    """Reserve ELF PT_LOAD memory extents, including alignment holes and BSS.

    GNU size's text+data+bss sum excludes load-image padding. Using that sum
    placed the first trial's initrd inside BSS. Keep another MiB of clearance
    and round the reservation up to a MiB for the decompressor handoff.
    """
    if elf[:6] != b'\x7fELF\x01\x01' or struct.unpack_from('<H', elf, 18)[0] != 40:
        raise ValueError('expected a little-endian ARM32 kernel ELF')
    offset = struct.unpack_from('<I', elf, 28)[0]
    stride, count = struct.unpack_from('<HH', elf, 42)
    if stride < 32 or offset + stride * count > len(elf):
        raise ValueError('invalid ELF program headers')
    loads = [struct.unpack_from('<8I', elf, offset + stride * i) for i in range(count)]
    loads = [p for p in loads if p[0] == 1]
    if not loads or any(p[4] > p[5] for p in loads):
        raise ValueError('invalid ELF load extents')
    span = max(p[2] + p[5] for p in loads) - min(p[2] for p in loads)
    mib = 1024 * 1024
    if not 0 < span < 128 * mib:
        raise ValueError('unexpected legacy kernel footprint')
    return span, ((span + mib + mib - 1) // mib) * mib


def kernel_memory(system_map):
    """What the unpacked kernel occupies with its zeroed data: from its first byte to _end.

    The first byte is the lower of _text and _stext: _stext on a 3.0 kernel, whose _text follows its
    init sections. Not kernel_reservation's extent, which begins at the start of memory, below the kernel.
    """
    symbols = {words[2]: int(words[0], 16) for words in map(str.split, system_map.splitlines())
               if len(words) == 3 and words[2] in ('_text', '_stext', '_end')}
    if set(symbols) != {'_text', '_stext', '_end'}:
        raise ValueError('System.map does not bound the kernel with _text, _stext and _end')
    size = symbols['_end'] - min(symbols['_text'], symbols['_stext'])
    if not 0 < size < 128 * 1024 * 1024:
        raise ValueError('System.map does not bound the kernel with _text, _stext and _end')
    return size


def carrier_tree(dtc='dtc'):
    """carrier.dts compiled: (the blob, the dtc that made it). The tree a stock image is packaged with."""
    tool = shutil.which(dtc)
    if not tool:
        raise SystemExit('the carrier tree needs dtc, as xs package does')
    # its /memory has no unit address, as U-Boot names the node it rewrites
    blob = subprocess.run([tool, '-I', 'dts', '-O', 'dtb', '-W', 'no-unit_address_vs_reg', str(Path(__file__).parent / 'carrier.dts')],
                          capture_output=True, check=True).stdout
    return blob, str(Path(tool).resolve())


def package_spec(release, provenance, inputs):
    """The `xs package` spec for a stock build's files: a FIT for loader B, and what `xs load` takes."""
    if not re.fullmatch('[A-Za-z0-9_.+-]+', release) or '"' in provenance or '\n' in provenance:
        raise ValueError('release or provenance cannot be written in a spec')
    text = f'schema = 2\nformat = "fit"\nprofile = "stock"\ntarget = "hardware"\nkernel_release = "{release}"\nprovenance = "{provenance}"\n'
    for role, name in (('kernel', 'zImage-shim'), ('dtb', 'carrier.dtb'), ('initrd', 'initramfs.cpio.gz'), ('system_map', 'System.map')):
        text += f'\n[inputs.{role}]\npath = "{name}"\nsha256 = "{inputs[name]}"\n'
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--dtc', default='dtc')
    args = parser.parse_args()
    build = args.build
    kernel = (build / 'zImage').read_bytes()
    root = (build / 'initramfs.cpio.gz').read_bytes()
    config = (build / 'kernel.config').read_text()
    for required in ('CONFIG_KEXEC=y', 'CONFIG_KPROBES=y', 'CONFIG_FTRACE=y',
                     'CONFIG_KPROBE_EVENT=y', 'CONFIG_USB_MON=y',
                     '# CONFIG_MTD_NAND_GPMI_NAND is not set'):
        if required not in config.splitlines():
            raise SystemExit('wrong profile: missing ' + required)
    span, size = kernel_reservation((build / 'vmlinux').read_bytes())
    # For loader B and kexec, which hand over a device tree: the same zImage behind the shim.
    memory = kernel_memory((build / 'System.map').read_text())
    (build / 'zImage-shim').write_bytes(shim.wrap((build / 'shim.bin').read_bytes(), kernel, memory))
    tree, dtc = carrier_tree(args.dtc)
    (build / 'carrier.dtb').write_bytes(tree)
    manifest = {
        'profile': 'xz-stock-observe-v1', 'image': image_id(kernel, b'', root),
        'memory_base': 0x10000000, 'memory_bytes': 0x40000000,
        'kernel_memory_bytes': size, 'elf_memory_bytes': span, 'physical_nand': False,
        'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        'source_note': 'Vendor XZ GPL 3.0.101 source; not asserted identical to the 2023 factory build.',
        'compiler': (build / 'compiler.txt').read_text().splitlines()[0],
        'kernel_release': next((build / 'modules/lib/modules').iterdir()).name,
        'root_inputs': json.loads((build / 'root-inputs.json').read_text()),
        'tools': {'dtc': {'path': dtc, 'sha256': sha(Path(dtc).read_bytes())}},
        'files': {}, 'recipe': {},
    }
    for name in ('zImage', 'shim.bin', 'zImage-shim', 'carrier.dtb', 'initramfs.cpio.gz', 'kernel.config',
                 'instrumentation.patch', 'build-compat.patch', 'Module.symvers', 'System.map', 'vmlinux'):
        data = (build / name).read_bytes()
        manifest['files'][name] = {'bytes': len(data), 'sha256': sha(data)}
    for path in sorted(Path(__file__).parent.iterdir()):
        if path.is_file():
            manifest['recipe'][path.name] = sha(path.read_bytes())
    (build / 'stock-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    (build / 'package.toml').write_text(package_spec(
        manifest['kernel_release'], f"stock.build at {manifest['source_commit']}, root {(build / 'root-build-id').read_text().strip()}",
        {name: record['sha256'] for name, record in manifest['files'].items()}))
    print(f'Stock observation image {manifest["image"]}: kernel {len(kernel)} B, root {len(root)} B')


if __name__ == '__main__':
    main()


def archive_files(compressed):
    """{path: bytes} of a gzip newc cpio archive, read without extracting anything."""
    raw = gzip.decompress(compressed)
    files, at = {}, 0
    while at + 110 <= len(raw):
        header = raw[at:at + 110]
        if header[:6] != b'070701':
            raise ValueError('not a newc cpio archive')
        fields = [int(header[i:i + 8], 16) for i in range(6, 110, 8)]
        size, namesize = fields[6], fields[11]
        end = at + 110 + namesize
        if not namesize or end > len(raw) or raw[end - 1] != 0:
            raise ValueError('truncated cpio name')
        name = raw[at + 110:end - 1].decode()
        if name == 'TRAILER!!!':
            return files
        if name.startswith('./'):
            name = name[2:]
        if name.startswith('/') or '..' in Path(name).parts or name in files:
            raise ValueError('unsafe or duplicate cpio name')
        at = (end + 3) & ~3
        if at + size > len(raw):
            raise ValueError('truncated cpio data')
        files[name] = raw[at:at + size]
        at = (at + size + 3) & ~3
    raise ValueError('missing cpio trailer')
