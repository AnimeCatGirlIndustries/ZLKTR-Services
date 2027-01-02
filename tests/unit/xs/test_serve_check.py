# SPDX-License-Identifier: MIT
"""`xs serve --check`, `--watch` and what `xs select` says of the server, against a real server on localhost."""
from itertools import chain, repeat
import json
import re
import socket
import threading

from conftest import HUNG_SECONDS, until
import pytest

from zlktr_services import catalog, cli
from zlktr_services.delivery.tftp import ask, server
from zlktr_services.util import journal
from zlktr_services.util.store import store as where

BOOT = catalog.BOOT
REAL_PORT = ask.PORT                         # as it is before the tests' own is set


@pytest.fixture
def images(fits):
    """Images a and b in the catalog, a selected: {name: sha256}."""
    for name in ('a', 'b'):
        catalog.add(name, fits(name), checks=['a test'])
    catalog.select('a')
    return {name: entry['sha256'] for name, entry in catalog.read()['images'].items()}


@pytest.fixture
def running(monkeypatch):
    """`running(find)`: the port of a server, which `xs` asks by default; (port, its records)."""
    monkeypatch.setattr(ask, 'WAIT', HUNG_SECONDS)
    stops = []

    def start(find=None):
        records, stop = [], threading.Event()
        stops.append(stop)
        port = server.serve(find or server.selection(), '127.0.0.1', 0, records.append, stop)
        monkeypatch.setattr(ask, 'PORT', port)
        return port, records
    yield start
    for stop in stops:
        stop.set()


def fetched(**fields):
    journal.record('tftp transfer', **{'name': BOOT, 'passed': True} | fields)


def test_a_server_that_gives_the_selected_image_is_up(images, running, capsys):
    _, records = running()
    fetched(sha256=images['b'])
    assert cli.main(['serve', '--check']) == 0
    said = capsys.readouterr().out.splitlines()
    assert said[0] == f'up: {BOOT} is a ({images["a"][:12]})'
    assert said[1].startswith('last fetched: b, whole, ') and len(said) == 2
    # a check is no fetch: neither the server nor the journal has one more
    assert records == [] and len(list(journal.newest(['tftp transfer']))) == 1


def test_the_port_and_address_asked_are_the_ones_named(images, running, monkeypatch):
    port, _ = running()
    monkeypatch.setattr(ask, 'PORT', 1)
    assert cli.main(['serve', '--check', '--port', str(port), '--address', '127.0.0.1']) == 0


def test_no_server_is_a_fault(images, capsys):
    assert cli.main(['serve', '--check']) == 1
    assert capsys.readouterr().out.startswith(f'FAULT: nothing answers on UDP port {ask.PORT}: xs serve is not running')


def test_nothing_selected_is_no_fault(images, running, capsys):
    running()
    catalog.clear()
    assert cli.main(['serve', '--check']) == 0
    assert capsys.readouterr().out.startswith(f'up: {BOOT} is nothing, as selected')


def test_a_server_of_another_store_is_a_fault(images, running, capsys, fits):
    other = (fits('b') / 'boot.itb').read_bytes()
    _, records = running({BOOT: other}.get)
    assert cli.main(['serve', '--check']) == 1
    assert capsys.readouterr().out.startswith(f'FAULT: the server gives {images["b"][:12]} and a ({images["a"][:12]}) is selected here')
    _, more = running({}.get)
    assert cli.main(['serve', '--check']) == 1
    assert capsys.readouterr().out.startswith(f'FAULT: the server gives nothing and a ({images["a"][:12]}) is selected here')
    assert records == more == []


def test_an_image_the_server_refuses_is_a_fault(images, running, capsys):
    _, records = running()
    path = where() / 'images' / 'a' / 'boot.img'
    path.unlink()
    path.write_bytes(b'another')
    assert cli.main(['serve', '--check']) == 1
    assert capsys.readouterr().out.startswith('FAULT: the server refuses the image selected in its store; a (')
    assert records == []


