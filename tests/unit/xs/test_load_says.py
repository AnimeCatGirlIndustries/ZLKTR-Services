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
        self.tidied = 0

    def tidy(self, *commands):
        self.tidied += commands == ('kexec -u',)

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
        monkeypatch.setattr(remote, 'tidy', made.tidy)
        monkeypatch.setattr(kexec, 'supervised', lambda: True)
        monkeypatch.setattr(kexec, 'address', lambda: None)
        monkeypatch.setattr(kexec, 'plan', lambda data: dict(ready=True, blockers=[], boot_before=str(made.boot), command_line='x',
                                                             hand_over='the supervisor\'s restart'))
        monkeypatch.setattr(kexec.time, 'sleep', lambda s: None)
        return made
    return make


def earlier(seconds, verb='loaded', image=OLD, who='deck', device='hardware', **more):
    """A line of the journal from `seconds` ago."""
    at = time.strftime('%Y-%m-%dT%H:%M:%S%z', time.localtime(time.time() - seconds))
    with open(store.store() / journal.NAME, 'a') as f:
        f.write(json.dumps({'at': at, 'who': who, 'verb': verb, 'image': image} | ({'device': device} if device else {}) | more) + '\n')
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
    assert [entry['device'] for entry in journal.tail(2)] == ['hardware', 'hardware']


def test_no_answer_is_a_failure(controller, monkeypatch):
    made = controller(answers=False)
    monkeypatch.setattr(kexec, 'START_SECONDS', 0.01)
    with pytest.raises(unit.Unreachable):
        kexec.load(made.bytes)
    assert verbs() == ['load', 'load FAILED'] and made.tidied == 0
    assert journal.tail(1)[0]['reason'].startswith(f'Unreachable no answer as {made.next} by name')


def test_a_hand_over_that_fails_is_a_failure(controller, monkeypatch):
    made = controller()

    def run(command, **options):
        if command.startswith('nohup'):
            raise unit.Unreachable('the connection to 192.0.2.7 went')
        return made.run(command, **options)
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises(unit.Unreachable):
        kexec.load(made.bytes)
    assert verbs() == ['load', 'load FAILED']
    # the kernel does not stay loaded, and the journal has no address of the controller's
    assert made.tidied == 1 and journal.tail(1)[0]['reason'] == 'Unreachable the connection to <address> went'


@pytest.mark.parametrize('name', ['SIGTERM', 'SIGHUP', 'SIGINT'])
def test_a_load_ended_early_says_so(controller, name):
    made, number = controller(), getattr(signal, name)
    # whatever the tests' own caller ignores
    before = signal.default_int_handler if name == 'SIGINT' else signal.SIG_DFL
    outer = signal.signal(number, before)
    made.during = lambda: os.kill(os.getpid(), getattr(signal, name))
    try:
        with pytest.raises(KeyboardInterrupt if name == 'SIGINT' else SystemExit) as ended:
            kexec.load(made.bytes)
        assert name == 'SIGINT' or ended.value.code == 128 + number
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


@pytest.mark.parametrize('line, outcome', [('3.', 'load FAILED'), ('4.', 'load ended early'), ('5.', 'loaded')])
def test_a_load_whose_reader_has_gone_has_the_outcome_it_had(controller, line, outcome):
    made = controller()

    def say(text):
        if text.startswith(line):
            raise BrokenPipeError
    with pytest.raises(BrokenPipeError):
        kexec.load(made.bytes, say=say)
    assert verbs() == ['load', outcome] and made.started == (line != '3.') and made.tidied == (line == '3.')


