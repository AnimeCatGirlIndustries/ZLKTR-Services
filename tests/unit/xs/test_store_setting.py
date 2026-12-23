# SPDX-License-Identifier: MIT
"""Where xs finds this machine's store when the environment does not name it: git's configuration, as the
workspace keeps it (zlktr.store, zlktr.build)."""
import subprocess

import pytest

from zlktr_services.util import store
from zlktr_services.util.errors import Refused


def git(at, *args):
    subprocess.run(['git', '-C', str(at), *args], check=True, capture_output=True)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A workspace with a component checkout in it as a submodule would be; the environment names nothing,
    and the configuration is read where the component lies."""
    workspace, component = tmp_path / 'workspace', tmp_path / 'workspace' / 'component'
    component.mkdir(parents=True)
    git(workspace, 'init', '-q')
    git(component, 'init', '-q')
    for variable in (store.STORE_VARIABLE, store.BUILD_VARIABLE, 'GIT_CONFIG_COUNT'):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(store, 'HERE', component)
    store.setting.cache_clear()
    yield workspace, component
    store.setting.cache_clear()


def test_the_environment_unset_the_checkout_s_configuration_names_the_store(machine, tmp_path):
    _, component = machine
    git(component, 'config', 'zlktr.store', str(tmp_path / 'named'))
    git(component, 'config', 'zlktr.build', str(tmp_path / 'built'))
    assert store.store() == tmp_path / 'named'
    assert store.build() == tmp_path / 'built'
    assert store.relative(tmp_path / 'named' / 'images' / 'a') == 'store:images/a'


def test_a_submodule_reads_the_workspace_that_holds_it(machine, tmp_path):
    workspace, component = machine
    git(component, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'c')
    git(workspace, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(component), 'part')
    git(workspace, 'config', 'zlktr.store', str(tmp_path / 'shared'))
    store.HERE = workspace / 'part'
    assert store.store() == tmp_path / 'shared'


def test_the_environment_wins(machine, tmp_path, monkeypatch):
    _, component = machine
    git(component, 'config', 'zlktr.store', str(tmp_path / 'named'))
    monkeypatch.setenv(store.STORE_VARIABLE, str(tmp_path / 'chosen'))
    assert store.store() == tmp_path / 'chosen'


def test_named_nowhere_it_is_refused_and_says_both_ways(machine):
    with pytest.raises(Refused, match=r'XS_STORE is not set.*git config zlktr\.store'):
        store.store()


def test_a_setting_that_is_not_absolute_is_refused(machine):
    _, component = machine
    git(component, 'config', 'zlktr.store', 'store')
    with pytest.raises(Refused, match='absolute'):
        store.store()
