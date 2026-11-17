#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Add an explicit bench netconsole target to a generated diagnostic config.

The command line extends U-Boot's tags without changing its saved environment.
This profile brings Ethernet up during kernel init and is for boot diagnosis,
not for measuring undisturbed factory application timing.
"""
import argparse
import ipaddress
import json
from pathlib import Path
import re


def settings(client, server, mac):
    client, server = str(ipaddress.IPv4Address(client)), str(ipaddress.IPv4Address(server))
    if client == server or not re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', mac):
        raise ValueError('invalid netconsole peer')
    words = f'initcall_debug ignore_loglevel loglevel=8 netconsole=6665@{client}/eth0,6666@{server}/{mac.lower()}'
    return {'CONFIG_NETCONSOLE': 'y', 'CONFIG_NETPOLL': 'y', 'CONFIG_NET_POLL_CONTROLLER': 'y',
            'CONFIG_CMDLINE_FROM_BOOTLOADER': 'n', 'CONFIG_CMDLINE_EXTEND': 'y',
            'CONFIG_CMDLINE_FORCE': 'n', 'CONFIG_CMDLINE': json.dumps(words),
            'CONFIG_LOCALVERSION': '"-xz-observe-netlog"',
            'CONFIG_PDJ_ENABLE_CONSOLE_OUTPUT': 'y'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--client', required=True)
    parser.add_argument('--server', required=True)
    parser.add_argument('--mac', required=True)
    args = parser.parse_args()
    text = args.config.read_text()
    if '# CONFIG_MTD_NAND_GPMI_NAND is not set' not in text.splitlines():
        parser.error('not the NAND-disabled observation profile')
    for key, value in settings(args.client, args.server, args.mac).items():
        text = re.sub(r'^(?:# )?' + key + r'(?:=.*| is not set)$', '', text, flags=re.M)
        text += '\n' + (f'# {key} is not set' if value == 'n' else f'{key}={value}')
    args.config.write_text(text + '\n')


if __name__ == '__main__':
    main()