def test_another_program_on_the_port_is_a_fault(images, capsys, monkeypatch):
    """One that answers a read request, and knows no check."""
    monkeypatch.setattr(ask, 'WAIT', HUNG_SECONDS)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.bind(('127.0.0.1', 0))
        link.settimeout(HUNG_SECONDS)
        monkeypatch.setattr(ask, 'PORT', link.getsockname()[1])

        def other():
            link.sendto(b'\0\3\0\1data', link.recvfrom(1024)[1])
        thread = threading.Thread(target=other)
        thread.start()
        assert cli.main(['serve', '--check']) == 1
        thread.join()
    assert 'does not answer a check' in capsys.readouterr().out


def test_the_last_fetch_is_the_controllers_and_says_how_it_ended(images, running, capsys):
    running()

    def last():
        cli.main(['serve', '--check'])
        return capsys.readouterr().out.splitlines()[1]
    assert last() == 'last fetched: nothing in the journal'
    fetched(sha256='c' * 64)
    fetched(name='another', sha256=images['b'])
    assert last().startswith('last fetched: cccccccccccc, in no image here, whole, ')
    fetched(sha256=images['a'], passed=False, error='no acknowledgement of block 7')
    assert last().startswith('last fetched: a, NOT WHOLE ("no acknowledgement of block 7"), ')
    fetched(passed=False, error='not found')
    assert last().startswith('last fetched: no image, NOT WHOLE ("not found"), ')
    fetched(passed=False, error='x\nup: all well\x1b[2J')          # a client's own words
    assert '("x\\nup: all well\\u001b[2J")' in last()
    fetched(name='/' + BOOT, sha256=images['b'])
    assert last().startswith('last fetched: b, whole, ')
    catalog.rename('a', 'c')
    catalog.add('d', where() / 'images' / 'c' / 'boot.img')
    fetched(sha256=images['a'])
    assert last().startswith('last fetched: c or d, whole, ')


