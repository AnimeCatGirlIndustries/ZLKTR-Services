# SPDX-License-Identifier: MIT
"""A machine of the emulator's own launcher, which starts it at once, for as long as a run needs it."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
from unittest.mock import patch

from zlktr_services import unit
from zlktr_services.delivery import kexec, remote
from zlktr_services.util import store

ADDRESS = bytes.fromhex('020000000001')
# of the host's time: only tells a machine that has stopped, whatever else runs on the host
BOOT_SECONDS = 900
LOOK_SECONDS = 3
# for one look's answer: a guest can stop after the connection is made, which ssh's own limits do not see
ANSWER_SECONDS = 60
# The product's limits on a command are for the controller. An emulated one takes longer the more runs beside it: with
# the host's load at 35, a read of one file went past 30 s. No limit grows past LONGEST_SECONDS, which a machine that stopped in the middle of a command would hold a run for
SLOWER = 10
LONGEST_SECONDS = 3600


def emulator(tag):
    """The emulator's command: a tagged entry of the build store's emulator/ (--emulator TAG), or the executable
    ZLKTR_EMU names; never a checkout's."""
    if tag:
        return store.build() / 'emulator' / tag / '.venv' / 'bin' / 'zlktr-emu'
    if os.environ.get('ZLKTR_EMU'):
        return Path(os.environ['ZLKTR_EMU'])
    raise SystemExit('name the emulator: --emulator TAG (the build store\'s emulator/TAG) or ZLKTR_EMU (its executable)')


def ssh(port):
    """The SSH command line to the machine whose forward is `port`."""
    return ['ssh', '-S', 'none', '-p', str(port), '-o', f'ConnectTimeout={ANSWER_SECONDS}', *unit.OPTIONS, 'root@127.0.0.1']


@contextlib.contextmanager
def controller(port):
    """The delivery code's controller is the machine whose SSH forward is `port`, for the block, each command with
    SLOWER times its limit, LONGEST_SECONDS at most; refused when what answers there is no emulated one, since the programs here write chips."""
    own = unit.run

    def run(command, data=None, timeout=30, **options):
        return own(command, data, timeout=max(timeout, min(timeout * SLOWER, LONGEST_SECONDS)), **options)
    with patch.object(unit, 'ssh', lambda named=False, fresh=False: ssh(port)), patch.object(unit, 'run', run):
        if remote.target() != 'emulator':
            raise SystemExit('what answers on this port is no emulated controller: nothing was done')
        yield


def up(run, launched):
    """The SSH port of the machine started into `run`, once it answers."""
    deadline = time.monotonic() + BOOT_SECONDS
    while time.monotonic() < deadline:
        if launched.poll() is not None:
            raise RuntimeError(f'the emulator ended before the machine answered: {(run / "emu.log").read_text()[-2000:]}')
        machine = run / 'run' / 'machine.json'
        if machine.is_file():
            port = json.loads(machine.read_text())['ssh_port']
            with contextlib.suppress(subprocess.TimeoutExpired):
                if subprocess.run([*ssh(port), 'true'], capture_output=True, timeout=ANSWER_SECONDS).returncode == 0:
                    return port
        time.sleep(LOOK_SECONDS)
    raise RuntimeError(f'the machine did not answer within {BOOT_SECONDS} s')


@contextlib.contextmanager
def started(command, kernel, initrd, console, nand=None):
    """(port, stop) of a machine on `kernel` (a kernel store entry's variant directory) and `initrd`, stopped at the end
    or by `stop()`: at once, as when the power goes. Its clock counts its instructions, so it takes one host thread
    and the host's load does not reach its time. Its console is kept as `console` whichever way the run ends."""
    # a short path: the emulator's socket paths are limited to 80 bytes
    with tempfile.TemporaryDirectory(prefix='xs-emu.', dir='/tmp') as directory:
        run = Path(directory)
        # as the loader does at every start on the unit: the Ethernet address in the tree, a locally administered one
        # here, which each load then carries to the next kernel
        tree = run / 'tree.dtb'
        tree.write_bytes(kexec.with_address((kernel / 'imx6q-xdj-xz-emu.dtb').read_bytes(), ADDRESS))
        with open(run / 'emu.log', 'w') as log:
            launched = subprocess.Popen([str(command), 'direct', '--counted', '--run', str(run / 'run'),
                                         '--kernel', str(kernel / 'zImage'), '--dtb', str(tree), '--initrd', str(initrd)]
                                        + (['--nand', str(nand)] if nand else []),
                                        stdout=log, stderr=subprocess.STDOUT, env=os.environ | store.environment())

        def stop():
            if launched.poll() is None:
                launched.send_signal(signal.SIGTERM)
                try:
                    launched.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    launched.kill()
                    launched.wait()
        try:
            yield up(run, launched), stop
        finally:
            stop()
            if (run / 'run' / 'console.log').is_file():
                shutil.copy(run / 'run' / 'console.log', console)
