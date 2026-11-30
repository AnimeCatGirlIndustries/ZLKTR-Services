#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""The flash root's layout on an already leased emulator; only SSH routing changes.

    uv run tests/emulator/flashroot.py --port P --out RESULT.json plan|install IMAGE
    uv run tests/emulator/flashroot.py --port P --out RESULT.json restore BEFORE

The same production code as `xs flashroot`, against an emulated machine running a utility image with the
flash-root table, on a copy of a NAND file (never the vault's own file: the machine writes it).
"""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from xzii_services import unit
from xzii_services.delivery import flashroot


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('operation', choices=('plan', 'install', 'restore'))
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    ssh = ['ssh', '-S', 'none', '-p', str(args.port), *unit.OPTIONS, 'root@127.0.0.1']
    with patch.object(unit, 'ssh', lambda named=False, fresh=False: ssh):
        if '(QEMU xdj-xz)' not in unit.text('cat /proc/device-tree/model'):
            raise ValueError('the flash-root regression requires QEMU')
        if args.operation == 'plan':
            result = flashroot.plan(args.path)
        elif args.operation == 'install':
            result = flashroot.install(args.path)
        else:
            result = {'restored': flashroot.restore(args.path)}
    args.out.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
