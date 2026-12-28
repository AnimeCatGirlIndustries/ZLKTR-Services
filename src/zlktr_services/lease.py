# SPDX-License-Identifier: MIT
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
from contextlib import contextmanager, suppress
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import time

from zlktr_services.util import journal
from zlktr_services.util.store import HOLDER_VARIABLE, environment, store

# sysexits' EX_TEMPFAIL: nothing was started, because another holds the resource, a disk has too little room or, for a
# timed run, the host is not quiet
HELD = 75
NAME = re.compile(r'[a-z][a-z0-9-]*')
# A reader tests a lock by sharing it for an instant (`holder`), which refuses a taker for that instant, so one
# refused attempt is not yet a holder.
ATTEMPTS, ATTEMPT_SECONDS = 5, 0.02
POLL_SECONDS = 0.5


# Resources with more than one place: each slot is its own lock, `leases/RESOURCE.N.lock`. A run takes
# whichever is free; `sole` takes all of them or none.
# The emulator's places are half the host's processors, rounded up: a machine on the counted clock takes one host
# thread, and the other half is what a capped build takes. Measured on the owner's workstation (eight processors,
# 2026-12-26) with nothing else running: four counted machines at once ran 39 of the kernel's cases, all passing,
# in 240 to 253 s each against 182 and 198 s for two at once and 220 s for one alone; one sample for each count, no
# deck machine among them. Beside a cold build at four jobs the four took 476 to 480 s each, every case passing, at a
# 1-minute load mostly 9 to 11 (2026-12-27, one sample): slower, and no result changed. A machine on the host's
# clock takes four threads, and a third such beside two halved the polled links' rate (2026-11-23): it takes
# every place, with `sole`.
def emulator_places(count=None):
    """How many emulated machines run at once on this host, or on one with `count` processors."""
    count = processors() if count is None else count
    return max(1, count - count // 2)


def slots():
    """{resource: its number of places} for the resources with more than one."""
    return {'emulator': emulator_places()}


SLOT_VARIABLE = 'XS_LEASE_SLOT'


# A timed run is one whose cases assert a time. It takes the emulator alone and starts only on a host quiet enough
# for a time to mean something: the 1-minute load under a figure for each processor. 1.0 a processor is a first
# figure, not a measured threshold: on the owner's workstation (eight processors, four of them fast) a timing case
# was voided at a load of 27 and an area started at 12 on 2026-12-25. A run waits this long for the host to quieten,
# holding the emulator, which is long enough for its own compile to leave the 1-minute figure.
LOAD_PER_PROCESSOR = 1.0
TIMED_WAIT_SECONDS = 120
TIMED = 'emulator'
# the wide builds' lease, taken by the umbrella's tools; a build that has stopped its command for a timed run says so
# in its notes, with `xs lease note`
BUILD, PAUSED = 'build', 'paused'
# what a timed holder's note says, as `starting`, until its host is quiet: `hold` and `status` read it
STARTING = 'waiting for a quiet host'


# What a start needs free on each disk it may write to, in GB (10^9 bytes); a resource not named here is never asked.
# A judgement, not a threshold measured: on 2026-12-27 the owner's workstation (16 GB of memory) filled its system
# disk during runs. Its swap, on that disk, had grown and then shrank by 14 GB; a run leaves under 1 GB of files, and
# a copy of a component with its build cache takes up to 2.8 GB.
GB = 10**9
ROOM = {'emulator': 5, 'build': 8, 'kernel-build': 8}


def _disk(directory):
    """Which disk a directory is on."""
    return os.stat(directory).st_dev


def short(resource, directories, say=None):
    """The disk with the least room, when that is less than a start under `resource` needs: (a directory on it, its
    free bytes, the bytes needed); None when there is room or the resource is not asked. The disks are those of the
    temporary files and of `directories` (`environment`). One that cannot be read is told to `say` and passed over."""
    if resource not in ROOM:
        return None
    asked, free = set(), []
    for directory in filter(None, (os.environ.get('TMPDIR'), '/tmp', *directories.values())):
        try:
            disk = _disk(directory)
            if disk not in asked:
                asked.add(disk)
                free.append((shutil.disk_usage(directory).free, directory))
        except (OSError, ValueError) as unread:
            if say:
                say(f'the room on the disk with {directory} cannot be read, and is not asked: {unread}')
    left, directory = min(free, default=(None, None))
    needed = ROOM[resource] * GB
    return None if left is None or left >= needed else (directory, left, needed)


def _tell(text):
    """One line on standard error, past Python's buffer: a line that cannot be written, its file on a full disk, is
    lost and does not change the exit status, as one left in the buffer would. What is not text is escaped."""
    with suppress(OSError):
        if sys.stderr is not None:
            os.write(sys.stderr.fileno(), (text + '\n').encode(errors='backslashreplace'))


def _refuse_short(resource, purpose, say, found):
    """End with HELD for a disk with too little room (`short`): said first, for the journal may be on that disk."""
    directory, left, needed = found
    # rounded down, so that what is printed is under the need as well
    say(f'not started: the disk with {directory} has {left // 10**8 / 10:.1f} GB free, and {resource} needs '
        f'{needed // GB} GB: make room, then run it again')
    journal.failed('lease refused', resource=resource, purpose=purpose, reason='disk', free=left, needed=needed)
    sys.exit(HELD)


def load():
    """The host's 1-minute load average."""
    return os.getloadavg()[0]


def processors():
    """The processors the limit counts."""
    return os.cpu_count() or 1


def limit(count=None):
    """The load a timed run starts under on this host, or on one with `count` processors."""
    return LOAD_PER_PROCESSOR * (processors() if count is None else count)


def unpaused(note):
    """Whether a holder's note is a build that may be running: it does not say `paused`, whatever the value, or the
    process that said so is gone and nothing is left to keep it stopped or to answer for it."""
    return note is not None and (PAUSED not in (note.get('notes') or {}) or _gone(note.get('pid')))


def path(resource, slot=None):
    """The lock file of a resource (or of one of its slots); a name is lower-case letters, digits and hyphens."""
    if not NAME.fullmatch(resource):
        raise ValueError(f'a resource is named in lower-case letters, digits and hyphens: {resource!r}')
    directory = store() / 'leases'
    directory.mkdir(exist_ok=True)
    return directory / (f'{resource}.lock' if slot is None else f'{resource}.{slot}.lock')


def places(resource):
    """[(slot or None, lock file)] of a resource: one per slot, or the one lock."""
    count = slots().get(resource)
    if count is not None:
        return [(n, path(resource, n)) for n in range(1, count + 1)]
    return [(None, path(resource))]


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


def _note(lock):
    """The note of whoever holds one lock file, or None when it is free."""
    try:
        fd = os.open(lock, os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        try:
            # shared: a holder's lock refuses it, another reader's does not, so readers never look like holders
            # to each other
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            # held: the note is being written just after the lock is taken, so read it again for a moment
            for _ in range(ATTEMPTS * 5):
                try:
                    note = json.loads(os.pread(fd, NOTE_BYTES, 0).decode() or '{}')
                except ValueError:
                    note = {}
                if 'pid' in note:
                    return note
                time.sleep(ATTEMPT_SECONDS)
            return note
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


def holders(resource):
    """The notes of everyone holding the resource (a slot each, for a resource with slots); [] when free."""
    found = []
    for slot, lock in places(resource):
        note = _note(lock)
        if note is not None:
            found.append(note | ({'slot': slot} if slot is not None else {}))
    return found


def holder(resource):
    """The note of whoever holds a resource with one place, or None when it is free."""
    found = holders(resource)
    return found[0] if found else None


# Waiting is first come, first served. A waiter takes a ticket, `leases/RESOURCE.queue/NNNNNNNN`, holding
# its note, and keeps a lock on it while it waits; only the lowest live ticket tries the resource. A
# ticket nobody holds a lock on is a dead waiter's, and whoever finds it removes it.

def _queue(resource):
    directory = path(resource).parent / f'{resource}.queue'
    directory.mkdir(exist_ok=True)
    return directory


def waiters(resource):
    """The notes of the live waiters for a resource, first first, each with its "ticket"; dead tickets removed."""
    found = []
    directory = _queue(resource)
    for ticket in sorted(directory.iterdir()):
        if ticket.name.startswith('.') or not ticket.name.isdigit():
            continue
        try:
            fd = os.open(ticket, os.O_RDONLY)
        except FileNotFoundError:
            continue
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                try:
                    note = json.loads(os.pread(fd, NOTE_BYTES, 0).decode() or '{}')
                except ValueError:
                    note = {}
                found.append(note | {'ticket': int(ticket.name)})
                continue
            ticket.unlink(missing_ok=True)         # nobody waits on it any more
        finally:
            os.close(fd)
    return found


class Ticket:
    """This process's place in a resource's queue, for as long as it is held (the lock dies with the process)."""

    def __init__(self, resource, note):
        directory = _queue(resource)
        self.temporary = directory / f'.{os.getpid()}-{secrets.token_hex(4)}'
        self.fd = os.open(self.temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o644)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        os.write(self.fd, json.dumps(public(note)).encode())
        # locked before it has a number, so no one can take it for a dead waiter's
        while True:
            taken = [int(t.name) for t in directory.iterdir() if t.name.isdigit()]
            self.number = max(taken, default=0) + 1
            self.path = directory / f'{self.number:08d}'
            try:
                os.link(self.temporary, self.path)
                break
            except FileExistsError:
                continue
        self.temporary.unlink()

    def leave(self):
        self.path.unlink(missing_ok=True)
        os.close(self.fd)


def describe(note):
    """One line about a holder: who, what for, since when, which process."""
    since = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(note['started'])) if 'started' in note else '?'
    parts = [note.get('holder') or 'unnamed', f'for {note.get("purpose") or "?"}', f'since {since}', f'pid {note.get("pid", "?")}']
    if note.get('until'):
        parts.append('until ' + time.strftime('%H:%M:%S', time.localtime(note['until'])))
    if note.get('starting'):
        parts.append(note['starting'])
    parts += [f'{key} {value}' for key, value in sorted(note.get('notes', {}).items())]
    return (f'slot {note["slot"]}: ' if 'slot' in note else '') + ', '.join(parts)


def described(notes):
    return '; '.join(describe(note) for note in notes) or 'nobody'


def public(note):
    """A note without its token: what `status` shows."""
    return {key: value for key, value in note.items() if key != 'token'}


def _starter():
    """The command line of the process that asked for the lease."""
    out = subprocess.run(['ps', '-o', 'command=', '-p', str(os.getppid())], capture_output=True, text=True).stdout.strip()
    return out[:300]


def _open(resource):
    """[(slot or None, descriptor)] of a resource's lock files, each made when it is not there."""
    return [(slot, os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)) for slot, lock in places(resource)]


