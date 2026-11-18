# SPDX-License-Identifier: GPL-3.0-only
"""Leases: one holder at a time for each exclusive thing on this machine (the unit, the emulator, a kernel build).

A lease is the operating system's lock (flock) on one file a resource, `leases/RESOURCE.lock` in the
store, taken by `run`, which then BECOMES the command it was given: the lock's descriptor is inherited
across the exec, so the lease lasts exactly as long as that process and cannot be left behind by one
that died. Nothing ever judges whether a lease is stale. The file's content is a note about the holder,
one JSON object, for people and for `status`.

A hold across several commands is the same thing: `hold` starts a detached `run` of a sleep.

A command started under a lease finds a token in its environment (XS_LEASE_<RESOURCE>); a `run` of the
same resource that carries the live lease's token goes straight through, so a script that holds the
emulator can start its machines. Under a token the lease is the script's: how many machines it runs at
once is its own business.

A lease keeps sessions that cooperate from colliding. The holder's name is an environment variable
anyone can set; it is not a guard against a session that lies.
"""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import time

from xzii_services.util import journal
from xzii_services.util.store import HOLDER_VARIABLE, store

# sysexits' EX_TEMPFAIL: nothing was started because another holds the resource
HELD = 75
NAME = re.compile(r'[a-z][a-z0-9-]*')
# A reader tests a lock by taking it for an instant (`holder`), so one refused attempt is not yet a holder.
ATTEMPTS, ATTEMPT_SECONDS = 5, 0.02
POLL_SECONDS = 0.5


def path(resource):
    """The lock file of a resource; a name is lower-case letters, digits and hyphens."""
    if not NAME.fullmatch(resource):
        raise ValueError(f'a resource is named in lower-case letters, digits and hyphens: {resource!r}')
    directory = store() / 'leases'
    directory.mkdir(exist_ok=True)
    return directory / f'{resource}.lock'


def token_variable(resource):
    return 'XS_LEASE_' + resource.upper().replace('-', '_')


def _locked(fd):
    """Take the lock on fd without waiting; whether it was taken."""
    for _ in range(ATTEMPTS):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            time.sleep(ATTEMPT_SECONDS)
    return False


def holder(resource):
    """The note of whoever holds the resource, or None when it is free."""
    try:
        fd = os.open(path(resource), os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                return json.loads(os.read(fd, 65536).decode() or '{}')
            except ValueError:
                return {}
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


def describe(note):
    """One line about a holder: who, what for, since when, which process."""
    since = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(note['started'])) if 'started' in note else '?'
    parts = [note.get('holder') or 'unnamed', f'for {note.get("purpose") or "?"}', f'since {since}', f'pid {note.get("pid", "?")}']
    if note.get('until'):
        parts.append('until ' + time.strftime('%H:%M:%S', time.localtime(note['until'])))
    parts += [f'{key} {value}' for key, value in sorted(note.get('notes', {}).items())]
    return ', '.join(parts)


def public(note):
    """A note without its token: what `status` shows."""
    return {key: value for key, value in note.items() if key != 'token'}


def _starter():
    """The command line of the process that asked for the lease."""
    out = subprocess.run(['ps', '-o', 'command=', '-p', str(os.getppid())], capture_output=True, text=True).stdout.strip()
    return out[:300]


