# SPDX-License-Identifier: MIT
"""A timed run: the emulator alone, and only on a host quiet enough for a time to mean something."""
import json
import subprocess
import sys
import time

from conftest import XS
import pytest

from zlktr_services import lease
from zlktr_services.util import journal

PRINT_PID = [sys.executable, '-c', 'import os; print(os.getpid())']
SLEEP = [sys.executable, '-c', 'import time; time.sleep(30)']


def xs(*words):
    return subprocess.run(XS + list(words), capture_output=True, text=True)


def timed(load, *words, wait=1.0, command=PRINT_PID, popen=False):
    """`xs lease run emulator --timed ...` with the host's load replaced by `load` and the gate's wait by `wait`."""
    program = ('import sys\nfrom zlktr_services import cli, lease\n'
               f'lease.load = lambda: {load}\nlease.TIMED_WAIT_SECONDS = {wait!r}\n'
               'sys.exit(cli.main(sys.argv[1:]))')
    argv = [sys.executable, '-c', program, 'lease', 'run', 'emulator', '--timed', '--for', 'a timing', *words, '--', *command]
    if popen:
        return subprocess.Popen(argv, stderr=subprocess.PIPE, text=True)
    return subprocess.run(argv, capture_output=True, text=True)


def until(condition, seconds=5):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def stop(process):
    process.kill()
    process.wait()


LIMIT = lease.limit()


def test_on_a_quiet_host_a_timed_run_runs_alone_and_the_journal_holds_the_reading():
    ran = timed(0.25)
    assert ran.returncode == 0, ran.stderr
    taken = [entry for entry in journal.tail(5) if entry['verb'] == 'lease taken']
    assert len(taken) == 1 and taken[0]['load'] == 0.25 and taken[0]['slot'] == '1 2' and taken[0]['pid'] == int(ran.stdout)
    holder = timed(0.25, command=SLEEP, popen=True)
    try:
        until(lambda: len(lease.holders('emulator')) == lease.SLOTS['emulator'])
        notes = json.loads(xs('lease', 'status', 'emulator', '--json').stdout)['emulator']['holders']
        assert all(note['timed'] is True and note['sole'] is True for note in notes)
        # nothing is granted a place while it holds
        assert xs('lease', 'run', 'emulator', '--for', 'another', '--', *PRINT_PID).returncode == lease.HELD
    finally:
        stop(holder)


def test_over_the_limit_it_waits_its_bound_then_releases_and_says_the_reading():
    started = time.monotonic()
    refused = timed(LIMIT + 3.5, wait=1.0)
    assert refused.returncode == lease.HELD and time.monotonic() - started >= 1.0
    assert refused.stdout == ''                                    # the command was not started
    assert refused.stderr.strip().endswith(
        f"the host's load is {LIMIT + 3.5:.1f}, not under the limit {LIMIT:.1f}: emulator is released and nothing was run")
    assert lease.holders('emulator') == []                         # and the emulator is free afterwards
    entry = journal.tail(1)[0]
    assert entry['verb'] == 'lease refused' and entry['reason'] == 'load'
    assert entry['load'] == LIMIT + 3.5 and entry['limit'] == LIMIT and entry['resource'] == 'emulator'
    assert xs('lease', 'run', 'emulator', '--for', 'another', '--', *PRINT_PID).returncode == 0


def test_while_it_waits_for_the_load_it_holds_the_emulator():
    waiting = timed(LIMIT + 1, wait=600.0, popen=True)
    try:
        until(lambda: len(lease.holders('emulator')) == lease.SLOTS['emulator'])
        assert xs('lease', 'run', 'emulator', '--for', 'another', '--', *PRINT_PID).returncode == lease.HELD
        assert waiting.poll() is None
    finally:
        stop(waiting)


def test_a_held_place_refuses_a_timed_run_naming_the_holder_and_that_is_its_reason():
    first = subprocess.Popen(XS + ['lease', 'run', 'emulator', '--for', 'a machine', '--'] + SLEEP)
    try:
        until(lambda: len(lease.holders('emulator')) == 1)
        refused = timed(0.1)
        assert refused.returncode == lease.HELD and 'emulator is held: slot 1: unnamed, for a machine' in refused.stderr
        entry = journal.tail(1)[0]
        assert entry['verb'] == 'lease refused' and entry['reason'] == 'held' and 'load' not in entry
    finally:
        stop(first)


