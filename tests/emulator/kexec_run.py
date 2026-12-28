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
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import load  # noqa: E402
import machine  # noqa: E402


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
    # the machine's console beside the result, kept whichever way the run ended
    with machine.started(machine.emulator(args.emulator), args.kernel, args.initrd, args.out.with_name(args.out.name + '.console.log'),
                         args.nand, args.wait) as (port, _):
        results = load.loads(port, args.images)
    args.out.write_text(json.dumps(dict(status='passed', kernel=str(args.kernel), initrd=str(args.initrd), loads=results),
                                   indent=2) + '\n')
    print(f'passed: {len(results)} loads, each answering as recovery with a new boot id and a clean runtime')


if __name__ == '__main__':
    main()
