# SPDX-License-Identifier: MIT
"""Where xs finds this machine's store when the environment does not name it: git's configuration, as the
workspace keeps it (zlktr.store, zlktr.build)."""
import os
import subprocess
import sys

import pytest

from zlktr_services.util import store
from zlktr_services.util.errors import Refused


def git(at, *args):
    subprocess.run(['git', '-C', str(at), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                    '-c', 'protocol.file.allow=always', *args], check=True, capture_output=True)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A workspace that holds a component as a submodule, as the umbrella holds this project; the environment
    names nothing, only these repositories' own configuration is read, and xs is taken to lie in the component."""
    source, workspace = tmp_path / 'source', tmp_path / 'workspace'
    for repo in (source, workspace):
        repo.mkdir()
        git(repo, 'init', '-q')
    for variable in (store.STORE_VARIABLE, store.BUILD_VARIABLE, 'GIT_CONFIG_COUNT'):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    git(source, 'commit', '-q', '--allow-empty', '-m', 'c')
    git(workspace, 'submodule', 'add', '-q', str(source), 'component')
    monkeypatch.setattr(store, 'HERE', workspace / 'component')
    store.setting.cache_clear()
    yield workspace
    store.setting.cache_clear()


def named(workspace, key, path, make=True):
    if make:
        path.mkdir()
    git(workspace, 'config', key, str(path))


def test_a_test_never_reads_this_machine_s_setting(monkeypatch):
    """With the variables taken away, a test and a program it starts find no store: not the developer's."""
    monkeypatch.delenv(store.STORE_VARIABLE)
    monkeypatch.delenv(store.BUILD_VARIABLE)
    assert store.environment() == {}
    asked = 'from zlktr_services.util import store; print(store.environment())'
    assert subprocess.run([sys.executable, '-c', asked], capture_output=True, text=True, check=True).stdout.strip() == '{}'


def test_the_workspace_s_setting_names_the_store_for_its_submodule(machine, tmp_path):
    named(machine, 'zlktr.store', tmp_path / 'shared')
    named(machine, 'zlktr.build', tmp_path / 'built')
    assert store.store() == tmp_path / 'shared'
    assert store.build() == tmp_path / 'built'
    assert store.relative(tmp_path / 'shared' / 'images' / 'a') == 'store:images/a'
    assert store.relative(tmp_path / 'built' / 'loader' / 'b') == 'build:loader/b'
    assert store.environment() == {'XS_STORE': str(tmp_path / 'shared'), 'ZLKTR_BUILD_DIR': str(tmp_path / 'built')}


def test_a_linked_worktree_of_the_submodule_reads_the_same_workspace(machine, tmp_path, monkeypatch):
    named(machine, 'zlktr.store', tmp_path / 'shared')
    git(machine / 'component', 'worktree', 'add', '-q', str(tmp_path / 'linked'))
    monkeypatch.setattr(store, 'HERE', tmp_path / 'linked')
    assert store.store() == tmp_path / 'shared'


def test_a_checkout_in_no_workspace_reads_its_own_configuration(machine, tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'HERE', tmp_path / 'source')
    named(tmp_path / 'source', 'zlktr.store', tmp_path / 'own')
    assert store.store() == tmp_path / 'own'


def test_the_environment_wins_and_an_empty_variable_names_nothing(machine, tmp_path, monkeypatch):
    named(machine, 'zlktr.store', tmp_path / 'shared')
    (tmp_path / 'chosen').mkdir()
    monkeypatch.setenv(store.STORE_VARIABLE, str(tmp_path / 'chosen'))
    assert store.store() == tmp_path / 'chosen'
    monkeypatch.setenv(store.STORE_VARIABLE, '')
    assert store.store() == tmp_path / 'shared'


def test_named_nowhere_it_is_refused_and_says_both_ways(machine):
    with pytest.raises(Refused, match=r'XS_STORE is not set.*git config zlktr\.store'):
        store.store()
    with pytest.raises(Refused, match=r'ZLKTR_BUILD_DIR is not set.*git config zlktr\.build'):
        store.build()


