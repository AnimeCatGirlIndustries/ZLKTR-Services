#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Put the shim in front of the built kernel and pin the private image's inputs."""
import argparse
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess

from stock import shim
from xzii_services.image import zimage
from xzii_services.util.hashing import sha256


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
    text = f'schema = 2\nprofile = "stock"\ntarget = "hardware"\nkernel_release = "{release}"\nprovenance = "{provenance}"\n'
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
    memory = zimage.memory((build / 'System.map').read_text())
    (build / 'zImage-shim').write_bytes(shim.wrap((build / 'shim.bin').read_bytes(), kernel, memory))
    tree, dtc = carrier_tree(args.dtc)
    (build / 'carrier.dtb').write_bytes(tree)
    manifest = {
        'profile': 'xz-stock-observe-v1',
        'memory_base': 0x10000000, 'memory_bytes': 0x40000000,
        'kernel_memory_bytes': size, 'elf_memory_bytes': span, 'physical_nand': False,
        'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        'source_note': 'Vendor XZ GPL 3.0.101 source; not asserted identical to the 2023 factory build.',
        'compiler': (build / 'compiler.txt').read_text().splitlines()[0],
        'kernel_release': next((build / 'modules/lib/modules').iterdir()).name,
        'root_inputs': json.loads((build / 'root-inputs.json').read_text()),
        'tools': {'dtc': {'path': dtc, 'sha256': sha256(Path(dtc).read_bytes())}},
        'files': {}, 'recipe': {},
    }
    for name in ('zImage', 'shim.bin', 'zImage-shim', 'carrier.dtb', 'initramfs.cpio.gz', 'kernel.config',
                 'instrumentation.patch', 'build-compat.patch', 'Module.symvers', 'System.map', 'vmlinux'):
        data = (build / name).read_bytes()
        manifest['files'][name] = {'bytes': len(data), 'sha256': sha256(data)}
    for path in sorted(Path(__file__).parent.iterdir()):
        if path.is_file():
            manifest['recipe'][path.name] = sha256(path.read_bytes())
    (build / 'stock-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    (build / 'package.toml').write_text(package_spec(
        manifest['kernel_release'], f"stock.build at {manifest['source_commit']}, root {(build / 'root-build-id').read_text().strip()}",
        {name: record['sha256'] for name, record in manifest['files'].items()}))
    # the image's identity is the one `xs package` gives it, from package.toml
    print(f'Stock observation build: kernel {len(kernel)} B, root {len(root)} B; package it with xs package {build / "package.toml"}')


if __name__ == '__main__':
    main()