@pytest.mark.parametrize('name', ['SIGTERM', 'SIGHUP', 'SIGINT'])
@pytest.mark.parametrize('at, outcomes', [('load', ['load ended early']), ('loaded', ['loaded'])])
def test_a_signal_while_an_entry_is_written_leaves_one_outcome(controller, monkeypatch, name, at, outcomes):
    made, number, record = controller(), getattr(signal, name), journal.record
    outer = signal.signal(number, signal.default_int_handler if name == 'SIGINT' else signal.SIG_DFL)

    def recorded(verb, **fields):
        # one before and one after: neither may cut the write off from what the command knows of it
        if verb in (at, 'load ended early'):
            os.kill(os.getpid(), number)
        entry = record(verb, **fields)
        if verb in (at, 'load ended early'):
            os.kill(os.getpid(), number)
        return entry
    monkeypatch.setattr(journal, 'record', recorded)
    try:
        with pytest.raises((KeyboardInterrupt, SystemExit)):
            kexec.load(made.bytes)
    finally:
        signal.signal(number, outer)
    assert verbs() == ['load', *outcomes] and made.tidied == (at == 'load') and made.started == (at == 'loaded')


def test_an_answer_is_not_undone_by_what_the_new_kernel_does_not_show(controller, monkeypatch):
    made = controller()

    def target():
        if made.started:
            raise unit.Unreachable('no tree')               # the stock kernel has none
        return 'hardware'
    monkeypatch.setattr(remote, 'target', target)
    kexec.load(made.bytes)
    assert verbs() == ['load', 'loaded']


def test_a_journal_that_cannot_take_the_load_leaves_no_kernel_loaded(controller, monkeypatch):
    made = controller()

    def full(verb, **fields):
        raise OSError('no room')
    monkeypatch.setattr(journal, 'record', full)
    with pytest.raises(OSError, match='no room'):
        kexec.load(made.bytes)
    assert made.tidied == 1 and not made.started


@pytest.mark.parametrize('line', [b'{"verb": "load"', b'\xff "loaded"', b'["load"]', b'{"note": "load"}', b'{"verb": "load", "image": "x"}',
                                  b'{"verb": ["load"], "at": "x", "who": "y"}'])
def test_a_line_that_cannot_be_read_is_passed_over(controller, line):
    controller()
    at = earlier(3600)
    with open(store.store() / journal.NAME, 'ab') as f:
        f.write(line + b'\n')
    assert kexec.running() == f'{OLD}, loaded by deck at {at}'


def test_what_runs_is_said_without_a_journal_and_without_a_tree(controller, monkeypatch, capsys):
    controller()

    def no_tree():
        raise unit.Unreachable('no tree')
    earlier(3600)
    monkeypatch.setattr(remote, 'target', no_tree)
    assert cli.main(['unit', 'status']) == 0
    monkeypatch.setattr(remote, 'target', lambda: 'hardware')
    monkeypatch.setenv('XS_STORE', '/nowhere/at/all')
    assert cli.main(['unit', 'status']) == 0
    assert [line.split('image ')[1] for line in capsys.readouterr().out.splitlines()] == [f'{OLD}, started by kexec'] * 2


def test_an_older_xs_names_no_kind_of_controller_and_its_load_counts(controller):
    controller()
    earlier(3600)
    at = earlier(60, who='linux', device=None)
    assert kexec.running() == f'{OLD}, loaded by linux at {at}'


@pytest.mark.parametrize('image', [OLD, 'bbbbbbbbbbbb'])
def test_a_load_that_failed_takes_nothing_from_the_one_that_runs(controller, image):
    controller()
    at = earlier(3600)
    earlier(61, 'load', image=image, who='linux')
    failed = earlier(60, 'load FAILED', image=image, who='linux', handed_over=False)
    assert kexec.running() == f'{OLD}, loaded by deck at {at}; the last load, of {image}, was by linux at {failed} (load FAILED)'


@pytest.mark.parametrize('more', [{'handed_over': True}, {}])           # an older xs says nothing of it
@pytest.mark.parametrize('who', ['deck', 'linux'])
def test_an_image_that_answers_late_is_the_last_loads(controller, who, more):
    controller()
    earlier(3600, who=who)
    earlier(301, 'load', who='linux')
    at = earlier(120, 'load FAILED', who='linux', **more)
    assert kexec.running() == f'{OLD}, loaded by linux at {at}'