def _there(fd, lock):
    """Whether the file open as fd is the one its name leads to now."""
    try:
        return os.path.samestat(os.fstat(fd), os.stat(lock))
    except FileNotFoundError:
        return False


def _place(fds, index, lock):
    """Lock one place of `fds`; whether it was taken. A file removed since it was opened is a lock no later run
    would meet, so the one now in its name is opened in its stead, in `fds` too, and asked again."""
    while True:
        slot, fd = fds[index]
        if not _locked(fd):
            return False
        if _there(fd, lock):
            return True
        fds[index] = (slot, os.open(lock, os.O_RDWR | os.O_CREAT, 0o644))
        os.close(fd)


def _take(resource, fds, sole):
    """The slots of `fds` (from `_open`) taken now, without waiting: the first free one, or with `sole` all of
    them or none."""
    taken = []
    for index, (slot, _fd) in enumerate(fds):
        if _place(fds, index, path(resource, slot)):
            taken.append(fds[index])
            if not sole:
                break
        elif sole:
            for _, held in taken:
                fcntl.flock(held, fcntl.LOCK_UN)
            return []
    return taken


def _mine(resource, notes):
    """Whether this process already works under the resource's lease: it carries a live holder's token."""
    token = os.environ.get(token_variable(resource))
    return bool(token) and any(note.get('token') == token for note in notes)


