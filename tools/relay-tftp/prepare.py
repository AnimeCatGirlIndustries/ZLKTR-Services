#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Prepare pinned TFTP files locally; never connects to a host.

Procedure, artifact meanings and limits: docs/components/bench/spec/tftp-server.md.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

from unit_capture.stock_boot.bootenv import verify_capture
from unit_capture.stock_boot.uboot_cpu import IMAGE_SHA256
from images.slot import slotimg
from kernel.dts.drivers import devices
from tools.build import manifest as build_manifest
from tools.build import stamps
from tools.bench import hosts

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def built(record, build, path, data, allow_stale=False):
    """Refuse a build input the build manifest does not name with exactly these bytes."""
    try:
        name = path.resolve().relative_to(build.resolve()).as_posix()
    except ValueError:
        raise SystemExit(f'{path} is not under {build}: build inputs come from the build the manifest records')
    entries = [e for e in record['artifacts'] if e['path'] == name]
    if not entries:
        raise SystemExit(f'{name} is not in the build manifest')
    if entries[0]['sha256'] != digest(data):
        raise SystemExit(f'{name} differs from the build manifest: it was rebuilt since; run make manifest')
    # the manifest gives each artifact the state of the build that left it; a bundle's own manifest has none
    state = entries[0].get('state', stamps.CURRENT)
    if state != stamps.CURRENT and not allow_stale:
        raise SystemExit(f'{name} is {state} in the build manifest: rebuild it through make, or --allow-stale to publish it knowingly')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stock', type=Path, required=True)
    parser.add_argument('--kernel-dir', type=Path, help='the utility set: a kernel build directory; needs --initrd')
    parser.add_argument('--initrd', type=Path, help='the utility set: its root image; needs --kernel-dir')
    parser.add_argument('--slot', type=Path, help='a slot image (images/slot/slotimg.py) to publish as well; '
                        'it must fit what the stock environment reads of a slot')
    parser.add_argument('--manifest', type=Path, default=ROOT / 'build' / 'manifest.json',
                        help='the build manifest (tools/build/manifest.py) that names the build inputs')
    parser.add_argument('--allow-stale', action='store_true', help='publish an artifact whose build is not current, knowingly')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('--out must be new')
    if bool(args.kernel_dir) != bool(args.initrd):
        parser.error('--kernel-dir and --initrd go together: they are the utility set')
    if not (args.kernel_dir or args.slot):
        parser.error('nothing of ours to publish: give --slot, the utility set, or both')
    bench = hosts.load()
    verify_capture(args.stock, IMAGE_SHA256)
    inputs = {'stock-kernel': (args.stock / 'uImage-a', 'stock', '.uImage')}
    if args.kernel_dir:
        config = (args.kernel_dir / 'config').read_text()
        if 'CONFIG_DRM_ETNAVIV=y' not in config.splitlines():
            parser.error('the utility kernel must have Etnaviv built in')
        inputs |= {
            'utility-kernel': (args.kernel_dir / 'zImage', 'utility-kernel', '.zImage'),
            'hardware-tree': (args.kernel_dir / 'imx6q-xdj-xz.dtb', 'xz-hardware', '.dtb'),
            'emulator-tree': (args.kernel_dir / 'imx6q-xdj-xz-emu.dtb', 'xz-emulator', '.dtb'),
            'utility-root': (args.initrd, 'utility-root', '.cpio.gz'),
        }
    # Read all inputs before creating output. The stock file is the validated legacy
    # image; the utility parts are separate and do not constitute a U-Boot boot bundle.
    if args.slot:
        inputs['slot-image'] = (args.slot, 'slot', '.img')
    contents = {role: path.read_bytes() for role, (path, _, _) in inputs.items()}
    # every input but the stock capture is a build artifact: it must be the one the manifest names
    if not args.manifest.is_file():
        parser.error(f'{args.manifest} is missing: run make manifest after building')
    record_bytes = args.manifest.read_bytes()
    record = json.loads(record_bytes)
    for role, (path, _, _) in inputs.items():
        if role != 'stock-kernel':
            built(record, args.manifest.parent, path, contents[role], args.allow_stale)
    if args.slot:
        # the image a kernel slot holds: kernel spec, The slot image
        if len(contents['slot-image']) > slotimg.SLOT_READ:
            parser.error(f'the slot image is longer than the {slotimg.SLOT_READ} bytes the stock environment reads')
        slotimg.unpack(contents['slot-image'])
    utility = {}
    if args.kernel_dir:
        gpus = {
            role: [path for path, compatibles in devices(contents[role]) if 'vivante,gc' in compatibles]
            for role in ('hardware-tree', 'emulator-tree')
        }
        if not gpus['hardware-tree'] or set(gpus['hardware-tree']) <= set(gpus['emulator-tree']):
            parser.error('hardware tree must expose the additional Vivante cores disabled in the emulator')
        utility = {
            'kernel_version': (args.kernel_dir / 'version.txt').read_text().strip(),
            'kernel_config_sha256': digest(config.encode()),
            'gpu': {'CONFIG_DRM_ETNAVIV': 'y', 'enabled_nodes': gpus},
        }
    root = args.out / 'root' / 'xdj'
    root.mkdir(parents=True)
    files = {}
    for role, (_, prefix, suffix) in inputs.items():
        data = contents[role]
        sha = digest(data)
        name = f'{prefix}-{sha[:12]}{suffix}'
        (root / name).write_bytes(data)
        files[role] = {'file': f'xdj/{name}', 'bytes': len(data), 'sha256': sha}
    manifest = {
        'files': files,
        'build': {'source': record['source'], 'kernel_compiler': record['kernel_compiler'],
                  'manifest_sha256': digest(record_bytes)},
        'prepared_at': build_manifest.source(ROOT),
        'stock_capture_manifest_sha256': digest((args.stock / 'manifest.json').read_bytes()),
        **utility,
        'boundary': ('The slot image is what a kernel slot holds; no unit has booted one over TFTP. ' if args.slot else '')
                    + ('Utility components are separate zImage, DT and initramfs files. '
                       'The emulator DT is never for a physical deck. ' if args.kernel_dir else '')
                    + 'Publication and transfer do not prove U-Boot handoff or physical boot.',
    }
    data = (json.dumps(manifest, indent=2, sort_keys=True) + '\n').encode()
    manifest_name = f'manifest-{digest(data)[:12]}.json'
    (root / manifest_name).write_bytes(data)
    (args.out / 'SHA256SUMS').write_text(''.join(
        f'{digest(path.read_bytes())}  xdj/{path.name}\n' for path in sorted(root.iterdir())))
    # dnsmasq.conf is a template: the relay's address comes from .env (bench spec, Bench hosts)
    template = (HERE / 'dnsmasq.conf').read_text()
    config = template
    for name in ('BENCH_RELAY_ADDRESS', 'BENCH_TFTP_ADDRESS'):
        if config.count(f'@{name}@') != 1:
            parser.error(f'dnsmasq.conf: expected the @{name}@ placeholder once')
        config = config.replace(f'@{name}@', bench[name])
    if '@' in config:
        parser.error('dnsmasq.conf: a placeholder is left unfilled')
    (args.out / 'dnsmasq.conf').write_text(config)
    for name in ('xdj-tftp.init', 'install.sh'):
        shutil.copyfile(HERE / name, args.out / name)
    print(f'Prepared {root}: {len(files)} images/components; manifest xdj/{manifest_name}')


if __name__ == '__main__':
    main()
