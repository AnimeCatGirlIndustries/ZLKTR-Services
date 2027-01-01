# SPDX-License-Identifier: MIT
"""Leases, through the command as another program uses it."""
import fcntl
import json
import os
import signal
import subprocess
import sys
import time

from conftest import HUNG_SECONDS, LONG_WAIT, SLEEP, XS, host_of, start, taken, until
import pytest

from zlktr_services import lease
from zlktr_services.util import journal
from zlktr_services.util.store import place

COMPONENT, WORKTREE = place()
# a holder these tests start without a name, as it is shown
ME = f'an unnamed session in {WORKTREE or COMPONENT} on {COMPONENT}'

PRINT_PID = [sys.executable, '-c', 'import os; print(os.getpid())']


def xs(*words, **options):
    return subprocess.run(XS + list(words), capture_output=True, text=True, timeout=HUNG_SECONDS, **options)


def held(resource, *extra, environment=None):
    """A lease run of a long sleep, started and seen to hold."""
    process = start(XS + ['lease', 'run', resource, '--for', 'a test', *extra, '--'] + SLEEP,
                               env=environment, stderr=subprocess.PIPE)
    until(lambda: taken(process))
    return process


def holder(resource):
    """The note of whoever holds a resource with one place, or None when it is free."""
    return next(iter(lease.holders(resource)), None)


def stop(process):
    process.kill()
    process.wait()


def test_run_becomes_the_command():
    # the launcher keeps this process: its pid, its signals and its exit status must be the command's
    process = start(XS + ['lease', 'run', 'kernel-build', '--for', 'a test', '--'] + PRINT_PID, stdout=subprocess.PIPE, text=True)
    out, _ = process.communicate()
    assert int(out) == process.pid
    assert xs('lease', 'run', 'kernel-build', '--for', 'a test', '--', sys.executable, '-c', 'raise SystemExit(7)').returncode == 7


def test_a_note_too_long_to_be_read_back_is_refused_and_nothing_runs():
    refused = xs('lease', 'run', 'kernel-build', '--for', 'a test', '--note', 'run=' + 'x' * lease.NOTE_BYTES, '--', *PRINT_PID)
    assert refused.returncode == 2 and refused.stdout == '' and 'the most a lease' in refused.stderr
    assert holder('kernel-build') is None


def test_a_second_holder_is_refused_with_the_first_named(monkeypatch):
    monkeypatch.setenv('ZLKTR_HOLDER', 'the first session')
    first = held('kernel-build', '--note', 'run=/somewhere/run-1')
    try:
        note = holder('kernel-build')
        assert (note['resource'], note['holder'], note['purpose'], note['pid']) == ('kernel-build', 'the first session', 'a test', first.pid)
        assert note['notes'] == {'run': '/somewhere/run-1'} and note['started'] <= time.time() and note['starter']
        second = xs('lease', 'run', 'kernel-build', '--for', 'another', '--', *PRINT_PID)
        assert second.returncode == lease.HELD and second.stdout == ''
        assert 'the first session' in second.stderr and 'a test' in second.stderr and 'run /somewhere/run-1' in second.stderr
        # another resource is another lease
        assert xs('lease', 'run', 'unit', '--for', 'another', '--', *PRINT_PID).returncode == 0
    finally:
        stop(first)


@pytest.mark.parametrize('wait', [[], ['--wait', '0.2']])
def test_a_holder_whose_purpose_is_not_text_is_still_named_and_the_refusal_is_75(wait):
    first = start(XS + ['lease', 'run', 'kernel-build', '--for', b'caf\xe9', '--'] + SLEEP)
    try:
        until(lambda: taken(first))
        refused = xs('lease', 'run', 'kernel-build', '--for', 'another', *wait, '--', *PRINT_PID)
        assert refused.returncode == lease.HELD and f'kernel-build is held: {ME}, for caf\\udce9' in refused.stderr
    finally:
        stop(first)


def test_a_lease_ends_with_its_process_however_it_dies():
    first = held('kernel-build')
    os.kill(first.pid, signal.SIGKILL)
    first.wait()
    assert holder('kernel-build') is None
    assert xs('lease', 'run', 'kernel-build', '--for', 'next', '--', *PRINT_PID).returncode == 0