def _new_note(resource, purpose, notes=None, until=None):
    note = {'resource': resource, 'holder': os.environ.get(HOLDER_VARIABLE, ''), 'purpose': purpose, 'pid': os.getpid(),
            'checkout': os.getcwd(), 'started': time.time(), 'starter': _starter(), 'notes': notes or {}, 'token': secrets.token_hex(16)}
    if until:
        note['until'] = until
    return note


# the most a note is read as, so the most one is written as
NOTE_BYTES = 65536


@contextmanager
def _writing():
    """One writer of notes at a time: a lock on the leases' directory. A holder writes its own note under it, and
    so does a command changing its holder's notes, which reads, compares and writes under it; a change that
    straddles the end of a lease is then written before the next holder's own note, never over it."""
    fd = os.open(path('any').parent, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _put(fd, note):
    """A note's bytes, under `_writing`: the new bytes first, then the length, so a reader never finds the file empty."""
    data = json.dumps(note).encode()
    if len(data) > NOTE_BYTES:
        raise ValueError(f'a note of {len(data)} bytes: {NOTE_BYTES} is the most a lease\'s note holds')
    os.pwrite(fd, data, 0)
    os.ftruncate(fd, len(data))


def _write(fd, note):
    """Write a holder's note."""
    with _writing():
        _put(fd, note)


def _unquiet():
    """(the load read, why a timed run does not start on it): the second is None on a quiet host, else (reason, the
    line's start, fields for the journal). Each condition is one entry here; a further figure beside the load is
    one more reason. The build is asked first: while it runs the load is its doing, and the build is what a
    holder of `build` watches for."""
    reading, most = load(), limit()
    build = holder(BUILD)
    if unpaused(build):
        said = PAUSED in (build.get('notes') or {})
        line = f'a build that said {PAUSED} and that process is gone holds {BUILD}' if said else f'a build that is not {PAUSED} holds {BUILD}'
        return reading, ('build', f'{line}: {describe(build)}', {'held_by': [public(build)]})
    if not reading < most:
        return reading, ('load', f"the host's load is {reading:.1f}, not under the limit {most:.1f}", {'load': reading, 'limit': most})
    return reading, None


def _quiet(resource, purpose, say, taken, note):
    """Wait, holding the lease, for the host to be quiet enough for a timed run; the load reading it started on.
    Until then the holder's note says so (`starting`, written with the note itself), for `status` and for `hold`.
    At the bound the lease is given back and the process ends with HELD: nothing was run."""
    deadline = time.monotonic() + TIMED_WAIT_SECONDS
    said = None
    while True:
        reading, refusal = _unquiet()
        if refusal is None:
            break
        why, line, fields = refusal
        if time.monotonic() >= deadline:
            for _slot, fd in taken:
                os.close(fd)
            journal.record('lease refused', resource=resource, purpose=purpose, reason=why, **fields)
            say(f'{line}: {resource} is released and nothing was run')
            sys.exit(HELD)
        if why != said:
            say(f'{line}: holding {resource} for up to {TIMED_WAIT_SECONDS:g} s until it is not')
            for _slot, fd in taken:
                _write(fd, note | {'starting': f'{STARTING} ({why})'})
            said = why
        time.sleep(POLL_SECONDS)
    for _slot, fd in taken:
        _write(fd, note)
    return reading


def run(resource, purpose, command, wait=0, notes=None, until=None, say=None, sole=False, timed=False):
    """Take the lease and become `command`. Does not return: the command's status is this process's.

    Held by others (every slot, or for `sole` any slot): after `wait` seconds of asking, one line about the
    holders on standard error and exit status HELD. Carrying a live holder's token: the command is
    started without taking anything, in the environment it has. The command finds its slot in XS_LEASE_SLOT
    (every slot's number for `sole`: "1 2" on a host with two), and the store and build store as `xs` resolved
    them before taking the lease.

    A disk with too little room for the resource (`short`) ends it with HELD too, at once: asked before anything else,
    and again once the lease is taken, since a queued run's disk can fill while it waits; the lease is then given back.

    `timed` (the emulator's alone) is `sole`, and then, holding the lease, waits TIMED_WAIT_SECONDS at most for the
    host's load to be under its limit and for no build that is not paused to hold `build`; at that bound it exits HELD too.
    Under a holder's token a timed command goes through only when that holder is itself timed: inside any other
    lease it would be neither alone nor asked the load, so it is refused.
    """
    say = say or _tell
    if timed and resource != TIMED:
        raise ValueError(f'--timed is for the {TIMED}: its runs are the ones that assert a time on this host')
    sole = sole or timed
    notes_now = holders(resource)
    if _mine(resource, notes_now):
        token = os.environ.get(token_variable(resource))
        if timed and not any(n.get('token') == token and n.get('timed') for n in notes_now):
            raise ValueError(f'--timed inside a lease of the {resource} that is not timed: the command that took it '
                             'takes it with --timed, or this one is started outside it')
        os.execvp(command[0], command)
    # what the command is given, resolved before anything is taken: a refusal here leaves no lease and no record
    resolved = environment()
    if found := short(resource, resolved, say):
        _refuse_short(resource, purpose, say, found)
    fds = _open(resource)
    note = _new_note(resource, purpose, notes, until) | ({'sole': True} if sole else {}) | ({'timed': True} if timed else {})
    deadline = time.monotonic() + wait
    ticket, told = None, False
    while True:
        queue = waiters(resource)
        first = queue[0] if queue else None
        turn = first is None if ticket is None else (first is not None and first['ticket'] == ticket.number)
        if turn and (taken := _take(resource, fds, sole)):
            break
        notes_now = holders(resource)
        ahead = first if first is not None and (ticket is None or first['ticket'] != ticket.number) else None
        line = described(notes_now) + (f'; waiting first: {describe(ahead)}' if ahead else '')
        if time.monotonic() >= deadline:
            if ticket:
                ticket.leave()
            journal.record('lease refused', resource=resource, purpose=purpose, reason='held',
                           held_by=[public(n) for n in notes_now], waiting=[public(n) for n in queue])
            say(f'{resource} is held: {line}')
            sys.exit(HELD)
        if ticket is None:
            ticket = Ticket(resource, note)
        if not told:
            say(f'waiting for {resource}: {line}')
            told = True
        time.sleep(POLL_SECONDS)
    if ticket:
        ticket.leave()
    if found := short(resource, resolved):
        for _slot, fd in taken:
            os.close(fd)
        _refuse_short(resource, purpose, say, found)
    for _slot, fd in taken:
        # a timed holder is not yet started: its note says so from its first byte, until the host is quiet
        _write(fd, note | ({'starting': STARTING} if timed else {}))
        # the descriptor, and with it the lock, goes with this process into the command
        os.set_inheritable(fd, True)
    for slot, fd in fds:
        if (slot, fd) not in taken:
            os.close(fd)
    slots = ' '.join(str(slot) for slot, _ in taken if slot is not None)
    quiet = {'load': _quiet(resource, purpose, say, taken, note)} if timed else {}
    journal.record('lease taken', resource=resource, purpose=purpose, pid=note['pid'], **({'slot': slots} if slots else {}), **quiet)
    # the command gets the store and build store this xs resolved: one that reads only its environment agrees
    given = (os.environ | resolved | {token_variable(resource): note['token']}
             | ({SLOT_VARIABLE: slots} if slots else {}))
    os.execvpe(command[0], command, given)


class Held(Exception):
    """The resource is another holder's; the text is the line about them."""


@contextmanager
def taken(resource, purpose):
    """Hold the lease for a block of this process: what an `xs` verb that changes a resource runs under.

    Passes straight through when this process already works under the lease: it carries a holder's
    token, or the lease is a hold made under the same holder's name. Raises Held when it is another's.
    """
    fds = _open(resource)
    try:
        queue = waiters(resource)
        got = [] if queue and not _mine(resource, holders(resource)) else _take(resource, fds, sole=False)
        if not got and queue and not _mine(resource, holders(resource)):
            journal.record('lease refused', resource=resource, purpose=purpose, reason='held', waiting=[public(n) for n in queue])
            raise Held(f'{resource} has waiters: first {describe(queue[0])}')
        if not got:
            notes_now = holders(resource)
            name = os.environ.get(HOLDER_VARIABLE)
            mine = _mine(resource, notes_now) or any('until' in n and n.get('holder') and n['holder'] == name for n in notes_now)
            if not mine:
                journal.record('lease refused', resource=resource, purpose=purpose, reason='held', held_by=[public(n) for n in notes_now])
                raise Held(f'{resource} is held: {described(notes_now)}')
            yield
            return
        note = _new_note(resource, purpose)
        _write(got[0][1], note)
        journal.record('lease taken', resource=resource, purpose=purpose, pid=note['pid'])
        yield
    finally:
        for _, fd in fds:
            os.close(fd)


# how `hold` starts the run that holds: this command
LAUNCH = [sys.executable, '-m', 'zlktr_services.cli']


def hold(resource, purpose, minutes, wait=0, sole=False, timed=False):
    """Hold the lease across commands: a detached `run` of a sleep. Returns its note, or exits HELD."""
    seconds = int(minutes * 60)
    argv = LAUNCH + ['lease', 'run', resource, '--for', purpose, '--wait', str(wait),
            '--until', str(time.time() + seconds)] + (['--sole'] if sole else []) + (['--timed'] if timed else []) + ['--', 'sleep', str(seconds)]
    child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             start_new_session=True)
    while True:
        for note in holders(resource):
            # a timed hold is not held until the host is quiet: its run may still give the lease back
            if note.get('pid') == child.pid and 'starting' not in note:
                return note
        if child.poll() is not None:
            _tell(child.stderr.read().decode().rstrip('\n'))
            sys.exit(child.returncode or 1)
        time.sleep(0.05)


