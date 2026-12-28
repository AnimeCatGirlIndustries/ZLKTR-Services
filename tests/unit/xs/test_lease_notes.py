# SPDX-License-Identifier: MIT
"""The notes of a lease, changed by the command that works under it (`xs lease note`)."""
import fcntl
import json
import os
import subprocess
import sys
import time

from conftest import HUNG_SECONDS, LONG_WAIT, SLEEP, XS, start, taken, until

from zlktr_services import lease
from zlktr_services.util import journal


def xs(*words):
    return subprocess.run(XS + list(words), capture_output=True, text=True, timeout=HUNG_SECONDS)


def stop(process):
    process.kill()
    process.wait()


def noted(*words, token=None):
    environment = {key: value for key, value in os.environ.items() if key != 'XS_LEASE_BUILD'} | ({'XS_LEASE_BUILD': token} if token else {})
    return subprocess.run(XS + ['lease', 'note', 'build', *words], capture_output=True, text=True, env=environment, timeout=HUNG_SECONDS)


def test_a_holder_changes_its_own_notes_and_nothing_else_of_its_note():
    build = start(XS + ['lease', 'run', 'build', '--for', 'a wide build', '--note', 'jobs=2', '--'] + SLEEP)
    try:
        until(lambda: taken(build))
        before = lease.holder('build')
        done = noted('stage=1', 'tree=/tmp/a=b', token=before['token'])
        assert done.returncode == 0, done.stderr
        after = lease.holder('build')
        assert after['notes'] == {'jobs': '2', 'stage': '1', 'tree': '/tmp/a=b'}
        assert {key: value for key, value in after.items() if key != 'notes'} == {key: value for key, value in before.items() if key != 'notes'}
        entry = journal.tail(1)[0]
        assert entry['verb'] == 'lease note' and entry['resource'] == 'build' and entry['set'] == {'stage': '1', 'tree': '/tmp/a=b'}
        assert entry['removed'] == [] and entry['pid'] == before['pid'] and 'token' not in json.dumps(entry)
        assert 'stage 1' in xs('lease', 'status', 'build').stdout
        # KEY= takes a key out; one that is not there is no error
        assert noted('stage=', 'never=', token=before['token']).returncode == 0
        assert lease.holder('build')['notes'] == {'jobs': '2', 'tree': '/tmp/a=b'}
        assert journal.tail(1)[0]['removed'] == ['never', 'stage']
    finally:
        stop(build)


def test_only_the_holder_s_own_command_changes_a_note():
    assert noted('stage=1').returncode == 2
    build = start(XS + ['lease', 'run', 'build', '--for', 'a wide build', '--'] + SLEEP)
    try:
        until(lambda: taken(build))
        before = lease.holder('build')
        for refused in (noted('stage=1'), noted('stage=1', token='0' * 32)):
            assert refused.returncode == 2 and 'works under no lease of build' in refused.stderr
        for malformed in (noted('stage', token=before['token']), noted('=1', token=before['token'])):
            assert malformed.returncode == 2 and 'KEY=VALUE' in malformed.stderr
        assert noted(token=before['token']).returncode == 2
        assert lease.holder('build') == before
    finally:
        stop(build)
    until(lambda: lease.holder('build') is None)
    assert noted('stage=1', token=before['token']).returncode == 2


def test_a_sole_holder_s_note_changes_in_every_place():
    program = f'import subprocess, time\nsubprocess.run({XS!r} + ["lease", "note", "emulator", "area=deck"], check=True)\ntime.sleep(600)'
    holder = start(XS + ['lease', 'run', 'emulator', '--sole', '--for', 'both', '--', sys.executable, '-c', program])
    try:
        until(lambda: [note['notes'] for note in lease.holders('emulator')] == [{'area': 'deck'}] * 2)
    finally:
        stop(holder)


def test_note_changes_made_at_once_are_all_kept():
    build = start(XS + ['lease', 'run', 'build', '--for', 'a wide build', '--note', 'pad=' + 'x' * 400, '--'] + SLEEP)
    try:
        until(lambda: taken(build))
        token = lease.holder('build')['token']
        environment = os.environ | {'XS_LEASE_BUILD': token}
        for _ in range(3):
            calls = [start(XS + ['lease', 'note', 'build', f'k{n}=1', *(['pad='] if n % 2 else ['pad=' + 'y' * 900])],
                                      env=environment, stdout=subprocess.DEVNULL) for n in range(8)]
            assert [call.wait() for call in calls] == [0] * 8
            note = lease.holder('build')
            assert note['token'] == token and {f'k{n}' for n in range(8)} <= set(note['notes'])
            assert noted(*[f'k{n}=' for n in range(8)], token=token).returncode == 0
    finally:
        stop(build)


def test_a_note_too_long_to_be_read_back_is_refused_and_the_note_stays():
    build = start(XS + ['lease', 'run', 'build', '--for', 'a wide build', '--'] + SLEEP)
    try:
        until(lambda: taken(build))
        before = lease.holder('build')
        refused = noted('big=' + 'x' * 70000, token=before['token'])
        assert refused.returncode == 2 and '65536' in refused.stderr
        assert lease.holder('build') == before
    finally:
        stop(build)


def test_a_change_that_meets_the_end_of_its_lease_does_not_replace_the_next_holder_s_note(monkeypatch):
    # the first holder ends and a second takes the lease while the change has the note read: the second's own
    # note is written after the change, because both write under the one lock
    first = start(XS + ['lease', 'run', 'build', '--for', 'first', '--'] + SLEEP)
    until(lambda: taken(first))
    token = lease.holder('build')['token']
    monkeypatch.setenv('XS_LEASE_BUILD', token)
    read, started = lease._note, []

    def handed_over(lock):
        held = read(lock)
        if not started:
            stop(first)
            started.append(start(XS + ['lease', 'run', 'build', '--for', 'second', '--wait', LONG_WAIT, '--'] + SLEEP))
            until(locked)
            time.sleep(1.0)                                      # time for its note, were nothing in its way
        return held

    def locked():
        with open(lease.path('build')) as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
        return False

    monkeypatch.setattr(lease, '_note', handed_over)
    try:
        lease.annotate('build', {'stage': '1'})
        monkeypatch.setattr(lease, '_note', read)
        until(lambda: (lease.holder('build') or {}).get('purpose') == 'second')
        note = lease.holder('build')
        assert note['pid'] == started[0].pid and note['notes'] == {} and note['token'] != token
    finally:
        for process in started:
            stop(process)
