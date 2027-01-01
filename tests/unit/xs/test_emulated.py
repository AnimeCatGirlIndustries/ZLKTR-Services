# SPDX-License-Identifier: MIT
"""How the programs of tests/emulator/ start a machine and bound a load on it: no emulator here, a stand-in for its
command that answers as the launcher does."""
import json
import subprocess
import sys
from types import SimpleNamespace

import load
import machine
import pytest

from zlktr_services.delivery import kexec

TREE = '/dts-v1/;\n/ { aliases { ethernet0 = "/soc/ethernet@2188000"; }; soc { ethernet@2188000 { }; }; };\n'
# It knows the launcher's options alone, says what it was given, and ends before a machine is there
LAUNCHER = f'''#!{sys.executable}
import argparse, json, os, sys
parser = argparse.ArgumentParser(allow_abbrev=False)
direct = parser.add_subparsers(dest='verb').add_parser('direct', allow_abbrev=False)
direct.add_argument('--counted', action='store_true')
for option in ('run', 'kernel', 'dtb', 'initrd', 'nand'):
    direct.add_argument('--' + option)
print(json.dumps(dict(vars(parser.parse_args()), build=os.environ.get('ZLKTR_BUILD_DIR'))))
sys.exit(1)
'''


@pytest.fixture
def kernel(tmp_path):
    subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb', '-o', str(tmp_path / 'imx6q-xdj-xz-emu.dtb'), '-'], input=TREE.encode(),
                   check=True, capture_output=True)
    return tmp_path


def test_a_machine_starts_at_once_on_the_counted_clock_and_is_recorded_in_this_hosts_build_store(kernel, tmp_path, monkeypatch):
    """No option of a turn to wait for, which the launcher refuses; and the build store as xs resolved it, since the
    launcher reads its environment alone."""
    launcher = tmp_path / 'zlktr-emu'
    launcher.write_text(LAUNCHER)
    launcher.chmod(0o755)
    monkeypatch.setattr(machine.store, 'environment', lambda: {'ZLKTR_BUILD_DIR': '/the/build/store'})
    monkeypatch.setattr(machine, 'LOOK_SECONDS', 0.01)
    with pytest.raises(RuntimeError, match='ended before the machine answered') as ended:
        with machine.started(launcher, kernel, tmp_path / 'root', tmp_path / 'console.log', nand=tmp_path / 'chip'):
            pass
    given = json.loads(str(ended.value).split('answered: ', 1)[1])
    assert given['counted'] and given['nand'] == str(tmp_path / 'chip')
    assert given['build'] == '/the/build/store'


def test_a_machine_that_stops_in_the_middle_of_an_answer_is_asked_again(tmp_path, monkeypatch):
    (tmp_path / 'run').mkdir()
    (tmp_path / 'run' / 'machine.json').write_text('{"ssh_port": 7}')
    monkeypatch.setattr(machine, 'LOOK_SECONDS', 0.01)
    monkeypatch.setattr(machine, 'ANSWER_SECONDS', 0.1)
    asked = []

    def ssh(port):
        asked.append(port)
        return ['sh', '-c', 'exec sleep 20' if len(asked) == 1 else 'true', 'sh']
    monkeypatch.setattr(machine, 'ssh', ssh)
    assert machine.up(tmp_path, SimpleNamespace(poll=lambda: None)) == 7
    assert len(asked) > 1


def test_only_an_emulated_controller_is_taken_for_one(monkeypatch):
    own = machine.unit.ssh
    monkeypatch.setattr(machine.remote, 'target', lambda: 'emulator')
    with machine.controller(7):
        assert machine.unit.ssh(named=True, fresh=True) == machine.ssh(7)
    assert machine.unit.ssh is own
    monkeypatch.setattr(machine.remote, 'target', lambda: 'hardware')
    with pytest.raises(SystemExit, match='no emulated controller'):
        with machine.controller(7):
            raise AssertionError('the block ran')
    assert machine.unit.ssh is own


def test_a_load_on_an_emulated_controller_has_longer_than_the_controllers_limit(monkeypatch):
    limits = []
    monkeypatch.setattr(machine.remote, 'target', lambda: 'emulator')
    monkeypatch.setattr(load.payload, 'read', lambda path: SimpleNamespace(data=b'', image_id='x'))
    monkeypatch.setattr(load.unit, 'text', lambda command, **options: 'boot')
    monkeypatch.setattr(kexec, 'plan', lambda data: dict(ready=True))
    monkeypatch.setattr(kexec, 'address', lambda: None)

    def loaded(data):
        limits.append(kexec.START_SECONDS)
        raise InterruptedError
    monkeypatch.setattr(kexec, 'load', loaded)
    own = kexec.START_SECONDS
    with pytest.raises(InterruptedError):
        load.loads(1, ['image'])
    assert limits[0] > own == kexec.START_SECONDS


def test_every_command_on_an_emulated_controller_has_longer_than_on_the_controller(monkeypatch):
    """The product's limits are of the host's time and for the controller; each keeps its proportion here."""
    given, own = [], machine.unit.run
    monkeypatch.setattr(machine.unit.subprocess, 'run', lambda line, **options: given.append((line, options['timeout'])) or
                        SimpleNamespace(returncode=0, stdout=b'', stderr=b''))
    monkeypatch.setattr(machine.remote, 'target', lambda: 'emulator')
    with machine.controller(7):
        machine.unit.text('true')
        machine.unit.run('true', b'data', timeout=60)
        machine.unit.run('true', timeout=1800)
        machine.unit.run('true', timeout=9000)
    assert [limit for _, limit in given] == [30 * machine.SLOWER, 60 * machine.SLOWER, machine.LONGEST_SECONDS, 9000]
    connects = [word for word in given[0][0] if word.startswith('ConnectTimeout=')]
    assert connects[0] == f'ConnectTimeout={machine.ANSWER_SECONDS}'         # ssh takes the first
    assert machine.unit.run is own
