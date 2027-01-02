# SPDX-License-Identifier: MIT
"""One command at a time changes the controller, and reading it asks for nothing."""
import json
import subprocess
import sys
from types import SimpleNamespace

from conftest import start
import pytest

from zlktr_services import cli, holding
from zlktr_services.util import journal

HOLD = """
import sys, time
from zlktr_services import holding
with holding.changing('a test'):
    print('held', flush=True)
    time.sleep(600)
"""


@pytest.fixture
def another(monkeypatch):
    """Another command of another session's, changing the controller."""
    monkeypatch.setenv('ZLKTR_HOLDER', 'linux')
    process = start([sys.executable, '-c', HOLD], stdout=subprocess.PIPE, text=True)
    assert process.stdout.readline() == 'held\n'
    monkeypatch.setenv('ZLKTR_HOLDER', 'deck')
    return process


# each command's words, and the delivery function that does its work
CHANGES = [(['load', 'x'], 'kexec.load'), (['deck', 'x'], 'program.run'), (['deck', '--back'], 'program.back'),
           (['bootenv', 'write', '--file', 'x'], 'bootenv.write'),
           *((['kernel', verb, 'a', 'x'], 'slot.write') for verb in ('install', 'restore')),
           *((['flashroot', verb, 'x'], f'flashroot.{verb}') for verb in ('install', 'update', 'restore')),
           *((['bootloader', verb, 'x'], 'bootloader.write') for verb in ('install', 'restore')),
           *((['bootloader', verb, 'x'], f'bootloader.{verb}') for verb in ('arm', 'restart'))]
READS = [(['load', 'x', '--plan'], 'kexec.plan'), (['bootenv', 'show'], 'bootenv.read'), (['kernel', 'plan', 'a', 'x'], 'slot.plan'),
         (['flashroot', 'plan', 'x'], 'flashroot.plan'), (['flashroot', 'restore', 'x', '--plan'], 'flashroot.restore'),
         (['bootloader', 'plan', 'x'], 'bootloader.plan'), (['bootloader', 'capture', '--out', 'x'], 'bootloader.capture'),
         (['unit', 'status'], 'kexec.running')]


def named(table):
    return pytest.mark.parametrize('words, does', table, ids=[' '.join(words) for words, _ in table])


