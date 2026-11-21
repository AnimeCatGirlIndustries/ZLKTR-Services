#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build a private stock observation image; never contacts the controller."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def mount(source, target, writable=False):
    return ['--mount', f'type=bind,source={source.resolve()},target={target}' + ('' if writable else ',readonly')]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('vendor', 'backup', 'dropbear', 'strace', 'settings', 'environment', 'authorized-keys', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=8)
    args = parser.parse_args()
    for name in ('vendor', 'backup', 'dropbear', 'strace', 'settings', 'environment', 'authorized_keys'):
        if not getattr(args, name).exists():
            parser.error('missing input: ' + name)
    args.out.mkdir(parents=True, exist_ok=False)
    recipe = ROOT / 'stock'
    image = 'xzii-stock-kbuild'
    with (args.out / 'container-build.log').open('wb') as log:
        subprocess.run(['docker', 'build', '--platform', 'linux/amd64', '-t', image, str(recipe)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    common = ['docker', 'run', '--rm', '--platform', 'linux/amd64', '--network', 'none']
    common += mount(recipe, '/recipe') + mount(args.out, '/out', True)
    with (args.out / 'build.log').open('wb') as log:
        subprocess.run(common + mount(args.vendor, '/vendor') + ['-e', f'JOBS={args.jobs}', image,
                       'sh', '/recipe/build_kernel.sh'], stdout=log, stderr=subprocess.STDOUT, check=True)
    with (args.out / 'shim-build.log').open('wb') as log:
        subprocess.run(common + [image, 'sh', '/recipe/build_shim.sh'], stdout=log, stderr=subprocess.STDOUT, check=True)
    root = common + mount(args.backup, '/backup')
    for source, target in ((args.dropbear, 'dropbear'), (args.strace, 'strace'), (args.settings, 'settings.tar'),
                           (args.environment, 'environment.txt'), (args.authorized_keys, 'authorized_keys')):
        root += mount(source, '/inputs/' + target)
    with (args.out / 'root-build.log').open('wb') as log:
        subprocess.run(root + [image, 'python3', '/recipe/build_root.py'],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    subprocess.run([sys.executable, '-m', 'stock.package', '--build', str(args.out.resolve())], cwd=ROOT, check=True)


if __name__ == '__main__':
    main()
