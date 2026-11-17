#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Wrap the stock observation build for the existing TFTP bootm entry.

This is a TFTP-only multi-image, not a NAND slot: its RAM filesystem exceeds
the stock seven-MiB NAND read. It contains no appended device tree. U-Boot
supplies the board ID, revision, memory, command line and initrd ATAGs.
"""
import argparse
import json
from pathlib import Path
import shutil
import struct
import zlib

from images.slot import slotimg
from images.stock_observe.package import board_entry, kernel_reservation, sha
from images.utility.bundle import archive_files
from tools.bench import hosts

MIB = 1024 * 1024
UBOOT_ADDRESS = 0x17800000


def pack(kernel, root, elf):
    board_entry(kernel)  # Validate the ordinary, unadapted ARM zImage header.
    span, _ = kernel_reservation(elf)
    # The 3.0 decompressor relocates itself beyond the unpacked kernel. Cover
    # the complete ELF extent, compressed image, heap/stack and alignment.
    moved_end = slotimg.KERNEL_ADDRESS + span + len(kernel) + MIB
    root_address = ((max(moved_end, slotimg.LOAD_ADDRESS + 76 + len(kernel))
                     + MIB - 1) // MIB) * MIB
    kernel_length = root_address - slotimg.LOAD_ADDRESS - 76
    if slotimg.KERNEL_ADDRESS + kernel_length > slotimg.LOAD_ADDRESS:
        raise ValueError('kernel copy would overlap the source TFTP image')
    payload = struct.pack('>3I', kernel_length, len(root), 0)
    payload += kernel.ljust(kernel_length, b'\0') + root + bytes(-len(root) % 4)
    if slotimg.LOAD_ADDRESS + 64 + len(payload) >= UBOOT_ADDRESS:
        raise ValueError('TFTP image would reach the resident bootloader')
    fields = [slotimg.IH_MAGIC, 0, 0, len(payload), slotimg.KERNEL_ADDRESS,
              slotimg.KERNEL_ADDRESS, zlib.crc32(payload), 5, 2, 4, 0,
              b'xzii-stock-observe']
    fields[1] = zlib.crc32(slotimg.HEADER.pack(*fields))
    image = slotimg.HEADER.pack(*fields) + payload
    unpacked_kernel, unpacked_root = slotimg.unpack(image)
    if unpacked_kernel != kernel.ljust(kernel_length, b'\0') or unpacked_root != root:
        raise ValueError('multi-image round trip failed')
    return image, {'load_address': slotimg.LOAD_ADDRESS,
                   'kernel_address': slotimg.KERNEL_ADDRESS,
                   'root_address': root_address, 'root_bytes': len(root),
                   'kernel_part_bytes': kernel_length, 'decompressor_bound': moved_end,
                   'image_end': slotimg.LOAD_ADDRESS + len(image)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('--out must be new')
    build = args.build
    manifest_bytes = (build / 'stock-manifest.json').read_bytes()
    manifest = json.loads(manifest_bytes)
    for name, expected in manifest['files'].items():
        data = (build / name).read_bytes()
        if len(data) != expected['bytes'] or sha(data) != expected['sha256']:
            parser.error('build manifest mismatch: ' + name)
    root = (build / 'initramfs.cpio.gz').read_bytes()
    files = archive_files(root)
    for name, source in [('etc/rc.d/init.d/observe-early', 'early.sh'),
                         ('usr/libexec/observe-network', 'network.sh'),
                         ('usr/sbin/observe-ssh', 'ssh.sh'),
                         ('usr/sbin/observe-start', 'start.sh')]:
        if files.get(name) != (Path(__file__).parent / source).read_bytes():
            parser.error('root has stale or missing ' + name)
    root_id = files['etc/observe/build-id'].decode().strip()
    for name in ('root/pdj/rbp', 'usr/sbin/dropbear', 'root/.ssh/authorized_keys', 'init'):
        if not files.get(name):
            parser.error('missing stock observation input: ' + name)
    image, layout = pack((build / 'zImage').read_bytes(), root, (build / 'vmlinux').read_bytes())
    output = args.out / 'root/xdj'
    output.mkdir(parents=True)
    image_name = f'stock-observe-{sha(image)[:12]}.img'
    (output / image_name).write_bytes(image)
    record = {
        'files': {'slot-image': {'file': 'xdj/' + image_name, 'sha256': sha(image), 'bytes': len(image)}},
        'transport': 'tftp-only; exceeds NAND slot read; never flash this image',
        'root_build_id': root_id, 'kernel_release': manifest['kernel_release'],
        'stock_manifest_sha256': sha(manifest_bytes), 'stock_build': manifest,
        'layout': layout, 'boot_environment_write': False,
        'ssh_policy': 'after factory apl_start returns and the 30-second capture freezes',
        'boundary': 'Checksums and layout do not establish physical boot. No device tree; native U-Boot ATAGs.',
    }
    raw = (json.dumps(record, sort_keys=True, indent=2) + '\n').encode()
    (output / f'manifest-{sha(raw)[:12]}.json').write_bytes(raw)
    (args.out / 'SHA256SUMS').write_text(''.join(
        f'{sha(p.read_bytes())}  xdj/{p.name}\n' for p in sorted(output.iterdir())))
    service = Path(__file__).resolve().parents[2] / 'tools/relay-tftp'
    conf = (service / 'dnsmasq.conf').read_text()
    bench = hosts.load()
    for name in ('BENCH_RELAY_ADDRESS', 'BENCH_TFTP_ADDRESS'):
        conf = conf.replace('@' + name + '@', bench[name])
    if '@' in conf:
        parser.error('unresolved service template')
    (args.out / 'dnsmasq.conf').write_text(conf)
    for name in ('xdj-tftp.init', 'install.sh'):
        shutil.copyfile(service / name, args.out / name)
    print(json.dumps({'file': image_name, 'bytes': len(image), 'root_build_id': root_id,
                      'layout': {k: hex(v) for k, v in layout.items()}}, indent=2))


if __name__ == '__main__':
    main()