def run(resource, purpose, command, wait=0, notes=None, until=None, say=None):
    """Take the lease and become `command`. Does not return: the command's status is this process's.

    Held by another: after `wait` seconds of asking, one line about the holder on standard error and
    exit status HELD. Carrying the live lease's token: the command is started without taking anything.
    """
    say = say or (lambda text: sys.stderr.write(text + '\n'))
    lock = path(resource)
    variable = token_variable(resource)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
    deadline = time.monotonic() + wait
    told = False
    while not _locked(fd):
        note = holder(resource) or {}
        if note.get('token') and os.environ.get(variable) == note['token']:
            os.close(fd)
            os.execvp(command[0], command)
        if time.monotonic() >= deadline:
            journal.record('lease refused', resource=resource, purpose=purpose, held_by=public(note))
            say(f'{resource} is held: {describe(note)}')
            sys.exit(HELD)
        if not told:
            say(f'waiting for {resource}: {describe(note)}')
            told = True
        time.sleep(POLL_SECONDS)
    token = secrets.token_hex(16)
    note = {'resource': resource, 'holder': os.environ.get(HOLDER_VARIABLE, ''), 'purpose': purpose, 'pid': os.getpid(),
            'checkout': os.getcwd(), 'started': time.time(), 'starter': _starter(), 'notes': notes or {}, 'token': token}
    if until:
        note['until'] = until
    os.ftruncate(fd, 0)
    os.pwrite(fd, json.dumps(note).encode(), 0)
    journal.record('lease taken', resource=resource, purpose=purpose, pid=note['pid'])
    # the descriptor, and with it the lock, goes with this process into the command
    os.set_inheritable(fd, True)
    os.execvpe(command[0], command, os.environ | {variable: token})


class Held(Exception):
    """The resource is another holder's; the text is the line about them."""


@contextmanager
def taken(resource, purpose):
    """Hold the lease for a block of this process: what an `xs` verb that changes a resource runs under.

    Passes straight through when this process already works under the lease: it carries the lease's
    token, or the lease is a hold made under the same holder's name. Raises Held when it is another's.
    """
    lock = path(resource)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        if not _locked(fd):
            note = holder(resource) or {}
            mine = (note.get('token') and os.environ.get(token_variable(resource)) == note['token']) or \
                   ('until' in note and note.get('holder') and note['holder'] == os.environ.get(HOLDER_VARIABLE))
            if not mine:
                journal.record('lease refused', resource=resource, purpose=purpose, held_by=public(note))
                raise Held(f'{resource} is held: {describe(note)}')
            yield
            return
        note = {'resource': resource, 'holder': os.environ.get(HOLDER_VARIABLE, ''), 'purpose': purpose, 'pid': os.getpid(),
                'checkout': os.getcwd(), 'started': time.time(), 'starter': _starter(), 'notes': {}, 'token': secrets.token_hex(16)}
        os.ftruncate(fd, 0)
        os.pwrite(fd, json.dumps(note).encode(), 0)
        journal.record('lease taken', resource=resource, purpose=purpose, pid=note['pid'])
        yield
    finally:
        os.close(fd)


def hold(resource, purpose, minutes, wait=0):
    """Hold the lease across commands: a detached `run` of a sleep. Returns its note, or exits HELD."""
    seconds = int(minutes * 60)
    argv = [sys.executable, '-m', 'xzii_services.cli', 'lease', 'run', resource, '--for', purpose, '--wait', str(wait),
            '--until', str(time.time() + seconds), '--', 'sleep', str(seconds)]
    child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             start_new_session=True)
    while True:
        note = holder(resource)
        if note and note.get('pid') == child.pid:
            return note
        if child.poll() is not None:
            sys.stderr.write(child.stderr.read().decode())
            sys.exit(child.returncode or 1)
        time.sleep(0.05)


def release(resource):
    """End a hold. Returns the note it had, or None when the resource was free.

    Only a hold is released: a lease a command runs under ends when that command does. Only its
    holder releases it, by the name in its environment.
    """
    note = holder(resource)
    if note is None:
        return None
    if 'until' not in note:
        raise PermissionError(f'{resource} is held by a running command and ends with it: {describe(note)}')
    if note.get('holder', '') != os.environ.get(HOLDER_VARIABLE, ''):
        raise PermissionError(f'{resource} is another holder\'s: {describe(note)}')
    os.kill(note['pid'], signal.SIGTERM)
    while holder(resource) is not None and (holder(resource) or {}).get('pid') == note['pid']:
        time.sleep(0.05)
    journal.record('lease released', resource=resource, purpose=note.get('purpose'))
    return note


def status():
    """{resource: its holder's note without the token, or None when free} for every resource ever asked for."""
    directory = store() / 'leases'
    names = sorted(file.stem for file in Path(directory).glob('*.lock')) if directory.is_dir() else []
    return {name: (public(note) if (note := holder(name)) is not None else None) for name in names}