def test_an_uncapped_build_makes_it_wait_and_a_capped_one_does_not():
    uncapped = subprocess.Popen(XS + ['lease', 'run', 'build', '--for', 'a wide build', '--'] + SLEEP)
    try:
        until(lambda: lease.holder('build') is not None)
        refused = timed(0.1, wait=1.0)
        assert refused.returncode == lease.HELD and refused.stdout == ''
        assert 'an uncapped build holds build: unnamed, for a wide build' in refused.stderr
        assert refused.stderr.strip().endswith('emulator is released and nothing was run')
        entry = journal.tail(1)[0]
        assert entry['reason'] == 'build' and entry['held_by'][0]['purpose'] == 'a wide build' and 'token' not in entry['held_by'][0]
        assert lease.holders('emulator') == []
    finally:
        stop(uncapped)
    until(lambda: lease.holder('build') is None)
    capped = subprocess.Popen(XS + ['lease', 'run', 'build', '--for', 'a capped build', '--note', 'jobs=4', '--'] + SLEEP)
    try:
        until(lambda: lease.holder('build') is not None)
        assert timed(0.1).returncode == 0
    finally:
        stop(capped)


def test_a_build_that_ends_within_the_bound_lets_it_start():
    build = subprocess.Popen(XS + ['lease', 'run', 'build', '--for', 'a short build', '--'] + SLEEP)
    until(lambda: lease.holder('build') is not None)
    run = timed(0.1, wait=600.0, popen=True)
    try:
        # it waits on the build, saying so, and starts once the build has ended
        until(lambda: any(note.get('starting') == 'waiting for a quiet host (build)' for note in lease.holders('emulator')))
    finally:
        stop(build)
    assert run.wait(timeout=20) == 0
    assert 'an uncapped build holds build' in run.stderr.read()
    assert [entry['verb'] for entry in journal.tail(1)] == ['lease taken']