@pytest.fixture
def work(monkeypatch, tmp_path):
    """`work(words, does, instead)`: run a command with the delivery function that does its work replaced."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'x').write_bytes(b'')
    monkeypatch.setattr(cli.payload, 'read', lambda path: SimpleNamespace(image_id='x', data=b''))
    monkeypatch.setattr(cli.unit, 'run', lambda *a, **o: pytest.fail('the controller was asked'))
    monkeypatch.setattr(cli.unit, 'text', lambda *a, **o: '7.3')
    monkeypatch.setattr(cli.bootenv, 'decode', lambda block: {})

    def run(words, does, instead):
        module, name = does.split('.')
        monkeypatch.setattr(getattr(cli, module), name, instead)
        return cli.main(words)
    return run


@named(CHANGES)
def test_the_work_of_every_command_that_changes_the_controller_runs_while_it_is_held(work, words, does):
    seen = []

    def instead(*args, **options):
        with pytest.raises(holding.Held):
            with holding.changing('another'):
                raise AssertionError('the controller was free')
        seen.append(words)
        return {}
    assert work(words, does, instead) == 0 and seen == [words]
    held = [entry for entry in journal.tail(5) if entry['verb'] == 'controller held']
    # what was done is in the journal, arm and restart too
    said = {'load': 'load x', 'deck': 'deck program', 'bootenv': 'write the environment'}.get(words[0]) or {'flashroot install': 'lay out'}.get(' '.join(words[:2]), words[1])
    assert len(held) == 1 and said in held[0]['purpose']
    with holding.changing('the next'):
        pass


@named([(words, does) for words, does in CHANGES if words[-1] == 'x' and words[0] != 'load' and words[1] not in ('arm', 'restart')])
def test_a_file_is_recorded_by_its_name_and_not_by_where_it_is(work, tmp_path, words, does):
    assert work([*words[:-1], str(tmp_path / 'x')], does, lambda *a, **o: {}) == 0
    said = [entry['purpose'] for entry in journal.tail(5) if entry['verb'] == 'controller held']
    assert len(said) == 1 and str(tmp_path) not in said[0] and 'x' in said[0].replace('(', ' ').replace(')', ' ').split()


@named(READS)
def test_what_only_reads_the_controller_runs_beside_a_change(another, work, words, does):
    seen = []
    assert work(words, does, lambda *args, **options: seen.append(words) or {'ready': True}) == 0 and seen == [words]


@named(CHANGES)
def test_every_command_that_changes_the_controller_is_refused_while_another_does(another, work, monkeypatch, capsys, words, does):
    monkeypatch.setattr(cli.unit, 'text', cli.unit.run)               # it fails the test too: nothing is asked first
    assert work(words, does, lambda *args, **options: pytest.fail('the work was begun')) == 75
    said = capsys.readouterr().err
    assert said.startswith('HELD: the controller is being changed: linux') and 'for a test, since ' in said and f'pid {another.pid}' in said
    entry = journal.tail(1)[0]
    assert (entry['who'], entry['verb']) == ('deck', 'controller busy') and entry['held_by'].startswith('linux')


def test_a_hold_ends_with_its_process_however_that_ends(another):
    another.kill()
    another.wait()
    with holding.changing('the next'):
        pass


def test_a_hold_ends_with_its_block_and_what_the_block_started_does_not_keep_it():
    with pytest.raises(ValueError, match='the work failed'):
        with holding.changing('a test'):
            start([sys.executable, '-c', 'import time; time.sleep(600)'], close_fds=False)
            raise ValueError('the work failed')
    with holding.changing('the next'):
        pass


@pytest.mark.parametrize('left', [b'', b'{"session": "li', b'[]', b'{}', b'7', b'\xff'])
def test_a_holder_that_has_not_said_whose_it_is_still_holds(another, store, left):
    (store / 'leases' / 'unit.lock').write_bytes(left)
    with pytest.raises(holding.Held, match='being changed: a command that has not said whose it is'):
        with holding.changing('the next'):
            raise AssertionError('the block ran')


def test_a_longer_note_before_leaves_nothing_in_a_shorter_one(store):
    for purpose in ('a long purpose ' * 20, 'x'):
        with holding.changing(purpose):
            assert json.loads((store / 'leases' / 'unit.lock').read_text())['purpose'] == purpose


def test_a_holder_is_named_by_what_it_says_of_itself(another, store):
    (store / 'leases' / 'unit.lock').write_text('{"session": "linux", "purpose": "listening", "pid": 7, "started": 1.5}')
    with pytest.raises(holding.Held, match='being changed: linux, for listening, pid 7$'):
        with holding.changing('the next'):
            raise AssertionError('the block ran')


def test_a_refusal_that_cannot_be_recorded_is_still_the_refusal(another, store):
    (store / journal.NAME).unlink()
    (store / journal.NAME).mkdir()
    with pytest.raises(holding.Held, match='linux'):
        with holding.changing('the next'):
            raise AssertionError('the block ran')


def test_the_lock_s_file_stays_so_that_all_meet_at_one(store):
    found = set()
    for _ in range(2):
        with holding.changing('a test'):
            found.add((store / 'leases' / 'unit.lock').stat().st_ino)
        found.add((store / 'leases' / 'unit.lock').stat().st_ino)
    assert len(found) == 1


def test_without_a_store_nothing_is_changed(work, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv('XS_STORE', str(tmp_path / 'gone'))
    assert work(['deck', '--back'], 'program.back', lambda: pytest.fail('the work was begun')) == 1
    assert 'not a directory' in capsys.readouterr().err and not (tmp_path / 'gone').exists()


def test_deck_without_a_program_is_refused(capsys):
    assert cli.main(['deck']) == 1 and 'name the program to run' in capsys.readouterr().err


def test_a_hold_that_cannot_be_recorded_changes_nothing(work, store):
    (store / journal.NAME).mkdir()
    assert work(['deck', '--back'], 'program.back', lambda: pytest.fail('the work was begun')) == 2