def test_wait_takes_the_lease_when_it_comes_free():
    first = held('kernel-build')
    second = start(XS + ['lease', 'run', 'kernel-build', '--for', 'next', '--wait', LONG_WAIT, '--'] + PRINT_PID,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    # it says it waits, once; only then is the first let go, however slow this machine is at the moment
    assert 'waiting for kernel-build' in second.stderr.readline()
    assert second.poll() is None
    stop(first)
    out, _ = second.communicate(timeout=HUNG_SECONDS)
    assert second.returncode == 0 and int(out) == second.pid


def test_wait_gives_up():
    first = held('kernel-build')
    try:
        started = time.monotonic()
        assert xs('lease', 'run', 'kernel-build', '--for', 'next', '--wait', '0.6', '--', *PRINT_PID).returncode == lease.HELD
        assert time.monotonic() - started >= 0.6
    finally:
        stop(first)


def test_the_token_lets_the_holders_own_commands_through():
    # a script that holds the emulator starts a machine: the inner run carries the script's token
    inner = XS + ['lease', 'run', 'kernel-build', '--for', 'a machine', '--'] + PRINT_PID
    outer = xs('lease', 'run', 'kernel-build', '--for', 'a row of machines', '--', *inner)
    assert outer.returncode == 0 and outer.stdout.strip().isdigit()
    # a token of an earlier lease opens nothing
    first = held('kernel-build')
    try:
        stale = os.environ | {lease.token_variable('kernel-build'): 'not-the-token'}
        assert xs('lease', 'run', 'kernel-build', '--for', 'x', '--', *PRINT_PID, env=stale).returncode == lease.HELD
    finally:
        stop(first)


def test_status_shows_holders_and_never_the_token():
    assert json.loads(xs('lease', 'status', '--json').stdout) == {'emulator': {'holders': [], 'waiting': []}}
    assert json.loads(xs('lease', 'status', 'kernel-build', '--json').stdout) == {'kernel-build': None}
    first = held('kernel-build')
    try:
        shown = json.loads(xs('lease', 'status', '--json').stdout)
        assert shown['kernel-build']['pid'] == first.pid and 'token' not in shown['kernel-build']
        assert f'kernel-build: {ME}, for a test, since ' in xs('lease', 'status').stdout
    finally:
        stop(first)
    assert xs('lease', 'status').stdout == 'emulator: slot 1: free\nemulator: slot 2: free\nkernel-build: free\n'


def test_hold_and_release(monkeypatch):
    monkeypatch.setenv('ZLKTR_HOLDER', 'a session')
    taken = xs('lease', 'hold', 'unit', '--for', 'a capture', '--minutes', '10')
    assert taken.returncode == 0 and f'unit held: a session on {COMPONENT}, for a capture' in taken.stdout and 'until' in taken.stdout
    note = holder('unit')
    try:
        assert xs('lease', 'hold', 'unit', '--for', 'more', '--minutes', '10').returncode == lease.HELD
        # another session does not release it
        other = xs('lease', 'release', 'unit', env=os.environ | {'ZLKTR_HOLDER': 'someone else'})
        assert other.returncode == 1 and 'another holder' in other.stderr and holder('unit') is not None
        assert xs('lease', 'release', 'unit').stdout == 'unit released\n'
        assert holder('unit') is None
        assert xs('lease', 'release', 'unit').stdout == 'unit was free\n'
    finally:
        try:
            os.kill(note['pid'], signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_a_command_lease_is_not_released():
    first = held('kernel-build')
    try:
        refused = xs('lease', 'release', 'kernel-build')
        assert refused.returncode == 1 and 'ends with it' in refused.stderr
    finally:
        stop(first)


def test_what_happened_is_in_the_journal():
    first = held('kernel-build')
    try:
        xs('lease', 'run', 'kernel-build', '--for', 'next', '--', *PRINT_PID)
    finally:
        stop(first)
    entries = journal.tail(10)
    assert [entry['verb'] for entry in entries] == ['lease taken', 'lease refused']
    assert entries[0]['resource'] == 'kernel-build' and entries[0]['pid'] == first.pid
    assert entries[1]['reason'] == 'held' and entries[1]['held_by'][0]['pid'] == first.pid and 'token' not in entries[1]['held_by'][0]


def test_resource_names():
    with pytest.raises(ValueError):
        lease.path('../elsewhere')
    assert xs('lease', 'run', 'Not A Name', '--for', 'x', '--', *PRINT_PID).returncode == 2


def holding(count, *extra):
    """A lease run of a long sleep on the emulator, seen to hold, once `count` emulator slots are held."""
    process = start(XS + ['lease', 'run', 'emulator', '--for', 'a test', *extra, '--'] + SLEEP, stderr=subprocess.PIPE)
    until(lambda: len(lease.holders('emulator')) >= count)
    return process


# the suite's host has four processors (conftest), so the emulator has two places
SLOTS = 2


def test_the_emulator_has_two_slots_and_a_third_is_refused_naming_each():
    assert lease.slots() == {'emulator': SLOTS}
    held_ = [holding(n) for n in range(1, SLOTS + 1)]
    try:
        assert sorted(note['slot'] for note in lease.holders('emulator')) == list(range(1, SLOTS + 1))
        refused = xs('lease', 'run', 'emulator', '--for', 'one more', '--', *PRINT_PID)
        assert refused.returncode == lease.HELD and all(f'slot {n}: {ME}, for a test' in refused.stderr for n in range(1, SLOTS + 1))
        listed = json.loads(xs('lease', 'status', 'emulator', '--json').stdout)['emulator']['holders']
        assert len(listed) == SLOTS and all('token' not in note for note in listed)
    finally:
        for process in held_:
            stop(process)
    assert json.loads(xs('lease', 'status', 'emulator', '--json').stdout) == {'emulator': {'holders': [], 'waiting': []}}
    assert json.loads(xs('lease', 'status', '--json').stdout)['emulator'] == {'holders': [], 'waiting': []}


def test_the_command_learns_its_slot():
    done = xs('lease', 'run', 'emulator', '--for', 'slot', '--', sys.executable, '-c', 'import os; print(os.environ["XS_LEASE_SLOT"])')
    assert done.returncode == 0 and done.stdout.strip() == '1'
    first = holding(1)
    try:
        done = xs('lease', 'run', 'emulator', '--for', 'slot', '--', sys.executable, '-c', 'import os; print(os.environ["XS_LEASE_SLOT"])')
        assert done.stdout.strip() == '2'
    finally:
        stop(first)


def test_sole_takes_every_slot_or_none():
    first = holding(1)
    try:
        refused = xs('lease', 'run', 'emulator', '--sole', '--for', 'timing', '--', *PRINT_PID)
        assert refused.returncode == lease.HELD and len(lease.holders('emulator')) == 1
    finally:
        stop(first)
    sole = holding(SLOTS, '--sole')
    try:
        notes = lease.holders('emulator')
        assert {note['slot'] for note in notes} == set(range(1, SLOTS + 1)) and all(note.get('sole') for note in notes)
        assert xs('lease', 'run', 'emulator', '--for', 'another', '--', *PRINT_PID).returncode == lease.HELD
    finally:
        stop(sole)


def test_a_resource_with_one_place_is_shown_as_before():
    process = held('unit')
    try:
        note = json.loads(xs('lease', 'status', 'unit', '--json').stdout)['unit']
        assert isinstance(note, dict) and 'slot' not in note
    finally:
        stop(process)


def waiting(count, *extra):
    """A lease run of a long sleep on the emulator that waits, seen in the queue once `count` wait."""
    process = start(XS + ['lease', 'run', 'emulator', '--for', 'a waiter', '--wait', LONG_WAIT, *extra, '--'] + SLEEP,
                               stderr=subprocess.PIPE)
    until(lambda: len(lease.waiters('emulator')) >= count)
    return process


def test_waiters_are_served_first_come():
    one, two, *rest = [holding(n) for n in range(1, SLOTS + 1)]
    first = waiting(1)
    second = waiting(2)
    try:
        assert [w['pid'] for w in lease.waiters('emulator')] == [first.pid, second.pid]
        stop(one)
        until(lambda: first.pid in [h['pid'] for h in lease.holders('emulator')])
        assert [w['pid'] for w in lease.waiters('emulator')] == [second.pid]
        stop(two)
        until(lambda: second.pid in [h['pid'] for h in lease.holders('emulator')])
        assert lease.waiters('emulator') == []
    finally:
        for process in (one, two, *rest, first, second):
            stop(process)


def test_a_sole_request_at_the_head_holds_back_later_runs_even_with_a_slot_free():
    one = holding(1)
    sole = waiting(1, '--sole')
    try:
        assert len(lease.holders('emulator')) == 1           # a slot is free, but the sole request is first
        refused = xs('lease', 'run', 'emulator', '--for', 'a short run', '--', *PRINT_PID)
        assert refused.returncode == lease.HELD and 'waiting first:' in refused.stderr
        stop(one)
        until(lambda: {h['slot'] for h in lease.holders('emulator') if h['pid'] == sole.pid} == set(range(1, SLOTS + 1)))
    finally:
        stop(one)
        stop(sole)


def test_a_dead_waiters_ticket_blocks_nobody(store):
    queue = store / 'leases' / 'emulator.queue'
    queue.mkdir(parents=True, exist_ok=True)
    (queue / '00000001').write_text('{"pid": 1, "holder": "gone"}')
    assert lease.waiters('emulator') == [] and not (queue / '00000001').exists()
    assert xs('lease', 'run', 'emulator', '--for', 'after a dead waiter', '--', *PRINT_PID).returncode == 0


def test_status_gives_each_slot_a_line_of_its_own_held_or_free():
    assert xs('lease', 'status', 'emulator').stdout == 'emulator: slot 1: free\nemulator: slot 2: free\n'
    first = holding(1)
    try:
        one, two = xs('lease', 'status', 'emulator').stdout.splitlines()
        assert one.startswith(f'emulator: slot 1: {ME}, for a test, since ') and f'pid {first.pid}' in one
        assert two == 'emulator: slot 2: free'
        second = holding(2)
        try:
            lines = xs('lease', 'status').stdout.splitlines()
            assert [line.split(',')[0] for line in lines[:2]] == [f'emulator: slot {n}: {ME}' for n in (1, 2)]
            assert f'pid {first.pid}' in lines[0] and f'pid {second.pid}' in lines[1] and 'slot 2' not in lines[0]
        finally:
            stop(second)
    finally:
        stop(first)


def test_status_of_a_named_resource_exits_held_only_when_no_place_is_free():
    assert xs('lease', 'status', 'emulator').returncode == 0 and xs('lease', 'status', 'unit').returncode == 0
    first = holding(1)
    try:
        # one slot is still free: a run now would be given it
        assert xs('lease', 'status', 'emulator').returncode == 0
        second = holding(2)
        try:
            assert xs('lease', 'status', 'emulator').returncode == lease.HELD
            assert xs('lease', 'status', 'emulator', '--json').returncode == lease.HELD
            # every resource at once is a listing: its status says nothing about any one of them
            assert xs('lease', 'status').returncode == 0
        finally:
            stop(second)
    finally:
        stop(first)
    unit = held('unit')
    try:
        assert xs('lease', 'status', 'unit').returncode == lease.HELD
    finally:
        stop(unit)
    assert xs('lease', 'status', 'unit').returncode == 0


def test_a_lease_kept_by_what_its_command_started_says_the_command_is_gone(store):
    # the command ends at once and leaves a child with the lock's descriptor: held, by a process the note does not name
    left = [sys.executable, '-c', 'import subprocess, sys; print(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], close_fds=False, '
            'stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid, flush=True)']
    ran = subprocess.run(XS + ['lease', 'run', 'unit', '--for', 'a test', '--'] + left, capture_output=True, text=True, check=True)
    child = int(ran.stdout)
    try:
        shown = xs('lease', 'status', 'unit')
        lock = store / 'leases' / 'unit.lock'
        assert shown.returncode == lease.HELD
        assert shown.stdout.startswith(f'unit: {ME}, for a test, since ')
        assert f'that process is gone and one it started still holds the lease: lsof {lock} names it' in shown.stdout
    finally:
        os.kill(child, signal.SIGKILL)
    until(lambda: holder('unit') is None)
    # the note stays in the file and means nothing: nothing was cleared, and nothing needs to be
    assert json.loads(lock.read_text())['purpose'] == 'a test'
    assert xs('lease', 'status', 'unit').stdout == 'unit: free\n'


def test_a_lock_file_of_a_slot_that_no_longer_exists_is_named_and_left(store):
    (store / 'leases').mkdir(parents=True)
    old = store / 'leases' / f'emulator.{SLOTS + 1}.lock'
    old.write_text(json.dumps({'resource': 'emulator', 'session': 'long-ago', 'purpose': 'an old run', 'pid': 1, 'started': 0}))
    shown = xs('lease', 'status', 'emulator')
    assert shown.returncode == 0
    assert shown.stdout.splitlines() == [
        'emulator: slot 1: free', 'emulator: slot 2: free',
        f'emulator: {old.name} is no lease: emulator has {SLOTS} slots; it is a file left by long-ago, and rm {old} clears it']
    assert old.exists()
    assert json.loads(xs('lease', 'status', 'emulator', '--json').stdout) == {'emulator': {'holders': [], 'waiting': []}}


def test_status_exits_held_while_anyone_waits_since_a_run_now_would_be_refused():
    first = holding(1)
    try:
        waiter = waiting(1, '--sole')
        try:
            # a slot is free, and a newcomer is still refused: the waiter is ahead of it
            for words in (('emulator',), ('emulator', '--json')):
                assert xs('lease', 'status', *words).returncode == lease.HELD
            assert xs('lease', 'run', 'emulator', '--for', 'a newcomer', '--', *PRINT_PID).returncode == lease.HELD
            lines = xs('lease', 'status', 'emulator').stdout.splitlines()
            assert lines[1] == 'emulator: slot 2: free' and lines[2].startswith(f'  waiting: {ME}, for a waiter')
        finally:
            stop(waiter)
    finally:
        stop(first)
    until(lambda: xs('lease', 'status', 'emulator', '--json').returncode == 0)


@pytest.mark.parametrize('content', ['null', '[]', '"text"', '', '\xff\xfe{', '{"session": 7}'])
def test_a_left_file_that_holds_no_note_is_still_only_named(store, content):
    (store / 'leases').mkdir(parents=True)
    old = store / 'leases' / f'emulator.{SLOTS + 1}.lock'
    old.write_bytes(content.encode('latin-1'))
    shown = xs('lease', 'status')
    assert shown.returncode == 0, shown.stderr
    assert shown.stdout.splitlines()[2].startswith(f'emulator: {old.name} is no lease: emulator has {SLOTS} slots; it is a file left by ')
    assert old.read_bytes() == content.encode('latin-1')


@pytest.mark.skipif(os.geteuid() == 0, reason='root reads a file of mode 0')
def test_a_left_file_that_cannot_be_read_does_not_hide_the_places(store):
    (store / 'leases').mkdir(parents=True)
    old = store / 'leases' / f'emulator.{SLOTS + 1}.lock'
    old.write_text('{}')
    old.chmod(0)
    try:
        shown = xs('lease', 'status', 'emulator')
    finally:
        old.chmod(0o644)
    assert shown.returncode == 0, shown.stderr
    assert shown.stdout.splitlines()[:2] == ['emulator: slot 1: free', 'emulator: slot 2: free']
    assert shown.stdout.splitlines()[2].startswith(f'emulator: {old.name} is no lease: emulator has {SLOTS} slots; it cannot be read (')


def test_left_files_of_a_resource_with_one_place_and_of_one_still_locked(store):
    (store / 'leases').mkdir(parents=True)
    second = store / 'leases' / 'kernel-build.2.lock'
    second.write_text(json.dumps({'session': 'someone', 'pid': os.getpid()}))
    other = store / 'leases' / 'kernel-build-x.lock'       # another resource's lock, not this one's
    other.write_text('{}')
    with open(second) as kept:
        fcntl.flock(kept, fcntl.LOCK_EX)
        shown = xs('lease', 'status', 'kernel-build')
    assert shown.returncode == 0
    assert shown.stdout.splitlines() == [
        'kernel-build: free',
        f'kernel-build: {second.name} is no lease: kernel-build has one place, kernel-build.lock; a process still has it locked: lsof {second} names it']
    plain = store / 'leases' / 'emulator.lock'
    plain.write_text('{"session": "before slots"}')
    assert xs('lease', 'status', 'emulator').stdout.splitlines()[2] == \
        f'emulator: emulator.lock is no lease: emulator has {SLOTS} slots; it is a file left by before slots, and rm {plain} clears it'


def test_a_free_lock_that_others_are_reading_is_not_called_held(store):
    # readers test a lock by taking it for an instant; a free lock with an old note must stay free under them
    (store / 'leases').mkdir(parents=True)
    (store / 'leases' / 'unit.lock').write_text(json.dumps({'session': 'old', 'purpose': 'a finished run', 'pid': 999999, 'started': 0}))
    # the readers are an earlier revision's: each takes the lock whole for an instant, as a holder would
    # (ended by the test; and by themselves should the whole run be killed, since they never rest)
    probe = (f'import fcntl, os, sys, time\nprint(flush=True)\nend = time.monotonic() + {HUNG_SECONDS}\nwhile time.monotonic() < end:\n'
             '    fd = os.open(sys.argv[1], os.O_RDONLY)\n'
             '    try:\n        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n    except BlockingIOError:\n        pass\n'
             '    os.close(fd)\n')
    loop = [sys.executable, '-c', probe, str(store / 'leases' / 'unit.lock')]
    readers = [start(loop, stdout=subprocess.PIPE) for _ in range(4)]
    try:
        for reader in readers:
            assert reader.stdout.readline() == b'\n'                    # it is reading
        end = time.monotonic() + 3
        while time.monotonic() < end:
            lines, free = lease.report('unit')
            assert (lines, free) == (['unit: free'], True)
    finally:
        for reader in readers:
            reader.kill()
            reader.wait()


def test_json_of_a_named_resource_with_a_place_free_exits_zero():
    first = holding(1)
    try:
        shown = xs('lease', 'status', 'emulator', '--json')
        assert shown.returncode == 0 and len(json.loads(shown.stdout)['emulator']['holders']) == 1
    finally:
        stop(first)


def test_a_command_that_cannot_be_given_its_directories_takes_no_lease(monkeypatch):
    """The refusal comes before the lease: no record says it was taken."""
    monkeypatch.setenv('ZLKTR_BUILD_DIR', 'relative')
    refused = xs('lease', 'run', 'kernel-build', '--for', 'a test', '--', *PRINT_PID)
    assert refused.returncode != 0 and 'absolute' in refused.stderr + refused.stdout
    written = os.path.join(os.environ['XS_STORE'], 'journal.jsonl')
    assert not os.path.exists(written) or 'lease taken' not in open(written).read()


def queued(resource, *extra):
    """A run queued for a resource, seen in its queue."""
    process = start(XS + ['lease', 'run', resource, '--for', 'a waiter', '--wait', LONG_WAIT, *extra, '--'] + SLEEP, stderr=subprocess.DEVNULL)
    until(lambda: any(note['pid'] == process.pid for note in lease.waiters(resource)))
    return process


@pytest.mark.parametrize('resource, extra, slots', [('unit', [], [None]), ('emulator', ['--sole'], [1, 2])])
def test_a_place_whose_file_was_removed_is_not_given_twice(resource, extra, slots):
    # the waiter has the files open when they are removed; it must end up holding the ones the next run opens
    first = start(XS + ['lease', 'run', resource, '--for', 'first', *extra, '--'] + SLEEP)
    processes = [first]
    try:
        until(lambda: len(lease.holders(resource)) == len(slots))
        processes.append(queued(resource, *extra))
        for _slot, lock in lease.places(resource):
            lock.unlink()
        first.kill()
        first.wait()
        until(lambda: [note.get('pid') for note in lease.holders(resource)] == [processes[1].pid] * len(slots))
        assert [note.get('slot') for note in lease.holders(resource)] == slots
        refused = xs('lease', 'run', resource, '--for', 'next', '--', *PRINT_PID)
        assert refused.returncode == lease.HELD and 'for a waiter' in refused.stderr and refused.stdout == ''
    finally:
        for process in processes:
            process.kill()
            process.wait()


def test_a_waiter_does_not_pass_a_holder_whose_file_was_removed():
    first = start(XS + ['lease', 'run', 'unit', '--for', 'first', '--'] + SLEEP)
    second = None
    try:
        until(lambda: holder('unit') is not None)
        second = queued('unit')
        lease.path('unit').unlink()
        time.sleep(1.5)
        assert second.poll() is None and any(note['pid'] == second.pid for note in lease.waiters('unit'))
    finally:
        for process in filter(None, (first, second)):
            process.kill()
            process.wait()


def test_a_verb_s_lease_is_on_the_file_its_name_leads_to(monkeypatch):
    # the file goes between the verb's opening it and its taking the lock
    waiters = lease.waiters

    def removed(resource):
        lease.path(resource).unlink()
        return waiters(resource)

    monkeypatch.setattr(lease, 'waiters', removed)
    with lease.taken('unit', 'a verb'):
        assert [note['purpose'] for note in lease.holders('unit')] == ['a verb']
    assert lease.holders('unit') == []


def test_sole_with_one_file_replaced_gives_back_what_it_took_and_then_takes_all():
    # slot 1 is free under a new file, slot 2 is held: nothing may stay locked, and later both are taken
    files = lease._open('emulator')
    locks = [lock for _slot, lock in lease.places('emulator')]
    other = os.open(locks[1], os.O_RDWR)
    try:
        locks[0].unlink()
        fcntl.flock(other, fcntl.LOCK_EX)
        assert lease._take('emulator', files, sole=True) == [] and lease._note(locks[0]) is None
        fcntl.flock(other, fcntl.LOCK_UN)
        assert lease._take('emulator', files, sole=True) == files
        assert all(os.path.samestat(os.fstat(fd), os.stat(lock)) for (_slot, fd), lock in zip(files, locks, strict=True))
    finally:
        for fd in (other, *(fd for _slot, fd in files)):
            os.close(fd)


@pytest.mark.parametrize('processors, places', [(1, 1), (2, 1), (3, 2), (4, 2), (8, 4), (10, 5), (11, 6)])
def test_the_emulator_s_places_are_half_the_host_s_processors_rounded_up(processors, places):
    assert lease.emulator_places(processors) == places


def test_a_host_of_eight_processors_runs_four_machines_and_sole_takes_all_four(store, tmp_path, monkeypatch):
    host_of(8, tmp_path, monkeypatch)
    # a file from when the emulator last had a third place is that place again
    (store / 'leases').mkdir(parents=True)
    (store / 'leases' / 'emulator.3.lock').write_text(json.dumps({'resource': 'emulator', 'session': 'long-ago', 'pid': 1, 'started': 0}))
    assert xs('lease', 'status', 'emulator').stdout.splitlines() == [f'emulator: slot {n}: free' for n in range(1, 5)]
    held_ = [holding(n) for n in range(1, 5)]
    try:
        assert sorted(note['slot'] for note in lease.holders('emulator')) == [1, 2, 3, 4]
        refused = xs('lease', 'run', 'emulator', '--for', 'a fifth', '--', sys.executable, '-c', 'pass')
        assert refused.returncode == lease.HELD and f'slot 4: {ME}, for a test' in refused.stderr
    finally:
        for process in held_:
            process.kill()
            process.wait()
    until(lambda: lease.holders('emulator') == [])
    slot = xs('lease', 'run', 'emulator', '--sole', '--for', 'all', '--', sys.executable, '-c', 'import os; print(os.environ["XS_LEASE_SLOT"])')
    assert slot.returncode == 0 and slot.stdout == '1 2 3 4\n'


def test_a_host_with_one_place_still_numbers_it_and_says_one_slot(store, tmp_path, monkeypatch):
    host_of(2, tmp_path, monkeypatch)
    (store / 'leases').mkdir(parents=True)
    (store / 'leases' / 'emulator.2.lock').write_text('')
    lines = xs('lease', 'status', 'emulator').stdout.splitlines()
    assert lines[0] == 'emulator: slot 1: free' and 'emulator.2.lock is no lease: emulator has 1 slot; ' in lines[1]
    assert json.loads(xs('lease', 'status', 'emulator', '--json').stdout)['emulator'] == {'holders': [], 'waiting': []}
    slot = xs('lease', 'run', 'emulator', '--for', 'one', '--', sys.executable, '-c', 'import os; print(os.environ["XS_LEASE_SLOT"])')
    assert slot.stdout == '1\n'


@pytest.mark.parametrize('opened, now', [(8, 4), (4, 8)])
def test_a_run_takes_the_places_it_opened_when_the_host_s_processors_change(tmp_path, monkeypatch, opened, now):
    host_of(opened, tmp_path, monkeypatch)
    files = lease._open('emulator')
    host_of(now, tmp_path, monkeypatch)
    try:
        assert [slot for slot, _fd in lease._take('emulator', files, sole=True)] == list(range(1, opened // 2 + 1))
    finally:
        for _slot, fd in files:
            os.close(fd)


def test_an_xs_verb_refused_a_lease_says_its_reason_in_the_journal():
    with lease.taken('unit', 'first'):
        other = subprocess.run([sys.executable, '-c', 'from zlktr_services import lease\n'
                                'try:\n    lease.taken("unit", "second").__enter__()\nexcept lease.Held:\n    pass'])
        assert other.returncode == 0
    assert [(entry['verb'], entry.get('reason')) for entry in journal.tail(2)] == [('lease taken', None), ('lease refused', 'held')]


@pytest.mark.parametrize('words', [
    ('run', 'emulator', '--timed', '--for', 'x', '--', sys.executable, '-c', 'print("ran")'),
    ('hold', 'emulator', '--timed', '--for', 'x', '--minutes', '1'),
    ('load',), ('load', '--json')], ids=' '.join)
def test_no_run_asks_for_a_quiet_host(words):
    """A usage error, never the 75 of a busy host, so nobody's loop asks again: nothing is run, held or recorded."""
    before = journal.tail(1)
    refused = subprocess.run(XS + ['lease', *words], capture_output=True, text=True, timeout=HUNG_SECONDS)
    assert refused.returncode == 2 and refused.stdout == '' and 'usage: xs' in refused.stderr
    assert lease.holders('emulator') == [] and journal.tail(1) == before


@pytest.mark.parametrize('words, places', [((), '1'), (('--sole',), '1 2')], ids=['one place', 'every place'])
def test_a_run_starts_whatever_the_host_s_load_and_beside_a_build(words, places):
    build = held('kernel-build')
    program = ('import os, sys\nfrom zlktr_services import cli\nos.getloadavg = lambda: (99.0, 99.0, 99.0)\n'
               'sys.exit(cli.main(sys.argv[1:]))')
    try:
        ran = subprocess.run([sys.executable, '-c', program, 'lease', 'run', 'emulator', *words, '--for', 'x', '--', sys.executable, '-c', 'print("ran")'],
                             capture_output=True, text=True, timeout=HUNG_SECONDS)
    finally:
        stop(build)
    assert (ran.returncode, ran.stdout) == (0, 'ran\n'), ran.stderr
    entry = journal.tail(1)[0]
    assert (entry['verb'], entry['resource'], entry['slot']) == ('lease taken', 'emulator', places)


@pytest.mark.parametrize('inner', [False, True], ids=['taken', 'under a token'])
def test_a_command_s_producer_ends_with_its_reader(inner):
    """Python ignores a broken pipe, and an ignored signal outlives the exec: the command would write on."""
    command = ['sh', '-c', '(n=0; while [ $n -lt 200000 ]; do echo $n; n=$((n+1)); done; echo wrote on >&2) | head -1']
    under = XS + ['lease', 'run', 'build', '--for', 'x', '--']
    ran = subprocess.run((under if inner else []) + under + command, capture_output=True, text=True, timeout=HUNG_SECONDS)
    assert (ran.returncode, ran.stdout, ran.stderr) == (0, '0\n', '')


def test_a_command_s_file_over_its_size_limit_ends_the_writer(tmp_path):
    """The other signal Python ignores: the writer would go on with an error instead."""
    writer = f'ulimit -f 1; exec dd if=/dev/zero of={tmp_path / "file"} bs=4096 count=8'
    ran = subprocess.run(XS + ['lease', 'run', 'build', '--for', 'x', '--', 'sh', '-c', writer], capture_output=True, text=True, timeout=HUNG_SECONDS)
    assert ran.returncode == -signal.SIGXFSZ, ran.stderr
