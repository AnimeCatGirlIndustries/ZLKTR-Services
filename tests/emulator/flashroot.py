#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The flash root's layout on an already leased emulator; only SSH routing changes.

    uv run tests/emulator/flashroot.py --port P --out RESULT.json plan|install|update IMAGE
    uv run tests/emulator/flashroot.py --port P --out RESULT.json restore SAVED|SNAPSHOT [--plan]

The same production code as `xs flashroot`, against an emulated machine running a recovery image with the
flash-root table, on a copy of a NAND file (never the vault's own file: the machine writes it).
"""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from xzii_services import unit
from xzii_services.delivery import flashroot, remote


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('operation', choices=('plan', 'install', 'update', 'restore'))
    parser.add_argument('path', type=Path)
    parser.add_argument('--plan', action='store_true', help='a restore up to its first write')
    args = parser.parse_args()
    ssh = ['ssh', '-S', 'none', '-p', str(args.port), *unit.OPTIONS, 'root@127.0.0.1']
    with patch.object(unit, 'ssh', lambda named=False, fresh=False: ssh):
        if remote.target() != 'emulator':
            raise ValueError('the flash-root regression requires QEMU')
        if args.operation == 'plan':
            result = flashroot.plan(args.path)
        elif args.operation == 'install':
            result = flashroot.install(args.path)
        elif args.operation == 'update':
            result = flashroot.update(args.path)
        else:
            result = flashroot.restore(args.path, plan=True) if args.plan else {'restored': flashroot.restore(args.path)}
    args.out.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
