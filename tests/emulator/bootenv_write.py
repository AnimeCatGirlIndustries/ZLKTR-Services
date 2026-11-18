#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""`xs bootenv write`, on xzii's emulator, end to end: the write under our image, then the boot loader's own boot from it.

    uv run tests/emulator/bootenv_write.py --stock CAPTURE --environment BLOCK --image IMAGE --out DIR

1. A NAND image is made holding BLOCK, a saved environment block of the controller (what it holds before the write).
2. IMAGE's root is started on the emulator (xzii's test kernel and emulator tree) with that NAND attached, and
   reached over SSH.
3. `xs bootenv show`, `xs bootenv write netboot`, `xs bootenv show` are run against it: the same command,
   the same steps and the same tools (flash_erase, nandwrite, nanddump) as on the controller.
4. The machine is stopped. tests/emulator/netboot.py then starts the captured U-Boot from that same NAND image:
   it must take everything from DHCP, fetch IMAGE and start it.

Not shown here: the controller's own NAND chip and its driver's timing.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from emulator import launch
from images.slot import slotimg
from tests.e2e.stock_boot.rehearse_nand import build_image
from tools.bench import unit_ssh
from xzii_services.delivery import bootenv
from xzii_services.unit import SSH_VARIABLE

HERE = Path(__file__).resolve().parent
XS = [str(HERE.parents[1] / '.venv' / 'bin' / 'xs')]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--stock', type=Path, required=True, help='a stock capture: u-boot.bin, mtd0, the kernel bank')
    parser.add_argument('--environment', type=Path, required=True, help='a saved environment block of the controller')
    parser.add_argument('--image', type=Path, required=True, help='the image whose root runs the write, and which the network serves in step 4')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('--out must be new')
    args.out.mkdir(parents=True)
    before = args.environment.read_bytes()[:bootenv.SIZE]
    values = bootenv.decode(before)
    nand = args.out / 'nand.img'
    build_image(nand, args.stock, before.ljust(8 * bootenv.SIZE, b'\xff'))
    port = launch.free_port()
    root = args.out / 'root.cpio.gz'
    root.write_bytes(slotimg.unpack(args.image.read_bytes())[1])
    machine = launch.utility(args.out, port, initrd=root)
    machine.nand_image = nand
    # the partitions as the boot loader gives them to a kernel on the controller
    machine.append += ' ' + next(word for word in (args.stock / 'cmdline.txt').read_text().split() if word.startswith('mtdparts='))
    environment = os.environ | {SSH_VARIABLE: json.dumps(unit_ssh.emulated(port, args.out / 'known_hosts')), 'XS_STORE': str(args.out / 'store')}
    record = {'passed': False, 'steps': []}

    def xs(*words):
        done = subprocess.run(XS + list(words), env=environment, capture_output=True, text=True, timeout=300)
        record['steps'].append({'command': 'xs ' + ' '.join(words), 'exit': done.returncode, 'out': done.stdout.splitlines()[:12],
                                'err': done.stderr.splitlines()[:6]})
        print(f'$ xs {" ".join(words)}  -> exit {done.returncode}\n' + '\n'.join('    ' + line for line in (done.stdout + done.stderr).splitlines()[:12]), flush=True)
        return done

    with (args.out / 'qemu.stderr').open('wb') as stderr:
        process = subprocess.Popen(machine.argv(), stdout=subprocess.DEVNULL, stderr=stderr)
        try:
            deadline = time.monotonic() + 120
            while xs('unit', 'status').returncode:
                if time.monotonic() > deadline or process.poll() is not None:
                    raise SystemExit('the utility image did not answer over SSH on the emulator')
                record['steps'].pop()
                time.sleep(3)
            shown = xs('bootenv', 'show')
            written = xs('bootenv', 'write', 'netboot')
            after = xs('bootenv', 'show')
            again = xs('bootenv', 'write', 'netboot')
            record['write'] = {'before_is_other_or_stock': 'this is: netboot' not in shown.stdout,
                               'five_steps': all(f'{n}. ' in written.stdout for n in range(1, 6)) and written.returncode == 0,
                               'after_is_netboot': 'this is: netboot' in after.stdout,
                               'second_write_changes_nothing': 'nothing written' in again.stdout}
        finally:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
    saved = sorted((args.out / 'store' / 'bootenv').glob('*-before-*.bin'))
    record['write']['saved_block_is_what_was_there'] = bool(saved) and saved[0].read_bytes() == before
    record['write']['expected_environment'] = bootenv.sha256(bootenv.encode(bootenv.netboot(values)))
    boot = subprocess.run([sys.executable, str(HERE / 'netboot.py'), '--stock', str(args.stock), '--nand', str(nand), '--image', str(args.image),
                           '--out', str(args.out / 'boot')], capture_output=True, text=True)
    record['boot_from_the_written_nand'] = json.loads((args.out / 'boot' / 'result.json').read_text()) if (args.out / 'boot' / 'result.json').exists() else {'passed': False, 'error': boot.stderr[-400:]}
    record['passed'] = all(record['write'][key] is True for key in record['write'] if key != 'expected_environment') and record['boot_from_the_written_nand']['passed'] is True
    (args.out / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps({'write': record['write'], 'boot_from_the_written_nand': record['boot_from_the_written_nand']}, indent=1))
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
