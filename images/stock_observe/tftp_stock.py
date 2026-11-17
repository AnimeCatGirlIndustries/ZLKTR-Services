#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Wrap the SHIPPED 3.0 kernel binary (the unit's own, from its NAND backup) and a ROOT_PROFILE=stock
root as the TFTP-only multi-image: nothing of the kernel is rebuilt, the root adds SSH before the application.

The kernel's built-in initramfs is unpacked first and this root over it, so this root's /init runs.
"""
import argparse
import json
from pathlib import Path
import shutil
import struct
import zlib

from images.identity import image_id
from images.slot import slotimg
from images.stock_observe.package import sha
from images.stock_observe.tftp import MIB, UBOOT_ADDRESS, board_entry
from images.utility.bundle import archive_files
from tools.bench import hosts

# beyond the unpacked kernel: its zero-initialised data (the rebuilt kernel's is 157 kB), and the
# moved decompressor's own data, heap and stack
BSS_ALLOWANCE, DECOMPRESSOR_ALLOWANCE = 512 * 1024, 128 * 1024


def shipped(partition):
    """(zImage, unpacked length, version line) of the legacy image at the start of a kernel partition."""
    magic, _, _, size, load, entry, crc = struct.unpack_from('>7I', partition)
    kernel = partition[64:64 + size]
    if magic != slotimg.IH_MAGIC or load != slotimg.KERNEL_ADDRESS or entry != load or zlib.crc32(kernel) != crc:
        raise ValueError('not the shipped kernel image')
    start = kernel.find(b'\x1f\x8b\x08')
    while start >= 0:
        stream = zlib.decompressobj(31)
        try:
            unpacked = stream.decompress(kernel[start:])
        except zlib.error:
            unpacked = b''
        if stream.eof and len(unpacked) > MIB:
            line = unpacked[unpacked.index(b'Linux version '):].split(b'\n')[0].decode()
            return kernel, len(unpacked), line
        start = kernel.find(b'\x1f\x8b\x08', start + 1)
    raise ValueError('no compressed kernel in the image')


def pack(kernel, unpacked, root):
    board_entry(kernel)
    moved_end = slotimg.KERNEL_ADDRESS + unpacked + BSS_ALLOWANCE + len(kernel) + DECOMPRESSOR_ALLOWANCE
    root_address = (max(moved_end, slotimg.LOAD_ADDRESS + 76 + len(kernel)) + MIB - 1) // MIB * MIB
    kernel_length = root_address - slotimg.LOAD_ADDRESS - 76
    if slotimg.KERNEL_ADDRESS + kernel_length > slotimg.LOAD_ADDRESS:
        raise ValueError('kernel copy would overlap the source TFTP image')
    payload = struct.pack('>3I', kernel_length, len(root), 0) + kernel.ljust(kernel_length, b'\0') + root + bytes(-len(root) % 4)
    if slotimg.LOAD_ADDRESS + 64 + len(payload) >= UBOOT_ADDRESS:
        raise ValueError('TFTP image would reach the resident bootloader')
    fields = [slotimg.IH_MAGIC, 0, 0, len(payload), slotimg.KERNEL_ADDRESS, slotimg.KERNEL_ADDRESS, zlib.crc32(payload),
              5, 2, 4, 0, b'xzii-stock-shipped']
    fields[1] = zlib.crc32(slotimg.HEADER.pack(*fields))
    image = slotimg.HEADER.pack(*fields) + payload
    if slotimg.unpack(image) != (kernel.ljust(kernel_length, b'\0'), root):
        raise ValueError('multi-image round trip failed')
    return image, {'load_address': slotimg.LOAD_ADDRESS, 'kernel_address': slotimg.KERNEL_ADDRESS, 'root_address': root_address,
                   'root_bytes': len(root), 'kernel_part_bytes': kernel_length, 'decompressor_bound': moved_end,
                   'image_end': slotimg.LOAD_ADDRESS + len(image)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--partition', type=Path, required=True, help='the corrected kernel partition of the NAND backup')
    parser.add_argument('--build', type=Path, required=True, help='the directory the stock root was built into')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('--out must be new')
    kernel, unpacked, version = shipped(args.partition.read_bytes())
    root = (args.build / 'initramfs.cpio.gz').read_bytes()
    files = archive_files(root)
    recipe = Path(__file__).parent
    if files.get('etc/rc.d/init.d/observe-early') != (recipe / 'early-base.sh').read_bytes():
        parser.error('root has a stale or missing early step')
    if 'observe-early' not in files['etc/rc.d/rc.conf'].decode().split('cfg_services="')[1].split('"')[0]:
        parser.error('the early step is not in the list rcS runs')
    for name in ('root/pdj/rbp', 'usr/sbin/dropbear', 'root/.ssh/authorized_keys', 'init', 'etc/observe/shipped-kernel'):
        if not files.get(name):
            parser.error('missing input: ' + name)
    release = version.split()[2]
    if (args.build / 'kernel-release').read_text().split() != [release]:
        parser.error('the root\'s modules are not the shipped kernel\'s')
    image, layout = pack(kernel, unpacked, root)
    output = args.out / 'root/xdj'
    output.mkdir(parents=True)
    image_name = f'stock-shipped-{sha(image)[:12]}.img'
    (output / image_name).write_bytes(image)
    record = {'files': {'slot-image': {'file': 'xdj/' + image_name, 'sha256': sha(image), 'bytes': len(image)}},
              'profile': 'xz-stock-shipped: the unit\'s own kernel binary with its flash driver; factory modules; SSH before the application',
              'image': image_id(kernel, b'', root), 'kernel_sha256': sha(kernel), 'kernel_version': version,
              'root_build_id': files['etc/observe/build-id'].decode().strip(),
              'transport': 'tftp-only; exceeds NAND slot read; never flash this image', 'layout': layout,
              'boot_environment_write': False}
    raw = (json.dumps(record, sort_keys=True, indent=2) + '\n').encode()
    (output / f'manifest-{sha(raw)[:12]}.json').write_bytes(raw)
    (args.out / 'SHA256SUMS').write_text(''.join(f'{sha(p.read_bytes())}  xdj/{p.name}\n' for p in sorted(output.iterdir())))
    service = Path(__file__).resolve().parents[2] / 'tools/relay-tftp'
    conf = (service / 'dnsmasq.conf').read_text()
    bench = hosts.load()
    for name in ('BENCH_RELAY_ADDRESS', 'BENCH_TFTP_ADDRESS'):
        conf = conf.replace('@' + name + '@', bench[name])
    (args.out / 'dnsmasq.conf').write_text(conf)
    for name in ('xdj-tftp.init', 'install.sh'):
        shutil.copyfile(service / name, args.out / name)
    print(json.dumps({'file': image_name, 'bytes': len(image), 'kernel': version, 'layout': {k: hex(v) for k, v in layout.items()}}))


if __name__ == '__main__':
    main()
