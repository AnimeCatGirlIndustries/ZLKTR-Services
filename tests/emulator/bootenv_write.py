#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""`xs bootenv write`, on xzii's emulator, end to end: the write under our image, then the boot loader's own boot from it.

    XZII_BUILD=B XZII_COMMIT=C uv run tests/emulator/bootenv_write.py --stock CAPTURE --environment BLOCK --image IMAGE --out DIR

To wait for the emulator when another holds it, run it under the lease: the machines it starts go through.
    .venv/bin/xs lease run emulator --for 'bootenv write check' --wait 3600 -- uv run tests/emulator/bootenv_write.py ...

1. A NAND image is made holding BLOCK, a saved environment block of the controller (what it holds before the write).
2. IMAGE's kernel and root are started on the emulator, with xzii's emulator tree opened to full access and that
   NAND attached, and reached over SSH.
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

from tests.emulator import launch
from tests.emulator.machine import nand_image
from tests.emulator.machine import ssh as ssh_line

from xzii_services.delivery import bootenv
from xzii_services.image import uimage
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
    nand_image(nand, args.stock, before)
    port = launch.free_port()
    # IMAGE's own kernel and root, with xzii's emulator tree for the machine, opened to full access as a
    # utility image is
    kernel, _, root_data = uimage.parts(args.image.read_bytes())
    kernel_file, root, tree = args.out / 'zImage', args.out / 'root.cpio.gz', args.out / 'emulator-full-access.dtb'
    kernel_file.write_bytes(kernel)
    root.write_bytes(root_data)
    tree.write_bytes(uimage.full_access(launch.xzii(launch.EMU_DTB)[0].read_bytes()))
    mtdparts = next(word for word in (args.stock / 'cmdline.txt').read_text().split() if word.startswith('mtdparts='))
    # `dev`: the supervisor's development plan, which starts SSH
    machine = launch.Launch(smp=4, kernel=kernel_file, dtb=tree, initrd=root, nand_image=nand, ssh_port=port, restrict_net=True,
                            no_reboot=True, serial=f"file:{args.out / 'console.log'}",
                            append=f'console=ttymxc0,115200 loglevel=5 rdinit=/init ip=none dev {mtdparts}')
    environment = os.environ | {SSH_VARIABLE: json.dumps(ssh_line(port)), 'XS_STORE': str(args.out / 'store')}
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
                if process.poll() is not None:
                    # 75: the launcher's lease refused the start; its one line says who holds the emulator
                    raise SystemExit('the emulated machine did not start: ' + (args.out / 'qemu.stderr').read_text().strip()[-300:])
                if time.monotonic() > deadline:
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
