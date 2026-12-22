#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The kexec regression on an emulated controller, run from here: start a machine on a utility kernel and root,
load each image given in turn through the production `xs load` path (load.py), and stop the machine.

    uv run tests/emulator/kexec_run.py --emulator TAG --kernel DIR --initrd ROOT --out RESULT IMAGE...

DIR is a kernel store entry's utility variant (zImage and imx6q-xdj-xz-emu.dtb), ROOT a utility root's
initramfs, each IMAGE a recovery FIT or package. The first load starts from the utility image; each later one from the recovery image the
previous load started: the utility-to-recovery hand-over and the recovery-to-recovery regression. Under a supervisor
the hand-over is its restart (the program, the services and the storage let go, then the loaded kernel by kexec);
without one, kexec -e. The first kernel's tree is given an Ethernet address, as the loader gives the unit's at every
start, and each load must carry it to the next kernel; the machine's console is kept beside the result. The machine takes the emulator lease itself
(zlktr-emu waits up to --wait seconds for a place). Its NAND is blank, or --nand CELLS: a copy of a chip (a laid-out
flash root, which an attaching utility image mounts, so the handoff must release its volumes).
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import load  # noqa: E402

from zlktr_services.util.store import build  # noqa: E402

CHECKOUT = Path(__file__).resolve().parents[2]
ADDRESS = bytes.fromhex('020000000001')


def emulator(tag):
    """The emulator's command: a tagged entry of the build store's emulator/ (--emulator TAG), or the executable
    ZLKTR_EMU names; never a checkout's. Its starts get this checkout's directory in ZLKTR_SERVICES_DIR."""
    if tag:
        return build() / 'emulator' / tag / '.venv' / 'bin' / 'zlktr-emu'
    if os.environ.get('ZLKTR_EMU'):
        return Path(os.environ['ZLKTR_EMU'])
    raise SystemExit('name the emulator: --emulator TAG (the build store\'s emulator/TAG) or ZLKTR_EMU (its executable)')
BOOT_SECONDS = 300


def up(run, emulator):
    """The SSH port of the machine started into `run`, once it answers."""
    deadline = time.monotonic() + BOOT_SECONDS
    while time.monotonic() < deadline:
        if emulator.poll() is not None:
            raise RuntimeError(f'the emulator ended before the machine answered: {(run / "emu.log").read_text()[-2000:]}')
        machine = run / 'run' / 'machine.json'
        if machine.is_file():
            port = json.loads(machine.read_text())['ssh_port']
            probe = subprocess.run(['ssh', '-S', 'none', '-p', str(port), *load.unit.OPTIONS, 'root@127.0.0.1', 'true'],
                                   capture_output=True)
            if probe.returncode == 0:
                return port
        time.sleep(3)
    raise RuntimeError(f'the machine did not answer within {BOOT_SECONDS} s')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--kernel', type=Path, required=True, help="a kernel store entry's utility variant directory")
    parser.add_argument('--initrd', type=Path, required=True, help="a utility root's initramfs.cpio.gz")
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--wait', type=int, default=600, help='seconds to wait for a place on the emulator')
    parser.add_argument('--nand', type=Path, help='a NAND chip\'s cells to run on (written as the machine runs: give a copy)')
    parser.add_argument('--emulator', metavar='TAG', help="the build store's emulator/TAG (else ZLKTR_EMU, its executable)")
    parser.add_argument('images', nargs='+', type=Path)
    args = parser.parse_args()
    # a short path: the emulator's socket paths are limited to 80 bytes
    with tempfile.TemporaryDirectory(prefix='xs-kexec.', dir='/tmp') as directory:
        run = Path(directory)
        # as the loader does at every start on the unit: the Ethernet address in the tree, a locally administered one
        # here, which each load then carries to the next kernel
        tree = run / 'tree.dtb'
        tree.write_bytes(load.kexec.with_address((args.kernel / 'imx6q-xdj-xz-emu.dtb').read_bytes(), ADDRESS))
        with open(run / 'emu.log', 'w') as log:
            machine = subprocess.Popen([str(emulator(args.emulator)), 'direct', '--run', str(run / 'run'), '--wait', str(args.wait),
                                         '--kernel', str(args.kernel / 'zImage'), '--dtb', str(tree),
                                         '--initrd', str(args.initrd)] + (['--nand', str(args.nand)] if args.nand else []),
                                        stdout=log, stderr=subprocess.STDOUT, env=os.environ | {'ZLKTR_SERVICES_DIR': str(CHECKOUT)})
        try:
            port = up(run, machine)
            results = load.loads(port, args.images)
        finally:
            machine.send_signal(signal.SIGTERM)
            try:
                machine.wait(timeout=60)
            except subprocess.TimeoutExpired:
                machine.kill()
            # the machine's console beside the result, kept whichever way the run ended
            if (run / 'run' / 'console.log').is_file():
                shutil.copy(run / 'run' / 'console.log', args.out.with_name(args.out.name + '.console.log'))
    args.out.write_text(json.dumps(dict(status='passed', kernel=str(args.kernel), initrd=str(args.initrd), loads=results),
                                   indent=2) + '\n')
    print(f'passed: {len(results)} loads, each answering as recovery with a new boot id and a clean runtime')


if __name__ == '__main__':
    main()
