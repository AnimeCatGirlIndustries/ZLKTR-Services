# SPDX-License-Identifier: MIT
"""A machine of the emulator's own launcher, which takes the lease, for as long as a run needs it."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time

from zlktr_services import unit
from zlktr_services.delivery import kexec
from zlktr_services.util.store import build

CHECKOUT = Path(__file__).resolve().parents[2]
ADDRESS = bytes.fromhex('020000000001')
BOOT_SECONDS = 300


def emulator(tag):
    """The emulator's command: a tagged entry of the build store's emulator/ (--emulator TAG), or the executable
    ZLKTR_EMU names; never a checkout's. Its starts get this checkout's directory in ZLKTR_SERVICES_DIR."""
    if tag:
        return build() / 'emulator' / tag / '.venv' / 'bin' / 'zlktr-emu'
    if os.environ.get('ZLKTR_EMU'):
        return Path(os.environ['ZLKTR_EMU'])
    raise SystemExit('name the emulator: --emulator TAG (the build store\'s emulator/TAG) or ZLKTR_EMU (its executable)')


def ssh(port):
    """The SSH command line to the machine whose forward is `port`."""
    return ['ssh', '-S', 'none', '-p', str(port), *unit.OPTIONS, 'root@127.0.0.1']


def up(run, launched, wait):
    """The SSH port of the machine started into `run`, once it answers: `wait` seconds for its place, then its start."""
    deadline = time.monotonic() + wait + BOOT_SECONDS
    while time.monotonic() < deadline:
        if launched.poll() is not None:
            raise RuntimeError(f'the emulator ended before the machine answered: {(run / "emu.log").read_text()[-2000:]}')
        machine = run / 'run' / 'machine.json'
        if machine.is_file():
            port = json.loads(machine.read_text())['ssh_port']
            if subprocess.run([*ssh(port), 'true'], capture_output=True).returncode == 0:
                return port
        time.sleep(3)
    raise RuntimeError(f'the machine did not answer within {wait + BOOT_SECONDS} s')


@contextlib.contextmanager
def started(command, kernel, initrd, console, nand=None, wait=600):
    """(port, stop) of a machine on `kernel` (a kernel store entry's variant directory) and `initrd`, stopped at the end
    or by `stop()`: at once, as when the power goes. Its console is kept as `console` whichever way the run ends."""
    # a short path: the emulator's socket paths are limited to 80 bytes
    with tempfile.TemporaryDirectory(prefix='xs-emu.', dir='/tmp') as directory:
        run = Path(directory)
        # as the loader does at every start on the unit: the Ethernet address in the tree, a locally administered one
        # here, which each load then carries to the next kernel
        tree = run / 'tree.dtb'
        tree.write_bytes(kexec.with_address((kernel / 'imx6q-xdj-xz-emu.dtb').read_bytes(), ADDRESS))
        with open(run / 'emu.log', 'w') as log:
            launched = subprocess.Popen([str(command), 'direct', '--run', str(run / 'run'), '--wait', str(wait),
                                         '--kernel', str(kernel / 'zImage'), '--dtb', str(tree), '--initrd', str(initrd)]
                                        + (['--nand', str(nand)] if nand else []),
                                        stdout=log, stderr=subprocess.STDOUT, env=os.environ | {'ZLKTR_SERVICES_DIR': str(CHECKOUT)})

        def stop():
            if launched.poll() is None:
                launched.send_signal(signal.SIGTERM)
                try:
                    launched.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    launched.kill()
                    launched.wait()
        try:
            yield up(run, launched, wait), stop
        finally:
            stop()
            if (run / 'run' / 'console.log').is_file():
                shutil.copy(run / 'run' / 'console.log', console)
