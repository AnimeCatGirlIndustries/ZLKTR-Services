#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Wrap a base-profile build (kernel-base.config, ROOT_PROFILE=base) as the TFTP-only multi-image.

The same layout as tftp.py (the root clear of the unpacked kernel and its decompressor), without
the observation profile's checks: this image has no kexec, no tracing and starts SSH early.
"""
import argparse
import json
from pathlib import Path
import shutil

from images.identity import image_id
from images.stock_observe.package import sha
from images.stock_observe.tftp import pack
from images.utility.bundle import archive_files
from tools.bench import hosts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--tracing', action='store_true', help='the kernel is the observation build (tracing, the bus hooks)')
    args = parser.parse_args()
    if args.out.exists():
        parser.error('--out must be new')
    build = args.build
    config = (build / 'kernel.config').read_text().splitlines()
    kernel_kind = ('CONFIG_FTRACE=y', 'CONFIG_EVENT_TRACING=y') if args.tracing else ('# CONFIG_KEXEC is not set', '# CONFIG_FTRACE is not set')
    for required in kernel_kind + ('# CONFIG_MTD_NAND_GPMI_NAND is not set', 'CONFIG_BLK_DEV_INITRD=y'):
        if required not in config:
            parser.error('not the base profile: ' + required)
    kernel, root = (build / 'zImage').read_bytes(), (build / 'initramfs.cpio.gz').read_bytes()
    files = archive_files(root)
    recipe = Path(__file__).parent
    if files.get('etc/rc.d/init.d/observe-early') != (recipe / 'early-base.sh').read_bytes():
        parser.error('root has a stale or missing early step')
    rc = files['etc/rc.d/rc.conf'].decode()
    if 'observe-early' not in rc.split('cfg_services="')[1].split('"')[0]:
        parser.error('the early step is not in the list rcS runs')
    for name in ('root/pdj/rbp', 'usr/sbin/dropbear', 'root/.ssh/authorized_keys', 'init'):
        if not files.get(name):
            parser.error('missing input: ' + name)
    image, layout = pack(kernel, root, (build / 'vmlinux').read_bytes())
    output = args.out / 'root/xdj'
    output.mkdir(parents=True)
    image_name = f'stock-{"capture" if args.tracing else "base"}-{sha(image)[:12]}.img'
    (output / image_name).write_bytes(image)
    record = {'files': {'slot-image': {'file': 'xdj/' + image_name, 'sha256': sha(image), 'bytes': len(image)}},
              'profile': ('xz-stock-capture: the observation kernel (tracing, bus hooks), no NAND driver; bus tracing and SSH before the application'
                          if args.tracing else
                          'xz-stock-base: vendor configuration, no kexec, no tracing, no NAND driver; SSH before the application'),
              'image': image_id(kernel, b'', root), 'kernel_release': next((build / 'modules/lib/modules').iterdir()).name,
              'root_build_id': files['etc/observe/build-id'].decode().strip(),
              'compiler': (build / 'compiler.txt').read_text().splitlines()[0],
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
    print(json.dumps({'file': image_name, 'bytes': len(image), 'layout': {k: hex(v) for k, v in layout.items()}}))


if __name__ == '__main__':
    main()
