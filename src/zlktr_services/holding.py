# SPDX-License-Identifier: MIT
"""One command at a time changes the controller: each that does holds it for as long as it runs.

The hold is the operating system's lock (flock) on one file in the store, so it ends with the process however that
ends, and nothing ever judges whether it is stale. The file's text says who holds it, for the one refused. Reading
the controller asks for nothing. It keeps sessions of this computer apart; it is no guard against one that goes
around `xs`.
"""
from contextlib import contextmanager
import fcntl
import json
import os
import time

from zlktr_services.util import journal
from zlktr_services.util.store import place, store, who

# sysexits' EX_TEMPFAIL: nothing was started, because another command is changing the controller
HELD = 75
# the most of the file that is read: a purpose names a path
NOTE_BYTES = 65536


class Held(Exception):
    """Another command is changing the controller; the text says whose."""


def described(data):
    """The line about a holder, from the file's bytes: what it says of itself. One that says nothing is a hold all the same."""
    try:
        note = dict(json.loads(data))
    except (ValueError, TypeError):
        note = {}
    said = [f'{before}{note[key]}' for key, before in (('session', ''), ('component', 'on '), ('purpose', 'for '), ('since', 'since '), ('pid', 'pid ')) if note.get(key)]
    return ', '.join(said) or 'a command that has not said whose it is'


@contextmanager
def changing(purpose):
    """Hold the controller for the block, and say so in the journal. Raises Held, with the line about the holder, when
    another command does."""
    note = dict(session=who(), component=place()[0], purpose=purpose, since=time.strftime('%Y-%m-%d %H:%M:%S'), pid=os.getpid())
    data = json.dumps(note).encode()
    directory = store() / 'leases'
    directory.mkdir(exist_ok=True)
    # not inherited by what the block starts: the shared ssh connection outlives the command
    fd = os.open(directory / 'unit.lock', os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = described(os.pread(fd, NOTE_BYTES, 0))
            journal.failed('controller busy', purpose=purpose, held_by=holder)
            raise Held(f'the controller is being changed: {holder}') from None
        os.ftruncate(fd, 0)              # first of all: what the last command said is not this one's
        os.pwrite(fd, data, 0)
        journal.record('controller held', purpose=purpose, component=note['component'], pid=note['pid'])
        yield
    finally:
        os.close(fd)
