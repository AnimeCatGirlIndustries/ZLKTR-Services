# SPDX-License-Identifier: MIT
"""Which session does what on which component: the names in `xs lease status` and in the journal."""
import getpass
import json
import os
from pathlib import Path
import subprocess
import tempfile

from conftest import HUNG_SECONDS, SLEEP, XS, start, taken, until
import pytest

from zlktr_services import lease
from zlktr_services.util import journal
from zlktr_services.util.store import place, who


@pytest.fixture
def worktree():
    """An umbrella's worktree `deck-work` with a component and a directory in it, itself in no repository, as pytest's own
    directories may be."""
    with tempfile.TemporaryDirectory() as directory:
        yield laid(Path(directory) / 'deck-work')


def laid(root):
    (root / 'zlktr-services').mkdir(parents=True)
    (root / 'zlktr-xz' / 'src').mkdir(parents=True)
    (root / '.gitmodules').write_text('')
    (root / '.git').write_text('gitdir: elsewhere')
    (root / 'zlktr-xz' / '.git').write_text('gitdir: elsewhere')
    return root


@pytest.mark.parametrize('where, component, unnamed', [
    ('zlktr-xz/src', 'zlktr-xz', 'an unnamed session in deck-work'), ('.', 'umbrella', 'an unnamed session in deck-work'),
    ('..', None, 'an unnamed session')])
def test_a_command_is_its_sessions_on_the_component_it_was_started_in(worktree, monkeypatch, where, component, unnamed):
    monkeypatch.chdir(worktree / where)
    assert place()[0] == component and who() == unnamed
    monkeypatch.setenv('ZLKTR_HOLDER', 'deck')
    assert who() == 'deck'


def test_a_component_on_its_own_is_named_too(worktree, monkeypatch):
    (worktree / '.gitmodules').unlink()
    monkeypatch.chdir(worktree / 'zlktr-xz')
    assert place() == ('zlktr-xz', None) and who() == 'an unnamed session in zlktr-xz'


@pytest.mark.parametrize('name, shown', [('deck', 'deck'), ('', 'an unnamed session in deck-work')])
def test_status_says_which_session_runs_what_on_which_component(worktree, monkeypatch, name, shown):
    monkeypatch.setenv('ZLKTR_HOLDER', name)
    holder = start(XS + ['lease', 'run', 'build', '--for', 'zig build check', '--', *SLEEP], cwd=worktree / 'zlktr-xz')
    until(lambda: taken(holder))
    status = subprocess.run(XS + ['lease', 'status', 'build'], capture_output=True, text=True, timeout=HUNG_SECONDS)
    assert status.stdout.startswith(f'build: {shown} on zlktr-xz, for zig build check, since ')
    entry = journal.tail(1)[0]
    assert (entry['who'], entry['component'], entry['purpose']) == (shown, 'zlktr-xz', 'zig build check')
    assert getpass.getuser() not in json.dumps([entry['who'], status.stdout.split(',')[0]])


def test_a_worktree_inside_the_main_checkout_is_the_nearer_one(worktree, monkeypatch):
    inner = worktree / '.claude' / 'worktrees' / 'linux-work'
    monkeypatch.chdir(laid(inner) / 'zlktr-xz')
    assert place() == ('zlktr-xz', 'linux-work')


def test_a_repository_with_submodules_of_its_own_is_no_umbrella(worktree, monkeypatch):
    (worktree / 'zlktr-xz' / '.gitmodules').write_text('')
    monkeypatch.chdir(worktree / 'zlktr-xz')
    assert place() == ('zlktr-xz', 'deck-work')


def test_a_home_directory_kept_in_git_gives_no_name(worktree, monkeypatch):
    monkeypatch.setattr(Path, 'home', lambda: worktree)
    monkeypatch.chdir(worktree)
    assert place() == (None, None) and who() == 'an unnamed session'


def test_a_user_without_a_home_is_still_somewhere(worktree, monkeypatch):
    def none():
        raise RuntimeError('no home')
    monkeypatch.setattr(Path, 'home', none)
    monkeypatch.chdir(worktree / 'zlktr-xz')
    assert place() == ('zlktr-xz', 'deck-work')


def test_a_directory_that_is_gone_is_nowhere(worktree, monkeypatch):
    gone = worktree / 'gone'
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    assert place() == (None, None) and who() == 'an unnamed session'
    os.chdir(worktree)


@pytest.mark.parametrize('note, shown', [({'holder': 'deck'}, 'deck, for'), ({'holder': ''}, 'an unnamed session, for')])
def test_an_older_checkouts_holder_is_shown_by_what_it_wrote(note, shown):
    assert lease.describe(note | {'purpose': 'a run', 'pid': 1, 'started': 0}).startswith(shown)


def test_a_verbs_own_lease_says_the_component(worktree, monkeypatch):
    monkeypatch.chdir(worktree / 'zlktr-xz')
    with lease.taken('unit', 'load x by kexec'):
        assert lease.described(lease.holders('unit')).startswith('an unnamed session in deck-work on zlktr-xz, for load x by kexec')
    assert journal.tail(1)[0]['component'] == 'zlktr-xz'
