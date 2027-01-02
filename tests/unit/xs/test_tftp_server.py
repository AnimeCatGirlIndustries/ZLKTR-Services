# SPDX-License-Identifier: MIT
"""The TFTP server against a client on localhost: the protocol over bytes a test gives it, then the catalog's
selection as `xs serve` serves it."""
import json
from pathlib import Path
import socket
import struct
import subprocess
import threading

from conftest import HUNG_SECONDS, until
import pytest

from zlktr_services import catalog, cli
from zlktr_services.delivery.tftp import server as serve
from zlktr_services.util.hashing import sha256


def fetch(port, name, options=b'', block=512, drop_first_ack_of=None, before_ack_of=None):
    """A minimal TFTP client: the file's bytes, or the server's error text raised. `before_ack_of`: (block number,
    function): what to do once, with the transfer under way, before that block is acknowledged."""
    link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    link.settimeout(HUNG_SECONDS)
    link.sendto(b'\0\1' + name.encode() + b'\0octet\0' + options, ('127.0.0.1', port))
    data, dropped = b'', False
    while True:
        packet, sender = link.recvfrom(4 + 65464)
        code, number = struct.unpack('>HH', packet[:4])
        if code == 5:
            raise RuntimeError(packet[4:].rstrip(b'\0').decode())
        if code == 6:
            link.sendto(struct.pack('>HH', 4, 0), sender)
            continue
        if number == drop_first_ack_of and not dropped:
            dropped = True          # say nothing: the server must send the block again
            continue
        if before_ack_of and number == before_ack_of[0]:
            before_ack_of[1]()
            before_ack_of = None
        if number == (len(data) // block + 1) & 0xffff:
            data += packet[4:]
        link.sendto(struct.pack('>HH', 4, number), sender)
        if len(packet) - 4 < block:
            return data


def recorded(records, name):
    """The record of a transfer of name: the server writes it just after the client has its last block."""
    until(lambda: any(r['name'] == name for r in records))
    return [r for r in records if r['name'] == name][-1]


BOOT = 'xdj/boot.itb'
PAYLOAD = bytes(range(256)) * 300            # 76,800 bytes: 150 blocks of 512, then an empty one
ODD = PAYLOAD + b'the end'


@pytest.fixture
def serving(monkeypatch):
    """`serving(find)`: (port, records) of a server answering from `find`, stopped when the test ends."""
    monkeypatch.setattr(serve, 'RETRY_SECONDS', 0.2)
    monkeypatch.setattr(serve, 'RETRIES', round(HUNG_SECONDS / 0.2))         # it gives up no sooner than the client
    stops = []

    def start(find):
        records, stop = [], threading.Event()
        stops.append(stop)
        return serve.serve(find, '127.0.0.1', 0, records.append, stop), records
    yield start
    for stop in stops:
        stop.set()


@pytest.fixture
def named(serving):
    """A server of two names: `odd`, and `whole`, a whole number of blocks."""
    return serving({'odd': ODD, 'whole': PAYLOAD}.get)


@pytest.fixture
def selecting(serving, fits):
    """The server `xs serve` runs, with images a and b in the catalog and a selected: (port, records, {name: bytes})."""
    images = {name: (fits(name) / 'boot.itb').read_bytes() for name in ('a', 'b')}
    for name in images:
        catalog.add(name, fits(name), checks=['a test'])
    catalog.select('a')
    return *serving(serve.selection()), images


def replace(path, data):
    """Another file where an image's was: the store's files are read-only, so it is replaced, not written."""
    path.unlink()
    path.write_bytes(data)


def test_bytes_are_served_whole_and_recorded(named):
    port, records = named
    assert fetch(port, 'odd') == ODD
    done = recorded(records, 'odd')
    assert done['passed'] and done['bytes'] == len(ODD) and done['blocks'] == 151 and done['sha256'] == sha256(ODD)
    with pytest.raises(RuntimeError, match='File not found'):
        fetch(port, 'other')
    assert recorded(records, 'other') == recorded(records, 'other') | {'passed': False, 'bytes': 0, 'error': 'not found'}


def test_a_whole_number_of_blocks_ends_with_an_empty_one(named):
    port, records = named
    assert fetch(port, 'whole') == PAYLOAD
    assert recorded(records, 'whole')['blocks'] == 151


def test_a_lost_acknowledgement_is_answered_by_the_block_again(named):
    port, records = named
    assert fetch(port, 'odd', drop_first_ack_of=7) == ODD
    assert recorded(records, 'odd')['resent'] >= 1


def test_the_block_size_a_client_asks_for_is_used(named):
    port, records = named
    assert fetch(port, 'odd', options=b'blksize\0' + b'1400\0', block=1400) == ODD
    assert recorded(records, 'odd')['block_size'] == 1400


def test_a_selection_takes_effect_at_the_next_request(selecting):
    port, records, images = selecting
    assert fetch(port, BOOT) == images['a']
    assert recorded(records, BOOT)['sha256'] == catalog.read()['images']['a']['sha256']
    catalog.select('b')
    assert fetch(port, BOOT) == images['b']
    # a leading slash is the same name
    assert fetch(port, '/' + BOOT) == images['b']


def test_only_the_boot_name_is_served(selecting, store):
    port, records, _ = selecting
    (store / 'secret.txt').write_text('not served')
    for name in ('catalog.json', 'secret.txt', '../secret.txt', 'images/a/boot.img', 'images/a/manifest.json', 'images/../secret.txt',
                 'images/none', 'images/', '/etc/passwd', 'xdj'):
        with pytest.raises(RuntimeError, match='File not found'):
            fetch(port, name)
    recorded(records, 'xdj')
    assert not any(r['passed'] for r in records)


def test_nothing_selected_serves_nothing(serving):
    port, _ = serving(serve.selection())
    with pytest.raises(RuntimeError, match='File not found'):
        fetch(port, BOOT)


def test_a_file_changed_after_it_was_selected_is_not_served(selecting, store):
    """The request, not only the selection: what the catalog did not record is refused with the code the boot
    loader gives up on at once, and the record says why."""
    port, records, images = selecting
    stored = store / 'images' / 'a' / 'boot.img'
    for data, why in ((b'changed after selection', 'not the file that was added'),
                      (images['b'], 'not the file that was added'),          # a good image, but not the one added as a
                      (None, 'no file in the store')):
        if data is None:
            stored.unlink()
        else:
            replace(stored, data)
        records.clear()
        with pytest.raises(RuntimeError, match='Access violation'):
            fetch(port, BOOT)
        refused = recorded(records, BOOT)
        assert not refused['passed'] and refused['bytes'] == 0 and 'sha256' not in refused
        assert refused['error'].startswith('refused: a ') and why in refused['error']
    replace(stored, images['a']) if stored.exists() else stored.write_bytes(images['a'])
    assert fetch(port, BOOT) == images['a']


def test_a_selected_image_that_does_not_pass_inspection_is_not_served(selecting, store):
    """Its record matches its file, but the file is no image inspection admits: refused at the request."""
    port, records, _ = selecting
    junk = b'\xd0\x0d\xfe\xedjust text, no tree'
    replace(store / 'images' / 'a' / 'boot.img', junk)
    held = catalog.read()
    held['images']['a'] |= {'bytes': len(junk), 'sha256': sha256(junk)}
    (store / 'catalog.json').write_text(json.dumps(held))
    with pytest.raises(RuntimeError, match='Access violation'):
        fetch(port, BOOT)
    assert 'a does not pass inspection' in recorded(records, BOOT)['error']


def test_a_transfer_under_way_sends_what_it_started_with(selecting, store):
    """Whatever is done to the store meanwhile: the file replaced, another image selected, this one renamed and removed."""
    port, records, images = selecting

    def meanwhile():
        replace(store / 'images' / 'a' / 'boot.img', b'changed under the transfer')
        catalog.select('b')
        catalog.rename('a', 'gone')
        catalog.remove('gone')

    assert fetch(port, BOOT, before_ack_of=(3, meanwhile)) == images['a']
    done = recorded(records, BOOT)
    assert done['passed'] and done['sha256'] == sha256(images['a'])
    assert fetch(port, BOOT) == images['b']


def test_only_read_requests_in_octet_mode():
    assert serve.parse_request(b'\0\1xdj/boot.itb\0octet\0') == ('xdj/boot.itb', {})
    assert serve.parse_request(b'\0\1a\0OCTET\0blksize\0' + b'1024\0')[1] == {'blksize': '1024'}
    for packet in (b'\0\2a\0octet\0', b'\0\1a\0netascii\0', b'\0\1'):
        with pytest.raises(ValueError):
            serve.parse_request(packet)


def test_the_server_restarts_only_on_settled_code_and_when_idle(tmp_path):
    (tmp_path / 'a.py').write_text('one')
    now = [0.0]
    idle = serve.changes(tmp_path, settle=5, clock=lambda: now[0])
    assert not idle(0)
    (tmp_path / 'a.py').write_text('two, longer')
    assert not idle(0)                 # just changed: wait for it to settle
    now[0] = 6
    assert not idle(1)                 # settled, but a transfer is running
    assert idle(0)
    (tmp_path / 'b.py').write_text('three')
    assert not idle(0)                 # changed again: settle again
    now[0] = 12
    assert idle(0)


def test_the_loop_ends_when_idle_says_so(tmp_path):
    calls = []
    def idle(active):
        calls.append(active)
        return len(calls) >= 2
    done = threading.Event()
    def run():
        serve.serve(serve.selection(), '127.0.0.1', 0, lambda entry: None, idle=idle)
        done.set()
    threading.Thread(target=run, daemon=True).start()
    assert done.wait(HUNG_SECONDS) and calls == [0, 0]


def windowed(port, name, block, window, tsize=False, drop_block=None):
    """An RFC 7440 client: asks for a block size and a window (and the transfer size), acknowledges the last block of
    each window, or the last in order after a gap; `drop_block` is lost once on the way. Returns (bytes, OACK options)."""
    link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    link.settimeout(HUNG_SECONDS)
    asked = f'blksize\0{block}\0windowsize\0{window}\0'.encode() + (b'tsize\x000\0' if tsize else b'')
    link.sendto(b'\0\1' + name.encode() + b'\0octet\0' + asked, ('127.0.0.1', port))
    packet, sender = link.recvfrom(1024)
    assert struct.unpack('>H', packet[:2])[0] == 6, packet
    words = packet[2:].split(b'\0')
    answered = {words[i].decode(): int(words[i + 1]) for i in range(0, len(words) - 1, 2)}
    link.sendto(struct.pack('>HH', 4, 0), sender)
    data, have, dropped, since = b'', 0, False, 0
    while True:
        packet, sender = link.recvfrom(4 + block)
        number = struct.unpack('>H', packet[2:4])[0]
        if number == drop_block and not dropped:
            dropped = True
            continue
        if number == (have + 1) & 0xffff:
            have, since = have + 1, since + 1
            data += packet[4:]
            last = len(packet) - 4 < block
            if since == window or last:
                link.sendto(struct.pack('>HH', 4, have & 0xffff), sender)
                since = 0
            if last:
                return data, answered
        else:                                   # a gap: acknowledge the last block in order
            link.sendto(struct.pack('>HH', 4, have & 0xffff), sender)
            since = 0


def test_a_window_of_large_blocks_is_served_whole_with_its_options_answered(named):
    port, records = named
    data, answered = windowed(port, 'odd', 1468, 8, tsize=True)
    assert data == ODD and answered == {'blksize': 1468, 'windowsize': 8, 'tsize': len(ODD)}
    done = recorded(records, 'odd')
    assert done['passed'] and done['block_size'] == 1468 and done['window'] == 8 and done['blocks'] == len(ODD) // 1468 + 1


def test_the_selection_is_served_in_windows_as_the_loader_asks(selecting):
    """The loader asks for 1468-byte blocks in a window: the bytes are still the ones the catalog checked."""
    port, records, images = selecting
    data, answered = windowed(port, BOOT, 1468, 8, tsize=True)
    assert data == images['a'] and answered['tsize'] == len(images['a'])
    assert recorded(records, BOOT)['sha256'] == catalog.read()['images']['a']['sha256']


def test_a_block_lost_in_a_window_is_sent_again_from_the_gap(named):
    port, records = named
    data, _ = windowed(port, 'odd', 1468, 8, drop_block=11)
    assert data == ODD and recorded(records, 'odd')['resent'] >= 1


def test_options_out_of_range_are_left_out_of_the_answer():
    assert serve.negotiate({'blksize': '4', 'windowsize': '0', 'tsize': '5'}, 100) == {}
    assert serve.negotiate({'blksize': '1468', 'windowsize': '16', 'tsize': '0'}, 100) == {'blksize': 1468, 'windowsize': 16, 'tsize': 100}


def test_a_server_with_no_store_is_refused_at_its_start(monkeypatch):
    """With no store it could find no selection and journal no request: every boot would be refused in
    silence. So it does not start."""
    import argparse

    from zlktr_services import cli
    from zlktr_services.util.errors import Refused
    monkeypatch.delenv('XS_STORE', raising=False)
    with pytest.raises(Refused, match='XS_STORE is not set'):
        cli.serve(argparse.Namespace(address='127.0.0.1', port=0, check=False, watch=False))


def test_a_file_replaced_while_the_code_is_looked_at_is_a_change_not_the_servers_end(tmp_path, monkeypatch):
    """git takes a file away and puts the new one there: a look between the two finds a name with no file."""
    now, code = [0.0], tmp_path / 'code.py'
    code.write_text('one')
    idle = serve.changes(tmp_path, settle=5, clock=lambda: now[0])
    stat = Path.stat

    def gone(path, **options):
        if path == code:
            raise FileNotFoundError(2, 'No such file or directory', str(path))
        return stat(path, **options)
    code.write_text('the second')
    assert not idle(0)
    now[0] = 6.0
    with monkeypatch.context() as during:
        during.setattr(Path, 'stat', gone)
        assert not idle(0)                      # not settled, whatever was seen before it
    assert not idle(0)
    now[0] = 11.0
    assert idle(0)


@pytest.mark.parametrize('why', [FileNotFoundError(2, 'gone'), NotADirectoryError(20, 'a file where a directory was')])
def test_a_file_being_replaced_at_the_first_look_is_picked_up_after_it(tmp_path, monkeypatch, why):
    """A server that has just started again can meet the next pull."""
    now, stat = [0.0], Path.stat
    (tmp_path / 'code.py').write_text('one')

    def gone(path, **options):
        if path.name == 'code.py':
            raise why
        return stat(path, **options)
    with monkeypatch.context() as during:
        during.setattr(Path, 'stat', gone)
        idle = serve.changes(tmp_path, settle=5, clock=lambda: now[0])
    assert not idle(0)
    now[0] = 6.0
    assert idle(0)


def test_a_name_that_never_has_a_file_neither_holds_the_server_nor_hides_a_change(tmp_path):
    """An editor's lock (Emacs' .#code.py) is a link to nothing for as long as the file is being edited."""
    now = [0.0]
    (tmp_path / 'code.py').write_text('one')
    (tmp_path / '.#code.py').symlink_to('nobody@nowhere.1')
    idle = serve.changes(tmp_path, settle=5, clock=lambda: now[0])
    now[0] = 6.0
    assert not idle(0)
    (tmp_path / 'code.py').write_text('the second')
    assert not idle(0)
    now[0] = 12.0
    assert idle(0)


def test_what_the_server_starts_again_with_counts_as_its_code(tmp_path):
    (tmp_path / 'src').mkdir()
    script, now = tmp_path / 'xs', [0.0]
    script.write_text('the script')
    idle = serve.changes(tmp_path / 'src', (script,), settle=5, clock=lambda: now[0])
    script.write_text('the script, written again')
    assert not idle(0)
    now[0] = 6.0
    assert idle(0)


def hangs(command, **options):
    raise subprocess.TimeoutExpired(command, options['timeout'])


def test_the_server_starts_again_only_with_code_that_takes_its_arguments(monkeypatch, tmp_path):
    # its own limit is for a server that waits: here an interpreter slow to start is not the code's refusal
    run = cli.subprocess.run
    monkeypatch.setattr(cli.subprocess, 'run', lambda *args, timeout, **options: run(*args, timeout=HUNG_SECONDS, **options))
    monkeypatch.setattr(cli.sys, 'argv', [__file__])            # whatever runs the tests, a file that is there
    assert cli.starts(['serve', '--port', '16969'])
    assert not cli.starts(['serve', '--an-argument-no-longer-taken'])
    with monkeypatch.context() as during:       # the environment is being made again
        during.setattr(cli.sys, 'executable', str(tmp_path / 'python'))
        assert not cli.starts(['serve'])
    with monkeypatch.context() as during:
        during.setattr(cli.sys, 'argv', [str(tmp_path / 'xs')])
        assert not cli.starts(['serve'])
    monkeypatch.setattr(cli.subprocess, 'run', hangs)
    assert not cli.starts(['serve'])
