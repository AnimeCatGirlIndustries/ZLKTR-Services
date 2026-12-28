# SPDX-License-Identifier: MIT
"""A start on a disk with too little room is refused, so that a full disk stops a start and not a run."""
import os
import shutil
import subprocess
import sys
import time

from conftest import XS
import pytest

from zlktr_services import lease
from zlktr_services.util import journal

SAY = [sys.executable, '-c', 'print("ran")']
SLEEP = [sys.executable, '-c', 'import time; time.sleep(30)']


def run(resource, *extra, command=SAY, **options):
    return subprocess.run(XS + ['lease', 'run', resource, '--for', 'a test', *extra, '--', *command],
                          capture_output=True, text=True, **options)


def until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


@pytest.mark.parametrize('resource, needs', [('emulator', 5), ('build', 8), ('kernel-build', 8)])
def test_a_disk_with_too_little_room_refuses_the_start_and_one_with_enough_does_not(disk, resource, needs):
    disk(needs - 0.01)
    started = time.monotonic()
    refused = run(resource, '--wait', '30')
    assert refused.returncode == lease.HELD and refused.stdout == ''
    assert time.monotonic() - started < 20                         # room is not waited for
    line, = refused.stderr.splitlines()
    assert line.startswith('not started: the disk with ')
    # under the need as it is printed too: never "5.0 GB free, and 5 GB are needed"
    assert f' has {needs - 0.1:.1f} GB free, and {resource} needs {needs} GB' in line
    assert not lease.holders(resource) and not lease.waiters(resource)
    entry, = journal.tail(5)
    assert (entry['verb'], entry['resource'], entry['reason']) == ('lease refused', resource, 'disk')
    assert (entry['free'], entry['needed']) == (round((needs - 0.01) * 10**9), needs * 10**9)
    disk(needs)
    assert run(resource).stdout == 'ran\n'


def test_the_unit_is_never_refused_for_the_disk(disk):
    disk(0)
    assert run('unit').stdout == 'ran\n'


def test_a_command_inside_a_lease_already_held_is_not_asked(disk, tmp_path):
    # the outer run starts with room; the disk fills; what it starts under its own lease goes on
    fill = f'open({str(tmp_path / "host" / "free")!r}, "w").write("0")'
    inner = f'import subprocess, sys; {fill}; sys.exit(subprocess.run({XS + ["lease", "run", "emulator", "--for", "inner", "--", *SAY]!r}).returncode)'
    outer = run('emulator', command=[sys.executable, '-c', inner])
    assert (outer.returncode, outer.stdout) == (0, 'ran\n'), outer.stderr


