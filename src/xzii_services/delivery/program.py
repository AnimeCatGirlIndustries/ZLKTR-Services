# SPDX-License-Identifier: GPL-3.0-only
"""Run a development build of the deck program on the controller now: no kexec, a few seconds.

For a change to the program alone. The controller must be running a development (utility) image, whose
supervisor reads /run/deck.path at each start of the program and runs the binary named there in place of
/usr/bin/deck, with the same arguments and cgroup. The binary is copied to /tmp/xs-deck/deck, so its
process is still called `deck`; the path is written beside /run/deck.path and renamed into place, so a
start never reads half of it; then the running program is asked to stop (SIGTERM) and the supervisor
starts the new one. /tmp and /run are RAM: the next boot runs the image's own program again.

The deck program ends with status 0 on SIGTERM, which the supervisor takes as a stop that was asked for:
it starts the program again after 500 ms and does not count it in its policy. Only a program the signal
kills outright (before it has blocked its signals at start) counts as a failure. A change to the kernel or
the root goes through `xs load`.
"""
import hashlib
import struct
import time

from xzii_services import unit
from xzii_services.util import journal

DIRECTORY = '/tmp/xs-deck'
BINARY = DIRECTORY + '/deck'
PATH_FILE = '/run/deck.path'
IMAGE_PROGRAM = '/usr/bin/deck'
START_SECONDS = 20
EM_ARM = 40


class Refused(Exception):
    """A program change that is not made; the text says why."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def arm_executable(data):
    """Whether the bytes are a 32-bit little-endian ARM ELF executable."""
    return (len(data) > 20 and data[:4] == b'\x7fELF' and data[4] == 1 and data[5] == 1
            and struct.unpack_from('<H', data, 18)[0] == EM_ARM)


def running():
    """(pid, binary) of the running deck program, or (None, None)."""
    pids = unit.text('pidof deck || true').split()
    if not pids:
        return None, None
    return pids[0], unit.text(f'readlink /proc/{pids[0]}/exe || true')


def restart(want, say):
    """Ask the running program to stop and wait for the supervisor to start it from `want`. Returns seconds."""
    pid, _ = running()
    started = time.monotonic()
    if pid:
        unit.run(f'kill -TERM {pid}')
    while time.monotonic() - started < START_SECONDS:
        time.sleep(1)
        now, binary = running()
        if now and now != pid:
            if binary != want:
                raise Refused(f'the supervisor started {binary}, not {want}: this image\'s supervisor does not read '
                              f'{PATH_FILE}, or refused the file (its console says which)')
            return round(time.monotonic() - started, 1)
    raise Refused(f'no deck program started from {want} within {START_SECONDS} s; the supervisor may have given it up '
                  '(more than four exits in a minute): a power cycle, or `xs load`, starts again')


def development():
    """Refused unless the running image is a development one: its supervisor plan is the only one that reads the path."""
    if 'dev' not in unit.text('cat /proc/cmdline').split():
        raise Refused('the controller is not running a development (utility) image: only its supervisor runs a binary '
                      f'named in {PATH_FILE}. `xs load` a utility image first')


def run(data, say=print):
    """Copy `data` to the controller and make it the running deck program."""
    if not arm_executable(data):
        raise Refused('not a 32-bit ARM executable: the deck program is built for the controller')
    development()
    unit.run(f'mkdir -p {DIRECTORY} && cat > {BINARY}.new', data, timeout=120)
    if unit.text(f'sha256sum {BINARY}.new').split()[0] != sha256(data):
        raise unit.Unreachable('the program arrived with other bytes; nothing was changed')
    unit.run(f'chmod 755 {BINARY}.new && mv {BINARY}.new {BINARY} && '
             f'printf %s {BINARY} > {PATH_FILE}.new && mv {PATH_FILE}.new {PATH_FILE}')
    say(f'1. the program is in the controller\'s RAM as {BINARY}, checked by SHA-256, and named in {PATH_FILE}')
    seconds = restart(BINARY, say)
    say(f'2. the deck program runs from {BINARY}, {seconds} s after it was asked to stop')
    journal.record('deck program', binary=BINARY, sha256=sha256(data), seconds=seconds)
    return seconds


def back(say=print):
    """The image's own program again."""
    development()
    unit.run(f'rm -f {PATH_FILE} {BINARY}')
    seconds = restart(IMAGE_PROGRAM, say)
    say(f'the deck program runs from {IMAGE_PROGRAM} again, {seconds} s after it was asked to stop')
    journal.record('deck program', binary=IMAGE_PROGRAM, seconds=seconds)
    return seconds
