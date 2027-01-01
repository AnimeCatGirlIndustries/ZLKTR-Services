# SPDX-License-Identifier: MIT
"""A load says what it replaces and whose load that was, and has an outcome in the journal however it ends."""
import json
import os
import signal
import time

import pytest

from zlktr_services import cli, unit
from zlktr_services.delivery import kexec, remote
from zlktr_services.image import payload
from zlktr_services.util import journal, store

OLD = 'aaaaaaaaaaaa'


class Controller:
    """Runs `image` until a loaded one is started, which it then answers as; `answers` False: it never does."""
    def __init__(self, image=OLD, source='kexec', answers=True):
        self.image, self.source, self.answers, self.boot, self.loaded, self.started = image, source, answers, 1, None, 0
        self.during = lambda: None              # what happens while the new kernel is waited for

    def run(self, command, data=None, timeout=30, check=True, named=False, fresh=False):
        words = f'console=ttymxc0 zlktr.image={self.image} zlktr.source={self.source}'
        if command == 'cat /proc/cmdline':
            return words.encode()
        if command.startswith('kexec -l'):
            self.loaded = True
        elif command == 'cat /sys/kernel/kexec_loaded':
            return b'1' if self.loaded else b'0'
        elif command.startswith('nohup'):
            self.started += 1
            if self.answers:
                self.image, self.source, self.boot = self.next, 'kexec', self.boot + 1
        elif command.startswith('cat /proc/sys/kernel/random/boot_id /proc/cmdline'):
            self.during()
            if not self.answers:
                raise unit.Unreachable('no answer')
            return f'{self.boot}\n{words}'.encode()
        return b''


@pytest.fixture
def controller(monkeypatch, fits):
    image = (fits() / 'boot.itb').read_bytes()

    def make(**options):
        made = Controller(**options)
        made.next, made.bytes = payload.inspect(image).image_id, image
        monkeypatch.setattr(unit, 'run', made.run)
        monkeypatch.setattr(unit, 'close', lambda: None)
        monkeypatch.setattr(remote, 'target', lambda: 'hardware')
        monkeypatch.setattr(remote, 'stage', lambda *a, **k: {})
        monkeypatch.setattr(remote, 'tidy', lambda *a: None)
        monkeypatch.setattr(kexec, 'supervised', lambda: True)
        monkeypatch.setattr(kexec, 'address', lambda: None)
        monkeypatch.setattr(kexec, 'plan', lambda data: dict(ready=True, blockers=[], boot_before=str(made.boot), command_line='x',
                                                             hand_over='the supervisor\'s restart'))
        monkeypatch.setattr(kexec.time, 'sleep', lambda s: None)
        return made
    return make


def earlier(seconds, verb='loaded', image=OLD, who='deck', device='hardware'):
    """A line of the journal from `seconds` ago."""
    at = time.strftime('%Y-%m-%dT%H:%M:%S%z', time.localtime(time.time() - seconds))
    with open(store.store() / journal.NAME, 'a') as f:
        f.write(json.dumps({'at': at, 'who': who, 'verb': verb, 'image': image, 'device': device}) + '\n')
    return at


def verbs():
    return [entry['verb'] for entry in journal.tail(20)]


def test_a_load_says_what_runs_and_who_loaded_it_when(controller, capsys):
    made, at = controller(), earlier(3600)
    kexec.load(made.bytes)
    assert f'{OLD}, loaded by deck at {at}' in capsys.readouterr().out.splitlines()[0]


def test_what_was_not_loaded_by_kexec_is_nobodys_load(controller, capsys):
    made = controller(source='nand-b')
    earlier(3600)                                # the same image, loaded once, before a power cycle
    kexec.load(made.bytes)
    assert capsys.readouterr().out.splitlines()[0].endswith(f'{OLD}, started by nand-b')


def test_an_emulated_controllers_load_is_not_the_units(controller, capsys):
    made = controller()
    earlier(20, device='emulator')
    kexec.load(made.bytes)
    assert 'started by kexec' in capsys.readouterr().out.splitlines()[0] and made.started == 1
    assert [journal.last((verb,))['device'] for verb in ('load', 'loaded')] == ['hardware', 'hardware']


def test_no_answer_is_a_failure(controller, monkeypatch):
    made = controller(answers=False)
    monkeypatch.setattr(kexec, 'START_SECONDS', 0.01)
    with pytest.raises(unit.Unreachable):
        kexec.load(made.bytes)
    assert verbs() == ['load', 'load FAILED']


def test_a_hand_over_that_fails_is_a_failure(controller, monkeypatch):
    made = controller()

    def run(command, **options):
        if command.startswith('nohup'):
            raise unit.Unreachable('the connection went')
        return made.run(command, **options)
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises(unit.Unreachable):
        kexec.load(made.bytes)
    assert verbs() == ['load', 'load FAILED']


@pytest.mark.parametrize('name', ['SIGTERM', 'SIGHUP', 'SIGINT'])
def test_a_load_ended_early_says_so(controller, name):
    made, number = controller(), getattr(signal, name)
    # whatever the tests' own caller ignores
    before = signal.default_int_handler if name == 'SIGINT' else signal.SIG_DFL
    outer = signal.signal(number, before)
    made.during = lambda: os.kill(os.getpid(), getattr(signal, name))
    try:
        with pytest.raises(KeyboardInterrupt if name == 'SIGINT' else SystemExit):
            kexec.load(made.bytes)
        assert signal.getsignal(number) == before
    finally:
        signal.signal(number, outer)
    last = journal.tail(1)[0]
    assert (last['verb'], last['image']) == ('load ended early', made.next) and verbs() == ['load', 'load ended early']


def test_a_hang_up_its_caller_ignores_does_not_end_it(controller):
    made, outer = controller(), signal.signal(signal.SIGHUP, signal.SIG_IGN)
    made.during = lambda: os.kill(os.getpid(), signal.SIGHUP)
    try:
        kexec.load(made.bytes)
    finally:
        signal.signal(signal.SIGHUP, outer)
    assert verbs() == ['load', 'loaded']


def test_a_load_whose_reader_has_gone_has_an_outcome(controller):
    made = controller()

    def say(text):
        if text.startswith('4.'):
            raise BrokenPipeError
    with pytest.raises(BrokenPipeError):
        kexec.load(made.bytes, say=say)
    assert verbs() == ['load', 'load ended early']


def test_status_says_who_loaded_what_runs(controller, capsys):
    controller()
    at = earlier(5)
    assert cli.main(['unit', 'status']) == 0
    assert f'{OLD}, loaded by deck at {at}' in capsys.readouterr().out


def test_a_second_load_right_after_says_whose_it_replaces_and_goes_on(controller, monkeypatch, capsys):
    made = controller()
    monkeypatch.setenv('ZLKTR_HOLDER', 'deck')
    kexec.load(made.bytes)
    monkeypatch.setenv('ZLKTR_HOLDER', 'linux')
    capsys.readouterr()
    kexec.load(made.bytes)
    assert f'{made.next}, loaded by deck at ' in capsys.readouterr().out.splitlines()[0] and made.started == 2
    assert [entry['who'] for entry in journal.tail(4)] == ['deck', 'deck', 'linux', 'linux']