def annotate(resource, changes):
    """Change the notes of the lease this process works under: `changes` maps a key to its new value, or to None to
    take it out. Only the holder's own command does this: it carries the token `run` gave it. The rest of the note
    stays as it is. Returns the notes as they are now; ValueError when this process works under no such lease."""
    token = os.environ.get(token_variable(resource))
    notes = None
    with _writing():
        mine = [(lock, held) for _slot, lock in places(resource) for held in [_note(lock)]
                if token and held is not None and held.get('token') == token]
        for lock, held in mine:
            notes = {key: value for key, value in (held.get('notes') or {}).items() if key not in changes}
            notes |= {key: value for key, value in changes.items() if value is not None}
            fd = os.open(lock, os.O_RDWR)
            try:
                _put(fd, held | {'notes': notes})
            finally:
                os.close(fd)
            pid = held.get('pid')
    if notes is None:
        raise ValueError(f'this command works under no lease of {resource}: only a command started by '
                         f'`xs lease run {resource}` changes that lease\'s notes')
    journal.record('lease note', resource=resource, pid=pid, set={key: value for key, value in changes.items() if value is not None},
                   removed=sorted(key for key, value in changes.items() if value is None))
    return notes


def release(resource):
    """End a hold. Returns the note it had, or None when the resource was free.

    Only a hold is released: a lease a command runs under ends when that command does. Only its
    holder releases it, by the name in its environment.
    """
    notes_now = holders(resource)
    if not notes_now:
        return None
    name = os.environ.get(HOLDER_VARIABLE, '')
    holds = [n for n in notes_now if 'until' in n and n.get('holder', '') == name]
    if not holds:
        if any('until' in n for n in notes_now):
            raise PermissionError(f'{resource} is another holder\'s: {described(notes_now)}')
        raise PermissionError(f'{resource} is held by a running command and ends with it: {described(notes_now)}')
    note = holds[0]
    os.kill(note['pid'], signal.SIGTERM)
    while any(n.get('pid') == note['pid'] for n in holders(resource)):
        time.sleep(0.05)
    journal.record('lease released', resource=resource, purpose=note.get('purpose'))
    return note


