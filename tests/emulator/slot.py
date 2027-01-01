#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Kernel slot delivery on an already running emulator; only the SSH routing and its limits change.

    uv run tests/emulator/slot.py --port P --out RESULT.json plan|install|restore PACKAGE

The same production verbs as `xs kernel plan|install|restore a|b PACKAGE`, against the QEMU recovery image;
the slot is the one the package names.
The secondary restart after an install is tests/emulator/bootloader.py's `restart`.
"""
import argparse
import json
from pathlib import Path

import machine

from zlktr_services.delivery import slot


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('operation', choices=('plan', 'install', 'restore'))
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    with machine.controller(args.port):
        result = slot.plan(args.path) if args.operation == 'plan' else slot.write(args.path, args.operation)
    args.out.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