def test_the_note_follows_the_reason_when_it_changes(tmp_path):
    # the load is over the limit until a file appears; an uncapped build holds on after that
    flag = tmp_path / 'quiet'
    program = ('import os, sys\nfrom zlktr_services import cli, lease\n'
               f'lease.load = lambda: 0.1 if os.path.exists({str(flag)!r}) else 99.0\nlease.TIMED_WAIT_SECONDS = 600\n'
               'sys.exit(cli.main(sys.argv[1:]))')
    build = subprocess.Popen(XS + ['lease', 'run', 'build', '--for', 'a build', '--'] + SLEEP)
    run = subprocess.Popen([sys.executable, '-c', program, 'lease', 'run', 'emulator', '--timed', '--for', 'a timing', '--', *PRINT_PID],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        until(lambda: any(note.get('starting') == 'waiting for a quiet host (load)' for note in lease.holders('emulator')))
        flag.write_text('')
        until(lambda: any(note.get('starting') == 'waiting for a quiet host (build)' for note in lease.holders('emulator')))
    finally:
        stop(build)
    assert run.wait(timeout=20) == 0
    assert journal.tail(1)[0]['load'] == 0.1


def test_the_reading_in_the_journal_is_the_one_the_run_started_on(tmp_path):
    # a load that is read again after the gate would be this one's second, larger figure
    count = tmp_path / 'count'
    program = ('import os, sys\nfrom zlktr_services import cli, lease\n'
               f'def load():\n    n = os.path.getsize({str(count)!r}) if os.path.exists({str(count)!r}) else 0\n'
               f'    open({str(count)!r}, "a").write("x")\n    return 0.5 if n == 0 else 99.0\n'
               'lease.load = load\nsys.exit(cli.main(sys.argv[1:]))')
    ran = subprocess.run([sys.executable, '-c', program, 'lease', 'run', 'emulator', '--timed', '--for', 'a timing', '--', *PRINT_PID],
                         capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert journal.tail(1)[0]['load'] == 0.5 and count.read_text() == 'x'


def test_a_load_that_is_not_a_number_is_not_quiet():
    refused = timed("float('nan')", wait=0.5)
    assert refused.returncode == lease.HELD and refused.stdout == ''


def test_under_a_token_a_timed_command_goes_through_only_inside_a_timed_lease():
    inner = XS + ['lease', 'run', 'emulator', '--timed', '--for', 'inner', '--', *PRINT_PID]
    # inside an ordinary lease of one slot it would be neither alone nor asked the load
    plain = subprocess.run(XS + ['lease', 'run', 'emulator', '--for', 'outer', '--'] + inner, capture_output=True, text=True)
    assert plain.returncode == 2 and plain.stdout == ''
    assert '--timed inside a lease of the emulator that is not timed' in plain.stderr
    assert lease.holders('emulator') == []
    # inside a timed one it is the holder's own command
    outer = timed(0.1, command=inner)
    assert outer.returncode == 0 and outer.stdout.strip().isdigit(), outer.stderr


def test_without_timed_the_load_is_never_read():
    program = ('import sys\nfrom zlktr_services import cli, lease\n'
               'def load():\n    raise SystemExit("the load was read")\n'
               'lease.load = load\nsys.exit(cli.main(sys.argv[1:]))')
    for words in ((), ('--sole',)):
        ran = subprocess.run([sys.executable, '-c', program, 'lease', 'run', 'emulator', *words, '--for', 'untimed', '--', *PRINT_PID],
                             capture_output=True, text=True)
        assert ran.returncode == 0, ran.stderr
    assert all('load' not in entry for entry in journal.tail(4))


def test_timed_is_the_emulator_s_alone():
    refused = xs('lease', 'run', 'unit', '--timed', '--for', 'x', '--', *PRINT_PID)
    assert refused.returncode != 0 and refused.stdout == '' and '--timed is for the emulator' in refused.stderr
    assert lease.holder('unit') is None


def launch(monkeypatch, load, wait):
    program = ('import sys\nfrom zlktr_services import cli, lease\n'
               f'lease.load = lambda: {load!r}\nlease.TIMED_WAIT_SECONDS = {wait!r}\n'
               'sys.exit(cli.main(sys.argv[1:]))')
    monkeypatch.setattr(lease, 'LAUNCH', [sys.executable, '-c', program])


def test_a_timed_hold_is_a_timed_sole_lease(monkeypatch):
    monkeypatch.setenv('ZLKTR_HOLDER', 'a-session')
    launch(monkeypatch, 0.1, 1.0)
    note = lease.hold('emulator', 'a sitting', 1, timed=True)
    try:
        assert note['timed'] is True and note['sole'] is True and 'starting' not in note
        assert len(lease.holders('emulator')) == lease.SLOTS['emulator']
    finally:
        lease.release('emulator')


def test_a_timed_hold_on_a_busy_host_is_not_reported_held(monkeypatch, capfd):
    launch(monkeypatch, LIMIT + 2, 1.5)
    with pytest.raises(SystemExit) as ended:
        lease.hold('emulator', 'a sitting', 1, timed=True)
    assert ended.value.code == lease.HELD and "the host's load is" in capfd.readouterr().err
    assert lease.holders('emulator') == []


def test_status_says_a_timed_run_is_waiting_for_a_quiet_host():
    waiting = timed(LIMIT + 1, wait=600.0, popen=True)
    try:
        until(lambda: 'waiting for a quiet host (load)' in xs('lease', 'status', 'emulator').stdout)
        notes = json.loads(xs('lease', 'status', 'emulator', '--json').stdout)['emulator']['holders']
        assert all(note['timed'] and note['starting'] == 'waiting for a quiet host (load)' for note in notes)
    finally:
        stop(waiting)


def test_a_timed_holder_s_first_note_says_it_has_not_started(monkeypatch):
    # hold must never see a timed note without `starting` before the gate is passed: the note is written whole
    written = []
    monkeypatch.setattr(lease, '_write', lambda fd, note: written.append(note))
    monkeypatch.setattr(lease, '_quiet', lambda *a: (_ for _ in ()).throw(SystemExit(lease.HELD)))
    with pytest.raises(SystemExit):
        lease.run('emulator', 'a timing', PRINT_PID, timed=True)
    assert written and all(note['starting'] == lease.STARTING and note['timed'] for note in written)


def test_hold_timed_is_the_emulator_s_alone():
    refused = xs('lease', 'hold', 'unit', '--timed', '--for', 'x', '--minutes', '1')
    assert refused.returncode != 0 and '--timed is for the emulator' in refused.stderr and lease.holder('unit') is None


def test_every_refusal_in_the_journal_says_its_reason():
    with lease.taken('unit', 'first'):
        other = subprocess.run([sys.executable, '-c', 'from zlktr_services import lease\n'
                                'try:\n    lease.taken("unit", "second").__enter__()\nexcept lease.Held:\n    pass'])
        assert other.returncode == 0
    assert [(entry['verb'], entry.get('reason')) for entry in journal.tail(2)] == [('lease taken', None), ('lease refused', 'held')]


@pytest.mark.parametrize('notes', [{}, {'run': '/tmp/x'}])
def test_uncapped_is_a_build_note_without_jobs(notes):
    assert lease.uncapped({'holder': 'a', 'notes': notes}) and not lease.uncapped({'holder': 'a', 'notes': notes | {'jobs': '4'}})
    assert not lease.uncapped(None)
