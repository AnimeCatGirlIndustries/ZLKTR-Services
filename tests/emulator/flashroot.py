#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The flash root's layout on an already running emulator; only the SSH routing and its limits change.

    uv run tests/emulator/flashroot.py --port P --out RESULT.json plan|install|update IMAGE
    uv run tests/emulator/flashroot.py --port P --out RESULT.json restore SAVED|SNAPSHOT [--plan]

The same production code as `xs flashroot`, against an emulated machine running a recovery image with the
flash-root table, on a copy of a NAND file (a copy: the machine writes it).
"""
import argparse
import json
from pathlib import Path

import machine

from zlktr_services.delivery import flashroot


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('operation', choices=('plan', 'install', 'update', 'restore'))
    parser.add_argument('path', type=Path)
    parser.add_argument('--plan', action='store_true', help='a restore up to its first write')
    args = parser.parse_args()
    with machine.controller(args.port):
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