@pytest.mark.parametrize('extra, places', [([], [None]), (['--sole'], [1, 2])])
def test_a_run_that_queued_is_asked_again_at_its_turn_and_gives_the_place_back(disk, extra, places):
    resource = 'emulator' if extra else 'kernel-build'
    first = subprocess.Popen(XS + ['lease', 'run', resource, '--for', 'the first', '--', *SLEEP])
    try:
        until(lambda: lease.holders(resource))
        second = subprocess.Popen(XS + ['lease', 'run', resource, '--for', 'the second', '--wait', '30', *extra, '--', *SAY],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        until(lambda: lease.waiters(resource))
        disk(1)
    finally:
        first.kill()
        first.wait()
    out, err = second.communicate(timeout=30)
    assert second.returncode == lease.HELD and out == ''
    assert err.splitlines()[-1].startswith('not started: the disk with ')
    assert journal.tail(1)[0]['reason'] == 'disk'
    assert not lease.holders(resource) and not lease.waiters(resource)
    # no record says the second took it
    assert [entry['purpose'] for entry in journal.tail(9) if entry['verb'] == 'lease taken'] == ['the first']
    disk(9)
    assert run(resource).stdout == 'ran\n'


def test_a_hold_is_refused_too(disk):
    disk(1)
    refused = subprocess.run(XS + ['lease', 'hold', 'emulator', '--for', 'a test', '--minutes', '1'], capture_output=True, text=True)
    assert refused.returncode == lease.HELD and refused.stderr.startswith('not started: the disk with ')


def test_a_disk_whose_room_cannot_be_read_does_not_stop_a_start_and_is_said_once(disk, monkeypatch):
    monkeypatch.setenv('TMPDIR', '/tmp')
    disk(None)
    ran = run('emulator')
    assert ran.stdout == 'ran\n'
    # this host may have the test's stores on another disk than /tmp
    disks = {os.stat(directory).st_dev for directory in ('/tmp', os.environ['XS_STORE'], os.environ['ZLKTR_BUILD_DIR'])}
    assert [' cannot be read, and is not asked: ' in line for line in ran.stderr.splitlines()] == [True] * len(disks)


def test_a_short_disk_refuses_at_once_while_the_place_is_held_and_nothing_queues(disk):
    first = subprocess.Popen(XS + ['lease', 'run', 'kernel-build', '--for', 'the first', '--', *SLEEP])
    try:
        until(lambda: lease.holders('kernel-build'))
        disk(1)
        refused = run('kernel-build', '--wait', '30', timeout=20)
        assert refused.returncode == lease.HELD
        # the disk's line alone: it never waited, and was not told of the holder
        assert [line.split(':')[0] for line in refused.stderr.splitlines()] == ['not started']
        assert first.poll() is None
    finally:
        first.kill()
        first.wait()


def test_a_refusal_that_cannot_be_put_in_the_journal_is_still_that_refusal(disk, store):
    disk(1)
    (store / journal.NAME).mkdir()                                 # no line can be appended to it
    refused = run('emulator')
    assert refused.returncode == lease.HELD and refused.stderr.startswith('not started: ')


def test_each_disk_the_work_writes_to_is_read_once_and_the_fullest_is_named(tmp_path, monkeypatch):
    # three disks: temporary files on one, both stores on another, /tmp on a third
    at = {str(tmp_path / 'temporary'): 1, '/tmp': 2, str(tmp_path / 'store'): 3, str(tmp_path / 'build'): 3}
    free = {1: 40, 2: 3, 3: 4}
    read = []
    monkeypatch.setenv('TMPDIR', str(tmp_path / 'temporary'))
    monkeypatch.setattr(lease, '_disk', lambda directory: at[str(directory)])
    monkeypatch.setattr(shutil, 'disk_usage', lambda directory: read.append(at[str(directory)]) or shutil._ntuple_diskusage(0, 0, free[at[str(directory)]] * 10**9))
    directories = {'XS_STORE': os.environ['XS_STORE'], 'ZLKTR_BUILD_DIR': os.environ['ZLKTR_BUILD_DIR']}
    assert lease.short('emulator', directories) == ('/tmp', 3 * 10**9, 5 * 10**9)
    assert sorted(read) == [1, 2, 3]
    free[2], free[3] = 50, 50
    assert lease.short('emulator', directories) is None


def test_the_second_look_reads_the_same_disks_as_the_first(monkeypatch):
    asked = []
    monkeypatch.setattr(lease, 'short', lambda resource, directories, say=None: asked.append((resource, dict(directories))))

    def become(*_):
        raise SystemExit(0)
    monkeypatch.setattr(os, 'execvpe', become)
    with pytest.raises(SystemExit):
        lease.run('emulator', 'a test', ['true'])
    stores = {name: os.environ[name] for name in ('XS_STORE', 'ZLKTR_BUILD_DIR')}
    assert asked == [('emulator', stores)] * 2


def test_a_directory_that_is_not_there_is_said_and_the_other_disks_still_count(disk, tmp_path, monkeypatch):
    monkeypatch.setenv('TMPDIR', str(tmp_path / 'gone'))
    ran = run('emulator')
    assert ran.stdout == 'ran\n'
    line, = ran.stderr.splitlines()
    assert f'the room on the disk with {tmp_path / "gone"} cannot be read' in line
    disk(1)
    assert run('emulator').returncode == lease.HELD


@pytest.mark.parametrize('error', ['2>"$0"', '2>&-'])
def test_a_refusal_whose_line_cannot_be_written_is_still_75(disk, tmp_path, error):
    """No file of this command can grow, its standard error and the journal included, as on a disk with nothing left."""
    disk(0)
    refused = subprocess.run(['sh', '-c', f'ulimit -f 0; exec "$@" {error}', str(tmp_path / 'error'), *XS, 'lease', 'run', 'emulator',
                              '--for', 'a test', '--', *SAY], stdout=subprocess.PIPE, text=True)
    assert (refused.returncode, refused.stdout) == (lease.HELD, '')


@pytest.mark.parametrize('error', ['2>"$0"', '2>&-'])
def test_a_refused_hold_whose_line_cannot_be_written_is_still_75(disk, tmp_path, error):
    disk(0)
    refused = subprocess.run(['sh', '-c', f'ulimit -f 0; exec "$@" {error}', str(tmp_path / 'error'), *XS, 'lease', 'hold', 'emulator',
                              '--for', 'a test', '--minutes', '1'], stdout=subprocess.PIPE, text=True)
    assert (refused.returncode, refused.stdout) == (lease.HELD, '')
