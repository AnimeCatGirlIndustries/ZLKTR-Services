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


@pytest.mark.parametrize('words', [
    ['load', 'x'], ['deck', 'x'], ['deck', '--back'], ['bootenv', 'write', '--file', 'x'],
    *(['kernel', verb, 'a', 'x'] for verb in ('install', 'restore')), *(['flashroot', verb, 'x'] for verb in ('install', 'update', 'restore')),
    *(['bootloader', verb, 'x'] for verb in ('install', 'restore', 'arm', 'restart'))], ids=' '.join)
def test_every_command_that_changes_the_controller_is_refused_while_another_does(another, monkeypatch, capsys, tmp_path, words):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'x').write_bytes(b'')
    monkeypatch.setattr(cli.payload, 'read', lambda path: SimpleNamespace(image_id='x', data=b''))
    monkeypatch.setattr(cli.unit, 'run', lambda *a, **o: pytest.fail('the controller was asked'))
    assert cli.main(words) == 75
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


@pytest.mark.parametrize('left', [b'', b'{"session": "li', b'[]', b'{"session": 7}', b'\xff'])
def test_a_holder_that_has_not_said_whose_it_is_still_holds(another, store, left):
    (store / 'leases' / 'unit.lock').write_bytes(left)
    with pytest.raises(holding.Held, match='being changed: a command that has not said whose it is'):
        with holding.changing('the next'):
            raise AssertionError('the block ran')


def test_a_longer_note_before_leaves_nothing_in_a_shorter_one(store):
    for purpose in ('a long purpose ' * 20, 'x'):
        with holding.changing(purpose):
            assert json.loads((store / 'leases' / 'unit.lock').read_text())['purpose'] == purpose
