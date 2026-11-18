#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Package the board-specific kexec entry and pin the private image's inputs."""
import gzip
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess

from stock.identity import image_id

BOARD_ID = 3980
MAGIC = 0x016f2818


def legacy_atags(revision, serial=0, command=None, initrd=None):
    """U-Boot's legacy board identity and RAM bank, with optional boot payloads."""
    def tag(kind, words):
        return struct.pack('<' + 'I' * (len(words) + 2), len(words) + 2, kind, *words)
    if (revision & 0xffff00) != 0x63700:
        raise ValueError('expected the captured XZ REV_8/i.MX6Q system revision')
    data = tag(0x54410001, [0, 0, 0])  # CORE
    data += tag(0x54410002, [0x40000000, 0x10000000])  # MEM: size, base
    data += tag(0x54410007, [revision])
    data += tag(0x54410006, [serial & 0xffffffff, serial >> 32])
    if initrd is not None:
        data += tag(0x54420005, list(initrd))
    if command is not None:
        payload = command.encode() + b'\0'
        payload += b'\0' * (-len(payload) % 4)
        data += tag(0x54410009, list(struct.unpack('<' + 'I' * (len(payload) // 4), payload)))
    return data + bytes(8)


def board_entry(kernel):
    """Use one ARM zImage entry NOP to supply the legacy SabreSD board ID.

    ARM kexec inherits machine_arch_type from the outgoing DT kernel (usually
    0xffffffff). Its userspace loader cannot override r1. MOVW r1,#3980 runs
    before the decompressor saves r1. Header offsets and image size stay fixed.
    This image is exclusively for the XZ; the ordinary zImage stays unmodified.
    """
    if len(kernel) < 64 or struct.unpack_from('<I', kernel, 36)[0] != MAGIC:
        raise ValueError('not an ARM zImage')
    if kernel[:28] != struct.pack('<7I', *([0xe1a00000] * 7)):
        raise ValueError('unexpected ARM zImage entry: refusing to patch')
    instruction = 0xe3001000 | ((BOARD_ID & 0xf000) << 4) | (BOARD_ID & 0xfff)
    return struct.pack('<I', instruction) + kernel[4:]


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--cpuinfo', type=Path, required=True, help='captured stock /proc/cpuinfo, preserving its board revision')
    args = parser.parse_args()
    build = args.build
    kernel = board_entry((build / 'zImage').read_bytes())
    (build / 'kexec-zImage').write_bytes(kernel)
    root = (build / 'initramfs.cpio.gz').read_bytes()
    cpuinfo = args.cpuinfo.read_bytes()
    revisions = re.findall(r'^Revision\s*:\s*([0-9a-fA-F]+)\s*$', cpuinfo.decode(), re.M)
    serials = re.findall(r'^Serial\s*:\s*([0-9a-fA-F]+)\s*$', cpuinfo.decode(), re.M)
    if len(revisions) != 1 or len(serials) != 1:
        raise SystemExit('stock cpuinfo must contain one revision and serial')
    revision, serial = int(revisions[0], 16), int(serials[0], 16)
    atags = legacy_atags(revision, serial)
    (build / 'boot-atags.bin').write_bytes(atags)
    config = (build / 'kernel.config').read_text()
    for required in ('CONFIG_KEXEC=y', 'CONFIG_KPROBES=y', 'CONFIG_FTRACE=y',
                     'CONFIG_KPROBE_EVENT=y', 'CONFIG_USB_MON=y',
                     '# CONFIG_MTD_NAND_GPMI_NAND is not set'):
        if required not in config.splitlines():
            raise SystemExit('wrong profile: missing ' + required)
    span, size = kernel_reservation((build / 'vmlinux').read_bytes())
    manifest = {
        'profile': 'xz-stock-observe-v1', 'image': image_id(kernel, atags, root),
        'system_revision': revision, 'system_serial': serial, 'stock_cpuinfo_sha256': sha(cpuinfo),
        'board_id': BOARD_ID, 'memory_base': 0x10000000, 'memory_bytes': 0x40000000,
        'kernel_memory_bytes': size, 'elf_memory_bytes': span, 'physical_nand': False,
        'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        'source_note': 'Vendor XZ GPL 3.0.101 source; not asserted identical to the 2023 factory build.',
        'compiler': (build / 'compiler.txt').read_text().splitlines()[0],
        'kernel_release': next((build / 'modules/lib/modules').iterdir()).name,
        'root_inputs': json.loads((build / 'root-inputs.json').read_text()),
        'files': {}, 'recipe': {},
    }
    for name in ('zImage', 'kexec-zImage', 'boot-atags.bin', 'initramfs.cpio.gz', 'kernel.config',
                 'instrumentation.patch', 'build-compat.patch', 'Module.symvers', 'System.map', 'vmlinux'):
        data = (build / name).read_bytes()
        manifest['files'][name] = {'bytes': len(data), 'sha256': sha(data)}
    for path in sorted(Path(__file__).parent.iterdir()):
        if path.is_file():
            manifest['recipe'][path.name] = sha(path.read_bytes())
    (build / 'stock-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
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
