#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""The utility image on the emulator starts a second kernel, tree and root with kexec.

    uv run tests/e2e/utility_image/kexec.py --out DIR

Runs tools/bench/kexec_load.py's procedure against a local machine instead of the unit.
What it does not show: docs/components/bench/spec/utility-image.md, "The next kernel by kexec".
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

from emulator import launch
from tools.bench import kexec_load, unit_ssh

# what U-Boot's trial leaves on the command line, so the first image counts as one of ours
FIRST = 'xzii.trial=emulator xzii.source=tftp'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, default=launch.BUILD / 'manifest.json')
    args = parser.parse_args()
    if args.out.exists():
        parser.error('--out must be new')
    files, build = kexec_load.read_inputs({'kernel': launch.TEST_KERNEL, 'tree': launch.EMU_DTB,
                                           'root': launch.UTILITY_ROOT}, args.manifest)
    args.out.mkdir(parents=True)
    port = launch.free_port()
    machine = launch.utility(args.out, port)
    machine.append += ' ' + FIRST
    # a kexec is not a machine reset: the emulator must keep running across it
    machine.no_reboot = False
    target = kexec_load.Target(lambda known: unit_ssh.emulated(port, known), args.out.resolve())
    checks = []

    def check(name, condition):
        checks.append({'name': name, 'passed': bool(condition)})
        print(('PASS ' if condition else 'FAIL ') + name, flush=True)

    with (args.out / 'qemu.stderr').open('wb') as error:
        process = subprocess.Popen(machine.argv(), stdout=subprocess.DEVNULL, stderr=error)
        try:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline and process.poll() is None:
                if target.run('true', timeout=5, check=False).returncode == 0:
                    break
                time.sleep(.5)
            check('the first utility image answers over SSH', process.poll() is None and time.monotonic() < deadline)
            if checks[-1]['passed']:
                first_boot = target.run('cat /proc/sys/kernel/random/boot_id')
                record = kexec_load.run(target, files, build, args.out, True)
                check('the load ran to a kernel answering with its identity', record['passed'])
                if record['passed']:
                    words = target.run('cat /proc/cmdline').split()
                    check('the command line names the image and kexec, and no trial',
                          f'xzii.image={record["image"]}' in words and kexec_load.SOURCE in words
                          and not any(w.startswith('xzii.trial=') for w in words))
                    check('it is a new boot of the same machine',
                          target.run('cat /proc/sys/kernel/random/boot_id') != first_boot and process.poll() is None)
                    cpu = '/sys/devices/system/cpu/'
                    check('all four cores are back', target.run(f'cat {cpu}online') == '0-3')
                    # the tree's policy words were on the loaded line and took effect
                    check('the tree\'s isolation and tick suppression are in force',
                          target.run(f'cat {cpu}isolated') == '3' and target.run(f'cat {cpu}nohz_full') == '3')
                    check('the root is the utility, in RAM', 'image=xz-utility' in target.run('cat /etc/utility/image'))
                    again = kexec_load.survey(target)
                    check('the started image can start another', not again['refusals'])
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            passed = len(checks) == 8 and all(row['passed'] for row in checks)
            (args.out / 'result.json').write_text(json.dumps({
                'checks': checks, 'passed': passed,
                'boundary': 'Emulated machine, emulator device tree, virtio network. It shows the kernel option, the tool and '
                            'the procedure; not how the unit\'s graphics cores, DMA, SSI or NAND controller take a kexec.'},
                indent=2) + '\n')
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