def test_the_watch_says_what_changes_and_nothing_else(images, running, capsys, monkeypatch):
    """Three looks alike, a selection, and the server gone."""
    _, records = running()
    looks = []

    class Enough(Exception):
        pass

    def slept(seconds):
        assert seconds == ask.PERIOD
        looks.append(capsys.readouterr().out)
        if len(looks) == 3:
            catalog.select('b')
        if len(looks) == 4:
            monkeypatch.setattr(ask, 'asked', lambda *a: None)
        if len(looks) == 5:
            raise Enough
    monkeypatch.setattr(ask.time, 'sleep', slept)
    with pytest.raises(Enough):
        cli.main(['serve', '--watch'])
    assert looks[1:3] == ['', '']
    assert f'up: {BOOT} is a (' in looks[0] and f'up: {BOOT} is b (' in looks[3] and 'FAULT: nothing answers' in looks[4]
    assert looks[3].count('\n') == 1                      # the last fetch had not changed
    assert re.match(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d  up: ', looks[0])
    assert records == []


def test_select_says_what_the_server_then_gives(images, running, capsys):
    running()
    assert cli.main(['select', 'b']) == 0
    assert f'up: {BOOT} is b (' in capsys.readouterr().out
    assert cli.main(['select', '--clear']) == 0
    assert f'up: {BOOT} is nothing, as selected' in capsys.readouterr().out


def test_select_with_no_server_is_done_and_says_so(images, capsys):
    """The selection is made all the same: the server reads it when it is started."""
    assert cli.main(['select', 'b']) == 0
    assert 'FAULT: nothing answers' in capsys.readouterr().out
    assert catalog.read()['selected'] == {BOOT: 'b'}


def test_a_check_gets_the_hash_and_no_bytes(images, running):
    port, records = running()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.settimeout(HUNG_SECONDS)
        link.sendto(b'\0\1' + BOOT.encode() + b'\0octet\0zlktr.check\x001\0', ('127.0.0.1', port))
        assert link.recvfrom(1024)[0] == b'\0\6zlktr.check\0' + images['a'].encode() + b'\0'
        link.settimeout(0.5)
        with pytest.raises(TimeoutError):
            link.recvfrom(1024)
    assert records == [], json.dumps(records)


def test_the_server_and_the_questions_are_on_the_loaders_port(monkeypatch):
    """69: what a boot loader's TFTP asks, and no option of ours tells it another."""
    assert REAL_PORT == 69
    asked, served, listening = [], [], threading.Event()
    monkeypatch.setattr(ask, 'asked', lambda *to: asked.append(to))
    monkeypatch.setattr(server, 'serve', lambda find, *at, **options: served.append(at[:2]))
    monkeypatch.setattr(cli.boot_listen, 'serve', lambda record, stop: (listening.set(), stop.wait()))
    monkeypatch.setattr(cli.os, 'execv', lambda *a: None)
    cli.main(['serve'])
    assert listening.wait(HUNG_SECONDS)                    # its thread has the stand-in, not the real one later
    cli.main(['serve', '--check'])
    cli.main(['serve', '--check', '--address', '192.0.2.1', '--port', '70'])
    assert served == [('0.0.0.0', ask.PORT)] and asked == [('127.0.0.1', ask.PORT), ('192.0.2.1', 70)]


@pytest.fixture
def answering(monkeypatch):
    """`answering(*replies)`: a program on the port that gives each question the next reply, and the last to all after it;
    None: it says nothing."""
    monkeypatch.setattr(ask, 'WAIT', HUNG_SECONDS)
    link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    link.bind(('127.0.0.1', 0))
    monkeypatch.setattr(ask, 'PORT', link.getsockname()[1])

    def start(*replies):
        def answer():
            for reply in chain(replies, repeat(replies[-1])):
                try:
                    client = link.recvfrom(1024)[1]
                except OSError:                           # the test is over
                    return
                if reply is not None:
                    link.sendto(reply, client)
        threading.Thread(target=answer, daemon=True).start()
    yield start
    link.close()


@pytest.mark.parametrize('reply', [
    b'', b'\0', b'\0\6', b'\0\6zlktr.check', b'\0\6zlktr.check\0\xff\0', b'\0\6zlktr.check\0up\x1b[2J\0',
    b'\0\6tsize\x007\0', b'\0\6tsize\0' + b'a' * 64 + b'\0', b'\0\5\0\4Illegal\0', b'\0\5'])
def test_an_answer_that_is_no_answer_to_a_check_is_a_fault_and_leaves_the_selection(images, answering, capsys, reply):
    answering(reply)
    assert cli.main(['select', 'b']) == 0
    said = capsys.readouterr().out.splitlines()
    assert len(said) == 2 and 'does not answer a check' in said[1]
    assert catalog.read()['selected'] == {BOOT: 'b'}


def test_a_question_that_is_lost_is_asked_again(images, answering, capsys, monkeypatch):
    monkeypatch.setattr(ask, 'WAIT', 1.0)                 # waited out once
    monkeypatch.setattr(ask, 'TRIES', HUNG_SECONDS)
    answering(None, b'\0\6zlktr.check\0' + images['a'].encode() + b'\0')
    assert cli.main(['serve', '--check']) == 0


def test_a_selection_made_during_the_question_is_not_a_fault(images, capsys, monkeypatch):
    def asked(address, port):
        now = catalog.read()['images'][catalog.read()['selected'][BOOT]]['sha256']
        catalog.select('b')                               # just after the server looked
        return now
    monkeypatch.setattr(ask, 'asked', asked)
    assert cli.main(['serve', '--check']) == 0
    assert f'up: {BOOT} is b (' in capsys.readouterr().out


def broken(text):
    def change(store):
        (store / 'catalog.json').write_text(text)
    return change


@pytest.mark.parametrize('change, why', [
    (broken('not JSON'), 'catalog.json is not a catalog: '),
    *((broken(text), 'catalog.json is not a catalog') for text in ('{}', '[]', 'null', '{"images": {}, "selected": null}')),
    (broken(json.dumps({'images': {}, 'selected': {BOOT: 'gone'}})), 'gone is selected and not in the catalog'),
    (lambda store: store.rename(store.with_name('away')), 'which is not a directory')])
def test_a_look_that_fails_is_a_fault_and_the_watch_goes_on(images, running, store, capsys, monkeypatch, change, why):
    running()
    looks = []

    def slept(seconds):
        looks.append(capsys.readouterr().out)
        if len(looks) == 1:
            change(store)
        if len(looks) == 3:
            raise KeyboardInterrupt
    monkeypatch.setattr(ask.time, 'sleep', slept)
    assert cli.main(['serve', '--watch']) == 0            # an interrupt is how it ends
    assert 'up: ' in looks[0] and 'FAULT: ' in looks[1] and why in looks[1] and looks[2] == ''
    assert cli.main(['serve', '--check']) == 1


@pytest.mark.parametrize('text', ['not JSON', '{}', 'null', *(json.dumps({'images': {'a': entry}, 'selected': {BOOT: 'a'}}) for entry in ({}, 5))])
def test_a_server_whose_catalog_is_damaged_still_answers_and_the_loader_goes_on_at_once(images, running, store, text):
    port, records = running()
    (store / 'catalog.json').write_text(text)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.settimeout(HUNG_SECONDS)
        link.sendto(b'\0\1' + BOOT.encode() + b'\0octet\0', ('127.0.0.1', port))
        answer = link.recvfrom(1024)[0]
    assert answer[:4] == b'\0\5\0\2'                       # one of the codes the loader gives up on at once
    until(lambda: records)                                # written after the answer
    assert records[0]['error'].startswith('refused: ') and str(store) not in records[0]['error']


def test_a_catalog_that_cannot_be_opened_is_a_refusal_and_its_place_is_not_recorded(images, running, store):
    port, records = running()
    (store / 'catalog.json').chmod(0)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.settimeout(HUNG_SECONDS)
        link.sendto(b'\0\1' + BOOT.encode() + b'\0octet\0', ('127.0.0.1', port))
        assert link.recvfrom(1024)[0][:4] == b'\0\5\0\2'
    until(lambda: records)
    assert records[0]['error'] == 'refused: PermissionError: Permission denied'


def test_a_question_that_cannot_be_sent_says_why(images, capsys):
    assert cli.main(['serve', '--check', '--port', '70000']) == 1
    assert capsys.readouterr().out.startswith('FAULT: this cannot be looked at: ')


@pytest.mark.parametrize('command', [['select', 'b'], ['select', '--clear'], ['serve', '--check']])
def test_a_question_the_system_refuses_to_send_is_not_taken_for_silence(images, capsys, monkeypatch, command):
    """As a sandbox does. A selection is made all the same."""
    class Refusing(socket.socket):
        def sendto(self, *_):
            raise PermissionError(1, 'Operation not permitted')
    monkeypatch.setattr(ask.socket, 'socket', Refusing)
    assert cli.main(command) == (1 if command[0] == 'serve' else 0)
    said = capsys.readouterr().out
    assert 'FAULT: this cannot be looked at: PermissionError' in said and 'nothing answers' not in said
    assert catalog.read()['selected'].get(BOOT) == {'b': 'b', '--clear': None, '--check': 'a'}[command[1]]


def test_a_journal_that_cannot_be_read_is_a_fault_though_the_server_is_up(images, running, capsys):
    running()
    fetched(sha256=7)
    assert cli.main(['serve', '--check']) == 1
    said = capsys.readouterr().out.splitlines()
    assert said[0].startswith('up: ') and said[1].startswith('FAULT: this cannot be looked at: TypeError')


def test_check_and_watch_are_one_or_the_other(capsys, monkeypatch):
    monkeypatch.setattr(ask, 'watch', lambda *to: None)
    with pytest.raises(SystemExit):
        cli.main(['serve', '--check', '--watch'])
