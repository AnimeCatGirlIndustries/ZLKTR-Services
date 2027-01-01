#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Production loader delivery on an already running emulator; only the SSH routing and its limits change.

    uv run tests/emulator/bootloader.py --port P --out RESULT.json [--writer FILE] capture|plan|install|restore|arm|restart PATH

The same production verbs as `xs bootloader ...`, against the QEMU recovery image, or with --writer a QEMU release
for copy 1; the loader copy is the one the nand-boot package names.
"""
import argparse
import json
from pathlib import Path

import machine

from zlktr_services.delivery import bootloader


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--mode', choices=('normal', 'secondary'), default='secondary')
    parser.add_argument('--writer', type=Path)
    parser.add_argument('operation', choices=('capture', 'plan', 'install', 'restore', 'arm', 'restart'))
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    with machine.controller(args.port):
        if args.operation in ('install', 'restore'):
            result = bootloader.write(args.path, args.operation, writer=args.writer)
        else:
            kwargs = {'mode': args.mode} if args.operation in ('arm', 'restart') else {'writer': args.writer} if args.operation == 'plan' else {}
            result = getattr(bootloader, args.operation)(args.path, **kwargs)
    args.out.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
