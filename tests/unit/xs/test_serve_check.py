# SPDX-License-Identifier: MIT
"""`xs serve --check`, `--watch` and what `xs select` says of the server, against a real server on localhost."""
import json
import socket
import threading

from conftest import HUNG_SECONDS
import pytest

from zlktr_services import catalog, cli
from zlktr_services.delivery.tftp import ask, server
from zlktr_services.util import journal
from zlktr_services.util.store import store as where

BOOT = catalog.BOOT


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
    running({BOOT: other}.get)
    assert cli.main(['serve', '--check']) == 1
    assert capsys.readouterr().out.startswith(f'FAULT: the server gives {images["b"][:12]} and a ({images["a"][:12]}) is selected here')
    running({}.get)
    assert cli.main(['serve', '--check']) == 1
    assert capsys.readouterr().out.startswith(f'FAULT: the server gives nothing and a ({images["a"][:12]}) is selected here')


def test_an_image_the_server_refuses_is_a_fault(images, running, capsys):
    running()
    path = where() / 'images' / 'a' / 'boot.img'
    path.unlink()
    path.write_bytes(b'another')
    assert cli.main(['serve', '--check']) == 1
    assert capsys.readouterr().out.startswith('FAULT: the server refuses a (')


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
    assert 'is not this xs serve' in capsys.readouterr().out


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
    assert last().startswith('last fetched: a, NOT WHOLE (no acknowledgement of block 7), ')
    fetched(passed=False, error='not found')
    assert last().startswith('last fetched: no image, NOT WHOLE (not found), ')


def test_the_watch_says_what_changes_and_nothing_else(images, running, capsys, monkeypatch):
    """Three looks alike, a selection, and the server gone."""
    _, records = running()
    monkeypatch.setattr(ask, 'PERIOD', 0)
    looks = []

    class Enough(Exception):
        pass

    def slept(seconds):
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
