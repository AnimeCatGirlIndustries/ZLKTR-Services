#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""The network boot settings, on xzii's emulator, through the controller's own captured U-Boot.

    uv run tests/emulator/netboot.py --stock CAPTURE (--environment BLOCK | --nand IMAGE) --image IMAGE --out DIR [--no-server | --no-network]

A NAND image is made holding the environment `xs bootenv write netboot` would write (bootenv.netboot of
BLOCK, a saved environment block of the controller), and the captured U-Boot is started from it. With --nand, an existing NAND image is used as it is: one whose
environment was written by `xs bootenv write` (tests/emulator/bootenv_write.py).
QEMU's user network stands for the home network: a DHCP server whose answer names a boot server and
the file, and a TFTP server there. The addresses are documentation ones.

  (no option)    the loader takes its address, the server and the file's name from DHCP, fetches the image
                 and starts it; the image takes its own address by DHCP and answers over SSH
  --no-server    the file is not served: the loader must go on to the factory's boot from NAND
  --no-network   nothing answers at all: how long before the factory's boot from NAND
  --trial        the trial settings (bootenv.trial): the first power-on boots from the network and leaves
                 'trial spent' on the NAND; a second power-on from that NAND is the factory boot

Not shown here: the controller's own Ethernet switch and PHY, the real router's timing, the relay.
"""
import argparse
import ipaddress
import json
from pathlib import Path
import subprocess
import sys
import time

from emulator import launch
from images.nand import nandpack
from tests.e2e.stock_boot.rehearse_nand import ENV_AT, ENV_PARTITION, build_image
from tools.bench import unit_ssh
from xzii_services.delivery import bootenv
from xzii_services.delivery.tftp.server import BOOT_NAME
from xzii_services.util.redact import MAC

# RFC 5737: nobody's network
NETWORK = ipaddress.IPv4Network('192.0.2.0/24')
SERVER, CLIENT = '192.0.2.10', '192.0.2.60'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--stock', type=Path, required=True, help='a stock capture: u-boot.bin, mtd0, the kernel bank')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--environment', type=Path, help="a saved environment block of the controller (xs bootenv saves them)")
    source.add_argument('--nand', type=Path, help='a NAND image to start from as it is; it is not changed or removed')
    parser.add_argument('--image', type=Path, required=True, help='the image the fixed name serves')
    parser.add_argument('--no-server', action='store_true', help='the TFTP server is absent: the unit must fall back to the stock command')
    parser.add_argument('--no-network', action='store_true', help='nothing answers at all (no DHCP, no server): how long before the stock command')
    parser.add_argument('--trial', action='store_true', help='the trial settings; then a second power-on from the NAND it left')
    parser.add_argument('--expect-factory', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=240)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('--out must be new')
    args.out.mkdir(parents=True)
    if args.nand:
        nand = args.out / 'nand.img'
        nand.write_bytes(args.nand.read_bytes())
    else:
        make = bootenv.trial if args.trial else bootenv.netboot
        environment = make(bootenv.decode(args.environment.read_bytes()[:bootenv.SIZE]))
        nand = args.out / 'nand.img'
        build_image(nand, args.stock, bootenv.encode(environment).ljust(8 * bootenv.SIZE, b'\xff'))
    served = args.out / 'tftp' / BOOT_NAME
    served.parent.mkdir(parents=True)
    if not args.no_server:
        served.hardlink_to(args.image.resolve())
    port = launch.free_port()
    console = args.out / 'console.log'
    machine = launch.stock_uboot(args.stock / 'u-boot.bin', console, nand_image=nand)
    machine.smp = 4
    line = machine.argv()
    # the SoC's own Ethernet on a user network, in place of the launcher's `-net none`
    at = line.index('-net')
    assert line[at + 1] == 'none'
    if args.no_network:
        args.no_server = True
    else:
        line[at:at + 2] = ['-nic', f'user,net={NETWORK},host={SERVER},dhcpstart={CLIENT},tftp={(args.out / "tftp").resolve()},'
                               f'hostfwd=tcp:127.0.0.1:{port}-{CLIENT}:22,bootfile={BOOT_NAME}']
    marks = {'gave_up': 'Retry count exceeded', 'dhcp_bound': 'DHCP client bound', 'network': 'Using FEC0 device', 'tftp_started': 'TFTP from server',
             'tftp_done': 'Bytes transferred', 'image_checked': 'Verifying Checksum', 'kernel_started': 'Starting kernel',
             'fell_back': 'NAND read:'}
    record = {'started_from': 'a given NAND image' if args.nand else 'bootenv.netboot of the given environment', 'server_present': not args.no_server, 'marks': {}, 'passed': False}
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
                if args.expect_factory and 'fell_back' in record['marks']:
                    # the boot command is the factory's: the network is never touched
                    record['passed'] = not {'dhcp_bound', 'tftp_started'} & set(record['marks'])
                    break
                if args.no_server and 'fell_back' in record['marks']:
                    record['passed'] = 'kernel_started' not in record['marks'] or 'tftp_done' not in record['marks']
                    break
                if 'kernel_started' in record['marks'] and time.monotonic() - start > record['marks']['kernel_started'] + 15:
                    answer = subprocess.run(ssh + ['cat /proc/cmdline; ip -4 addr show eth0 | grep inet; cat /etc/utility/image'],
                                            capture_output=True, text=True, timeout=60)
                    if answer.returncode == 0:
                        record['ssh_seconds'] = round(time.monotonic() - start, 1)
                        # the controller's Ethernet address is on the command line: never recorded
                        record['ssh'] = [line.replace(CLIENT, '<the DHCP address>') for line in MAC.sub('<mac>', answer.stdout).splitlines()]
                        took_dhcp = CLIENT in answer.stdout
                        no_address_word = 'xzii.utility.address=' not in answer.stdout
                        record['passed'] = took_dhcp and no_address_word and 'tftp_done' in record['marks'] and 'dhcp_bound' in record['marks']
                        break
                time.sleep(1)
        finally:
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
            record['environment_after'] = environment_state(nand)
            if args.trial and record['passed']:
                kept = args.out / 'nand-after.img'
                kept.write_bytes(nand.read_bytes())
                second = subprocess.run([sys.executable, __file__, '--stock', str(args.stock), '--nand', str(kept), '--image', str(args.image),
                                         '--expect-factory', '--out', str(args.out / 'second')], capture_output=True, text=True)
                record['second_power_on'] = json.loads((args.out / 'second' / 'result.json').read_text()) if second.returncode in (0, 1) else {'passed': False}
                kept.unlink()
                record['passed'] = record['environment_after'] == 'trial spent' and record['second_power_on']['passed'] is True
            nand.unlink(missing_ok=True)
            (args.out / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps(record, indent=1))
    return 0 if record['passed'] else 1


def environment_state(nand):
    """What the environment on a NAND image is now (bootenv.state), read as the boot loader reads it: the first whole block."""
    data, _ = nandpack.unpack(str(nand), ENV_AT, ENV_PARTITION)
    for at in range(0, ENV_PARTITION, bootenv.SIZE):
        try:
            return bootenv.state(bootenv.decode(data[at:at + bootenv.SIZE]))
        except ValueError:
            continue
    return 'no environment'


if __name__ == '__main__':
    sys.exit(main())
