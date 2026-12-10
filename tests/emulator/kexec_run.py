#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The kexec regression on an emulated controller, run from here: start a machine on a utility kernel and root,
load each image given in turn through the production `xs load` path (load.py), and stop the machine.

    uv run tests/emulator/kexec_run.py --kernel DIR --initrd ROOT --out RESULT IMAGE...

DIR is a kernel store entry's utility variant (zImage and imx6q-xdj-xz-emu.dtb), ROOT a utility root's
initramfs, each IMAGE a recovery FIT or package. The first load starts from the utility image with --stop-deck
(the deck frozen, as on the unit); each later one from the recovery image the previous load started: the
utility-to-recovery handoff and the recovery-to-recovery regression. The machine takes the emulator lease itself
(zlktr-emu waits up to --wait seconds for a place). Its NAND is blank, or --nand CELLS: a copy of a chip (a laid-out
flash root, which an attaching utility image mounts, so the handoff must release its volumes).
"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import load  # noqa: E402

CHECKOUT = Path(__file__).resolve().parents[2]
# the emulator's command from its checkout beside this one (ZLKTR_EMU: another checkout); its starts need this
# checkout's directory in ZLKTR_SERVICES_DIR
ZLKTR_EMU = Path(os.environ.get('ZLKTR_EMU') or CHECKOUT.parent / 'xz-emu') / '.venv/bin/zlktr-emu'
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
    parser.add_argument('images', nargs='+', type=Path)
    args = parser.parse_args()
    # a short path: the emulator's socket paths are limited to 80 bytes
    with tempfile.TemporaryDirectory(prefix='xs-kexec.', dir='/tmp') as directory:
        run = Path(directory)
        with open(run / 'emu.log', 'w') as log:
            emulator = subprocess.Popen([str(ZLKTR_EMU), 'direct', '--run', str(run / 'run'), '--wait', str(args.wait),
                                         '--kernel', str(args.kernel / 'zImage'), '--dtb', str(args.kernel / 'imx6q-xdj-xz-emu.dtb'),
                                         '--initrd', str(args.initrd)] + (['--nand', str(args.nand)] if args.nand else []),
                                        stdout=log, stderr=subprocess.STDOUT, env=os.environ | {'ZLKTR_SERVICES_DIR': str(CHECKOUT)})
        try:
            port = up(run, emulator)
            results = load.loads(port, args.images, stop_deck=True)
        finally:
            emulator.send_signal(signal.SIGTERM)
            try:
                emulator.wait(timeout=60)
            except subprocess.TimeoutExpired:
                emulator.kill()
    args.out.write_text(json.dumps(dict(status='passed', kernel=str(args.kernel), initrd=str(args.initrd), loads=results),
                                   indent=2) + '\n')
    print(f'passed: {len(results)} loads, each answering as recovery with a new boot id and a clean runtime')


if __name__ == '__main__':
    main()
