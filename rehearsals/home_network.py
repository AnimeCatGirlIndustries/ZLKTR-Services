#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""The standing selection WITHOUT a bench subnet, rehearsed on xzii's emulator through the captured U-Boot.

    uv run rehearsals/home_network.py --stock CAPTURE --plan PLAN.json --image IMAGE --variant fixed|dhcp|router --out DIR

Two ways the unit's boot loader can take its own address on the home network:
  fixed   the plan as it is today, with home-network addresses in place of the bench subnet's
  dhcp    the loader's own DHCP client (`dhcp` with autoload off), then the same fetch from a named server
  router  nothing named at all: the loader's `dhcp` takes its address, the boot server and the file's name from the
          DHCP answer and fetches it; the environment holds no address and no name
In both the image's kernel command line carries no address: the image takes one by DHCP.
QEMU's user network stands for the home network (its DHCP server and a TFTP server at the server's address);
the addresses are documentation ones. What this does not show: the unit's switch and PHY, the real DHCP
server's timing, and the relay in the path.
"""
import argparse
import ipaddress
import json
from pathlib import Path
import subprocess
import sys
import time

from emulator import launch
from tests.e2e.stock_boot.rehearse_nand import build_image
from tools.bench import unit_ssh
from unit_capture.stock_boot.bootenv import ENV_SIZE, encode_environment
from unit_capture.stock_boot.persistent_plan import BOOTCMD, FILENAME, PREFIX

# RFC 5737: nobody's network
NETWORK = ipaddress.IPv4Network('192.0.2.0/24')
SERVER, CLIENT = '192.0.2.10', '192.0.2.60'
ORDER = ('server', 'client', 'mask', 'gateway', 'retry', 'verify', 'bootargs_base', 'args', 'ping', 'fetch', 'image', 'boot')


def staged(original, variant, server=SERVER, client=CLIENT, netmask=str(NETWORK.netmask), filename=FILENAME):
    """The environment a unit would be armed with: every stock variable kept, the try in its own namespace."""
    if any(key.startswith(PREFIX) for key in original):
        raise ValueError('the standing-selection namespace already exists in the original')
    steps = {
        'retry': 'setenv netretry no',
        'verify': 'setenv verify yes',
        # no address word: the image takes its own by DHCP
        'args': 'setenv bootargs ${bootargs} rdinit=/init ip=none xzii.utility.mac=${ethaddr} xzii.source=tftp',
        'ping': f'ping {server}',
        'fetch': f'tftpboot ${{loadaddr}} {server}:{filename}',
        'image': 'iminfo ${loadaddr}',
        'boot': 'bootm ${loadaddr}',
    }
    if variant == 'fixed':
        steps |= {'server': f'setenv serverip {server}', 'client': f'setenv ipaddr {client}',
                  'mask': f'setenv netmask {netmask}', 'gateway': 'setenv gatewayip 0.0.0.0'}
    elif variant == 'dhcp':
        # autoload off: `dhcp` binds an address and fetches nothing by itself; the server is then named,
        # since the DHCP server's own "next server" is not ours
        steps |= {'server': 'setenv autoload no', 'client': 'dhcp', 'mask': f'setenv serverip {server}',
                  'gateway': 'setenv gatewayip 0.0.0.0'}
    elif variant == 'router':
        # the DHCP answer carries the boot server and the file: `dhcp ADDRESS` fetches it there
        steps |= {'server': 'setenv autoload yes', 'client': 'setenv gatewayip 0.0.0.0', 'mask': 'setenv netretry no',
                  'gateway': 'setenv verify yes', 'ping': 'setenv verify yes', 'fetch': 'dhcp ${loadaddr}'}
    else:
        raise ValueError('variant is fixed, dhcp or router')
    additions = {PREFIX + name: value for name, value in steps.items()}
    additions[PREFIX + 'try'] = 'run ' + ' '.join(name if name in original else PREFIX + name for name in ORDER)
    result = original | additions | {'bootcmd': BOOTCMD}
    encode_environment(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--stock', type=Path, required=True, help='a stock capture: u-boot.bin, mtd0, the kernel bank')
    parser.add_argument('--plan', type=Path, required=True, help='a standing-selection plan.json: its "original" is the stock environment')
    parser.add_argument('--image', type=Path, required=True, help='the image the fixed name serves')
    parser.add_argument('--variant', choices=('fixed', 'dhcp', 'router'), required=True)
    parser.add_argument('--no-server', action='store_true', help='the TFTP server is absent: the unit must fall back to the stock command')
    parser.add_argument('--no-network', action='store_true', help='nothing answers at all (no DHCP, no server): how long before the stock command')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=240)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('--out must be new')
    args.out.mkdir(parents=True)
    original = json.loads(args.plan.read_text())['original']
    environment = staged(original, args.variant)
    (args.out / 'changes.json').write_text(json.dumps({k: v for k, v in environment.items() if original.get(k) != v}, indent=2) + '\n')
    nand = args.out / 'nand.img'
    build_image(nand, args.stock, encode_environment(environment).ljust(8 * ENV_SIZE, b'\xff'))
    root = args.out / 'tftp' / 'xdj'
    root.mkdir(parents=True)
    if not args.no_server:
        (root / 'boot.img').hardlink_to(args.image.resolve())
    port = launch.free_port()
    console = args.out / 'console.log'
    machine = launch.stock_uboot(args.stock / 'u-boot.bin', console, nand_image=nand)
    machine.smp = 4
    line = machine.argv()
    # the SoC's own Ethernet on a user network: this command line is to come from xzii's launcher
    # (a launch option its owner has offered); until then it is spliced in here
    at = line.index('-net')
    assert line[at + 1] == 'none'
    if args.no_network:
        args.no_server = True
    else:
        line[at:at + 2] = ['-nic', f'user,net={NETWORK},host={SERVER},dhcpstart={CLIENT},tftp={(args.out / "tftp").resolve()},'
                               f'hostfwd=tcp:127.0.0.1:{port}-{CLIENT}:22' + (f',bootfile={FILENAME}' if args.variant == 'router' else '')]
    marks = {'gave_up': 'Retry count exceeded', 'dhcp_bound': 'DHCP client bound', 'network': 'Using FEC0 device', 'tftp_started': 'TFTP from server',
             'tftp_done': 'Bytes transferred', 'image_checked': 'Verifying Checksum', 'kernel_started': 'Starting kernel',
             'fell_back': 'NAND read:'}
    record = {'variant': args.variant, 'server_present': not args.no_server, 'marks': {}, 'passed': False}
    ssh = [word if word != 'ConnectTimeout=8' else 'ConnectTimeout=20' for word in unit_ssh.emulated(port, args.out / 'known_hosts')]
    with (args.out / 'qemu.stderr').open('wb') as stderr:
        process = subprocess.Popen(line, stdout=subprocess.DEVNULL, stderr=stderr)
        try:
            start = time.monotonic()
            while time.monotonic() - start < args.seconds and process.poll() is None:
                text = console.read_text(errors='replace') if console.exists() else ''
                for name, needle in marks.items():
                    if name not in record['marks'] and needle in text:
                        record['marks'][name] = round(time.monotonic() - start, 1)
                if args.no_server and 'fell_back' in record['marks']:
                    record['passed'] = 'kernel_started' not in record['marks'] or 'tftp_done' not in record['marks']
                    break
                if 'kernel_started' in record['marks'] and time.monotonic() - start > record['marks']['kernel_started'] + 15:
                    answer = subprocess.run(ssh + ['cat /proc/cmdline; ip -4 addr show eth0 | grep inet; cat /etc/utility/image'],
                                            capture_output=True, text=True, timeout=60)
                    if answer.returncode == 0:
                        record['ssh_seconds'] = round(time.monotonic() - start, 1)
                        record['ssh'] = answer.stdout.splitlines()
                        took_dhcp = any(CLIENT in row for row in record['ssh'])
                        no_address_word = 'xzii.utility.address=' not in answer.stdout
                        record['passed'] = took_dhcp and no_address_word and 'tftp_done' in record['marks'] and \
                            (args.variant == 'fixed' or 'dhcp_bound' in record['marks'])
                        break
                time.sleep(1)
        finally:
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
            nand.unlink(missing_ok=True)
            (args.out / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps(record, indent=1))
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