def test_a_name_that_is_not_absolute_is_refused_whichever_names_it(machine, monkeypatch):
    git(machine, 'config', 'zlktr.build', 'built')
    with pytest.raises(Refused, match='zlktr.build must name an absolute directory'):
        store.build()
    monkeypatch.setenv(store.STORE_VARIABLE, 'store')
    with pytest.raises(Refused, match='XS_STORE in the environment must name an absolute directory'):
        store.store()


def test_a_store_that_is_not_there_is_refused_and_not_made(machine, tmp_path, monkeypatch):
    """A stale or mistyped name would otherwise start a second set of leases in silence."""
    named(machine, 'zlktr.store', tmp_path / 'typo', make=False)
    with pytest.raises(Refused, match='zlktr.store names .*typo, which is not a directory'):
        store.store()
    monkeypatch.setenv(store.STORE_VARIABLE, str(tmp_path / 'stale'))
    with pytest.raises(Refused, match='XS_STORE in the environment names .*stale, which is not a directory'):
        store.store()
    assert not (tmp_path / 'typo').exists() and not (tmp_path / 'stale').exists()


def test_a_git_that_cannot_be_asked_is_said(machine, monkeypatch):
    monkeypatch.setenv('PATH', '')
    with pytest.raises(Refused, match='git could not be asked'):
        store.store()


def test_a_git_that_refuses_is_said(machine, tmp_path, monkeypatch):
    """Not taken for a machine that names nothing: the setting may be there."""
    monkeypatch.setattr(store, 'HERE', tmp_path / 'source')
    (tmp_path / 'source' / '.git' / 'config').write_text('[zlktr\n')
    with pytest.raises(Refused, match='git refused'):
        store.store()


def test_a_repository_git_will_not_read_is_said(machine, tmp_path, monkeypatch):
    """git refuses a repository another user owns, and then answers as if there were none."""
    named(machine, 'zlktr.store', tmp_path / 'shared')
    monkeypatch.setenv('GIT_TEST_ASSUME_DIFFERENT_OWNER', '1')
    with pytest.raises(Refused, match='git refused.*dubious ownership'):
        store.store()


def test_the_environment_alone_needs_no_git(machine, tmp_path, monkeypatch):
    """A job that names both directories is never refused for a git that is missing or will not read the checkout."""
    for variable, name in ((store.STORE_VARIABLE, 'chosen'), (store.BUILD_VARIABLE, 'built')):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(variable, str(tmp_path / name))
    for broken in ({'PATH': ''}, {'GIT_TEST_ASSUME_DIFFERENT_OWNER': '1'}):
        with monkeypatch.context() as now:
            for key, value in broken.items():
                now.setenv(key, value)
            store.setting.cache_clear()
            assert store.store() == tmp_path / 'chosen'
            assert store.environment() == {'XS_STORE': str(tmp_path / 'chosen'), 'ZLKTR_BUILD_DIR': str(tmp_path / 'built')}
            assert store.relative(tmp_path / 'built' / 'loader') == 'build:loader'


def test_a_build_directory_that_is_not_there_is_refused_and_not_made(machine, tmp_path, monkeypatch):
    """The same rule as the store's and the umbrella's tools': only tools/prepare-machine makes one, on a new host."""
    named(machine, 'zlktr.build', tmp_path / 'built')
    (tmp_path / 'built').rmdir()
    with pytest.raises(Refused, match=r'zlktr\.build names .*built, which is not a directory.*tools/prepare-machine'):
        store.build()
    monkeypatch.setenv(store.BUILD_VARIABLE, str(tmp_path / 'chosen'))
    with pytest.raises(Refused, match=r'ZLKTR_BUILD_DIR in the environment names .*chosen, which is not a directory'):
        store.build()
    assert not (tmp_path / 'built').exists() and not (tmp_path / 'chosen').exists()
    # naming it for a message, or passing it to a command, asks nothing of the directory
    assert store.relative(tmp_path / 'chosen' / 'loader') == 'build:loader'
    assert store.environment()['ZLKTR_BUILD_DIR'] == str(tmp_path / 'chosen')
