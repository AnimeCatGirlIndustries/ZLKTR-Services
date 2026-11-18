# SPDX-License-Identifier: GPL-3.0-only
"""Leases, through the command as another program uses it."""
import json
import os
import signal
import subprocess
import sys
import time

from conftest import XS
import pytest

from xzii_services import lease
from xzii_services.util import journal

PRINT_PID = [sys.executable, '-c', 'import os; print(os.getpid())']
SLEEP = [sys.executable, '-c', 'import time; time.sleep(30)']


def xs(*words, **options):
    return subprocess.run(XS + list(words), capture_output=True, text=True, **options)


def held(resource, *extra, environment=None):
    """A lease run of a long sleep, started and seen to hold."""
    process = subprocess.Popen(XS + ['lease', 'run', resource, '--for', 'a test', *extra, '--'] + SLEEP,
                               env=environment, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 5
    while lease.holder(resource) is None:
        assert time.monotonic() < deadline and process.poll() is None, process.stderr.read()
        time.sleep(0.02)
    return process


def stop(process):
    process.kill()
    process.wait()


def test_run_becomes_the_command():
    # the launcher keeps this process: its pid, its signals and its exit status must be the command's
    process = subprocess.Popen(XS + ['lease', 'run', 'emulator', '--for', 'a test', '--'] + PRINT_PID, stdout=subprocess.PIPE, text=True)
    out, _ = process.communicate()
    assert int(out) == process.pid
    assert xs('lease', 'run', 'emulator', '--for', 'a test', '--', sys.executable, '-c', 'raise SystemExit(7)').returncode == 7


def test_a_second_holder_is_refused_with_the_first_named(monkeypatch):
    monkeypatch.setenv('XZII_HOLDER', 'the first session')
    first = held('emulator', '--note', 'run=/somewhere/run-1')
    try:
        note = lease.holder('emulator')
        assert (note['resource'], note['holder'], note['purpose'], note['pid']) == ('emulator', 'the first session', 'a test', first.pid)
        assert note['notes'] == {'run': '/somewhere/run-1'} and note['started'] <= time.time() and note['starter']
        second = xs('lease', 'run', 'emulator', '--for', 'another', '--', *PRINT_PID)
        assert second.returncode == lease.HELD and second.stdout == ''
        assert 'the first session' in second.stderr and 'a test' in second.stderr and 'run /somewhere/run-1' in second.stderr
        # another resource is another lease
        assert xs('lease', 'run', 'unit', '--for', 'another', '--', *PRINT_PID).returncode == 0
    finally:
        stop(first)


def test_a_lease_ends_with_its_process_however_it_dies():
    first = held('emulator')
    os.kill(first.pid, signal.SIGKILL)
    first.wait()
    assert lease.holder('emulator') is None
    assert xs('lease', 'run', 'emulator', '--for', 'next', '--', *PRINT_PID).returncode == 0


def test_wait_takes_the_lease_when_it_comes_free():
    first = held('emulator')
    second = subprocess.Popen(XS + ['lease', 'run', 'emulator', '--for', 'next', '--wait', '10', '--'] + PRINT_PID,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    # it says it waits, once; only then is the first let go, however slow this machine is at the moment
    assert 'waiting for emulator' in second.stderr.readline()
    assert second.poll() is None
    stop(first)
    out, _ = second.communicate(timeout=30)
    assert second.returncode == 0 and int(out) == second.pid


def test_wait_gives_up():
    first = held('emulator')
    try:
        started = time.monotonic()
        assert xs('lease', 'run', 'emulator', '--for', 'next', '--wait', '0.6', '--', *PRINT_PID).returncode == lease.HELD
        assert time.monotonic() - started >= 0.6
    finally:
        stop(first)


def test_the_token_lets_the_holders_own_commands_through():
    # a script that holds the emulator starts a machine: the inner run carries the script's token
    inner = XS + ['lease', 'run', 'emulator', '--for', 'a machine', '--'] + PRINT_PID
    outer = xs('lease', 'run', 'emulator', '--for', 'a row of machines', '--', *inner)
    assert outer.returncode == 0 and outer.stdout.strip().isdigit()
    # a token of an earlier lease opens nothing
    first = held('emulator')
    try:
        stale = os.environ | {lease.token_variable('emulator'): 'not-the-token'}
        assert xs('lease', 'run', 'emulator', '--for', 'x', '--', *PRINT_PID, env=stale).returncode == lease.HELD
    finally:
        stop(first)


def test_status_shows_holders_and_never_the_token():
    assert json.loads(xs('lease', 'status', '--json').stdout) == {}
    assert json.loads(xs('lease', 'status', 'emulator', '--json').stdout) == {'emulator': None}
    first = held('emulator')
    try:
        shown = json.loads(xs('lease', 'status', '--json').stdout)
        assert shown['emulator']['pid'] == first.pid and 'token' not in shown['emulator']
        assert xs('lease', 'status').stdout.startswith('emulator: unnamed, for a test, since ')
    finally:
        stop(first)
    assert xs('lease', 'status').stdout == 'emulator: free\n'


def test_hold_and_release(monkeypatch):
    monkeypatch.setenv('XZII_HOLDER', 'a session')
    taken = xs('lease', 'hold', 'unit', '--for', 'a capture', '--minutes', '1')
    assert taken.returncode == 0 and 'unit held: a session, for a capture' in taken.stdout and 'until' in taken.stdout
    note = lease.holder('unit')
    try:
        assert xs('lease', 'hold', 'unit', '--for', 'more', '--minutes', '1').returncode == lease.HELD
        # another session does not release it
        other = xs('lease', 'release', 'unit', env=os.environ | {'XZII_HOLDER': 'someone else'})
        assert other.returncode == 1 and 'another holder' in other.stderr and lease.holder('unit') is not None
        assert xs('lease', 'release', 'unit').stdout == 'unit released\n'
        assert lease.holder('unit') is None
        assert xs('lease', 'release', 'unit').stdout == 'unit was free\n'
    finally:
        try:
            os.kill(note['pid'], signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_a_command_lease_is_not_released():
    first = held('emulator')
    try:
        refused = xs('lease', 'release', 'emulator')
        assert refused.returncode == 1 and 'ends with it' in refused.stderr
    finally:
        stop(first)


def test_what_happened_is_in_the_journal():
    first = held('emulator')
    try:
        xs('lease', 'run', 'emulator', '--for', 'next', '--', *PRINT_PID)
    finally:
        stop(first)
    entries = journal.tail(10)
    assert [entry['verb'] for entry in entries] == ['lease taken', 'lease refused']
    assert entries[0]['resource'] == 'emulator' and entries[0]['pid'] == first.pid
    assert entries[1]['held_by']['pid'] == first.pid and 'token' not in entries[1]['held_by']


def test_resource_names():
    with pytest.raises(ValueError):
        lease.path('../elsewhere')
    assert xs('lease', 'run', 'Not A Name', '--for', 'x', '--', *PRINT_PID).returncode == 2
