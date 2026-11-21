#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Production loader delivery on an already leased emulator; only SSH routing changes.

    uv run tests/emulator/bootloader.py --port P --out RESULT.json capture|plan|install|restore|arm|restart PATH

The same production verbs as `xs bootloader ...`, against the QEMU recovery image; the loader copy is the one
the nand-boot package names.
"""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from xzii_services import unit
from xzii_services.delivery import bootloader


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--mode', choices=('normal', 'secondary'), default='secondary')
    parser.add_argument('operation', choices=('capture', 'plan', 'install', 'restore', 'arm', 'restart'))
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    ssh = ['ssh', '-S', 'none', '-p', str(args.port), *unit.OPTIONS, 'root@127.0.0.1']
    with patch.object(unit, 'ssh', lambda named=False, fresh=False: ssh):
        if '(QEMU xdj-xz)' not in unit.text('cat /proc/device-tree/model'):
            raise ValueError('bootloader regression requires QEMU')
        if args.operation in ('install', 'restore'):
            result = bootloader.write(args.path, args.operation)
        else:
            kwargs = {'mode': args.mode} if args.operation in ('arm', 'restart') else {}
            result = getattr(bootloader, args.operation)(args.path, **kwargs)
    args.out.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