def state(resource):
    """What `status` shows for one resource: its holder's note without the token, or None when free; for a
    resource with slots, {"holders": [...], "waiting": [...]}, the waiters first first."""
    notes_now = [public(n) for n in holders(resource)]
    if resource in slots():
        return {'holders': notes_now, 'waiting': [public(n) for n in waiters(resource)]}
    return notes_now[0] if notes_now else None


def resources():
    """Every resource ever asked for, and every resource with slots."""
    directory = store() / 'leases'
    files = sorted(Path(directory).glob('*.lock')) if directory.is_dir() else []
    return sorted({file.name.split('.')[0] for file in files} | set(slots()))


def status():
    """{resource: state(resource)} for every resource."""
    return {name: state(name) for name in resources()}


def _gone(pid):
    """Whether no process has this pid. A lease is the lock, so a holder whose process is gone is still a
    holder: something it started has the lock's descriptor."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, TypeError, ValueError, OverflowError):
        return False
    return False


def _left(resource):
    """The lock files in a resource's name that are none of its places: a slot from when it had more, the one
    lock from before it had slots."""
    mine = {lock for _, lock in places(resource)}
    pattern = re.compile(re.escape(resource) + r'(\.\d+)?\.lock')
    return sorted(file for file in path(resource).parent.iterdir() if pattern.fullmatch(file.name) and file not in mine)


def _shared(lock):
    """Whether one lock file can be shared this instant: nobody holds it. A file that is not there is free."""
    try:
        fd = os.open(lock, os.O_RDONLY)
    except FileNotFoundError:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


def _settled(lock):
    """The note of whoever holds one lock file, or None when any of several looks finds it free. One look is
    not enough for a line a person acts on: a checkout of an earlier revision reads a lock by taking it whole
    for an instant, which looks like a holder. The note is read once, after the looks, so a lock just taken is
    not described by the last holder's."""
    for attempt in range(ATTEMPTS):
        if attempt:
            time.sleep(ATTEMPT_SECONDS)
        if _shared(lock):
            return None
    return _note(lock)