def test_a_failed_loads_beginning_is_not_taken_for_an_earlier_load(controller):
    controller()
    at = earlier(3600, 'load', who='linux')         # killed: no outcome
    earlier(61, 'load', who='linux')
    failed = earlier(60, 'load FAILED', who='linux', handed_over=False)
    assert kexec.running() == f'{OLD}, loaded by linux at {at}; the last load, of {OLD}, was by linux at {failed} (load FAILED)'


@pytest.mark.parametrize('name', ['SIGTERM', 'SIGHUP', 'SIGINT'])
@pytest.mark.parametrize('at', ['entry', 'tidy'])
def test_a_signal_while_a_failure_is_cleared_up_waits_for_it(controller, monkeypatch, name, at):
    made, number, failed = controller(), getattr(signal, name), journal.failed
    outer = signal.signal(number, signal.default_int_handler if name == 'SIGINT' else signal.SIG_DFL)

    def run(command, **options):
        if command.startswith('nohup'):
            raise unit.Unreachable('the connection went')
        return made.run(command, **options)

    def entry(verb, **fields):
        if at == 'entry':
            os.kill(os.getpid(), number)
        failed(verb, **fields)

    def tidy(*commands):
        if at == 'tidy':
            os.kill(os.getpid(), number)
        made.tidy(*commands)
    monkeypatch.setattr(unit, 'run', run)
    monkeypatch.setattr(journal, 'failed', entry)
    monkeypatch.setattr(remote, 'tidy', tidy)
    try:
        with pytest.raises((KeyboardInterrupt, SystemExit)):
            kexec.load(made.bytes)
    finally:
        signal.signal(number, outer)
    assert verbs() == ['load', 'load FAILED'] and made.tidied == 1


def test_a_signal_while_the_restart_is_asked_for_undoes_nothing(controller, monkeypatch):
    made = controller()

    def run(command, **options):
        if command.startswith('nohup'):
            raise KeyboardInterrupt
        return made.run(command, **options)
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises(KeyboardInterrupt):
        kexec.load(made.bytes)
    assert verbs() == ['load', 'load ended early'] and made.tidied == 0


def test_a_connection_that_will_not_close_is_after_the_hand_over(controller, monkeypatch):
    made = controller()

    def close():
        raise unit.Unreachable('timed out')
    monkeypatch.setattr(unit, 'close', close)
    with pytest.raises(unit.Unreachable):
        kexec.load(made.bytes)
    assert verbs() == ['load', 'load FAILED'] and journal.tail(1)[0]['handed_over'] and made.tidied == 0


def test_a_load_refused_at_the_last_look_has_no_entry(controller, monkeypatch):
    made = controller()
    monkeypatch.setattr(kexec, 'supervised', lambda: False)
    monkeypatch.setattr(kexec, 'clean_runtime', lambda: ['a mount'])
    with pytest.raises(store.Refused, match='a mount'):
        kexec.load(made.bytes)
    assert verbs() == [] and made.tidied == 1


def test_a_journal_that_fails_later_does_not_hide_the_failure(controller, monkeypatch):
    made, record = controller(answers=False), journal.record

    def full(verb, **fields):
        if verb != 'load':
            raise OSError('no room')
        return record(verb, **fields)
    monkeypatch.setattr(journal, 'record', full)
    monkeypatch.setattr(kexec, 'START_SECONDS', 0)
    with pytest.raises(unit.Unreachable, match='no answer as'):
        kexec.load(made.bytes)


@pytest.mark.parametrize('verb', ['load', 'load ended early'])
def test_a_load_with_no_known_end_is_taken_as_the_one_that_runs(controller, verb):
    controller()
    earlier(3600)
    at = earlier(60, verb, who='linux')
    assert kexec.running() == f'{OLD}, loaded by linux at {at}'


def test_a_load_of_another_image_alone_is_not_named_as_this_ones(controller):
    controller()
    at = earlier(60, image='bbbbbbbbbbbb')
    assert kexec.running() == f'{OLD}, started by kexec; the last load, of bbbbbbbbbbbb, was by deck at {at} (loaded)'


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