def _last(file):
    """Who a lock file nobody holds was last written by, for a message."""
    try:
        note = json.loads(file.read_bytes() or b'{}')
    except ValueError:
        note = None
    holder = note.get('holder') if isinstance(note, dict) else None
    return holder if isinstance(holder, str) and holder else 'an unnamed holder'


def report(resource):
    """(lines, free): what `status` prints for one resource, a line for each place saying its holder or "free",
    then who waits; and whether a run now would be given a place, which needs one free and nobody waiting.
    No lock file is changed or removed here: a lock nobody holds is free whatever its file says, and a file
    that is no place of the resource is only named."""
    lines, free = [], False
    for slot, lock in places(resource):
        note = _settled(lock)
        place = f'{resource}: ' + (f'slot {slot}: ' if slot is not None else '')
        if note is None:
            free = True
            lines.append(place + 'free')
            continue
        line = place + describe(public(note))
        if 'pid' in note and _gone(note['pid']):
            line += f'; that process is gone and one it started still holds the lease: lsof {shlex.quote(str(lock))} names it'
        lines.append(line)
    many = slots().get(resource)
    count = f'{resource} has one place, {resource}.lock' if many is None else f'{resource} has {many} slot{"" if many == 1 else "s"}'
    for file in _left(resource):
        name, start = shlex.quote(str(file)), f'{resource}: {file.name} is no lease: {count}; '
        try:
            if _settled(file) is None:
                lines.append(start + f'it is a file left by {_last(file)}, and rm {name} clears it')
            else:
                lines.append(start + f'a process still has it locked: lsof {name} names it')
        except OSError as failure:
            lines.append(start + f'it cannot be read ({failure.strerror})')
    queue = waiters(resource)
    lines += [f'  waiting: {describe(public(waiter))}' for waiter in queue]
    return lines, free and not queue
