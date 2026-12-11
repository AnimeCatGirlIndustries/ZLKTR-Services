# SPDX-License-Identifier: MIT
"""The TFTP server against a client on localhost, serving the catalog's selection."""
import socket
import struct
import threading

import pytest

from xzii_services import catalog
from xzii_services.delivery.tftp import server as serve


def fetch(port, name, options=b'', block=512, drop_first_ack_of=None):
    """A minimal TFTP client: the file's bytes, or the server's error text raised."""
    link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    link.settimeout(5)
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
        if number == (len(data) // block + 1) & 0xffff:
            data += packet[4:]
        link.sendto(struct.pack('>HH', 4, number), sender)
        if len(packet) - 4 < block:
            return data


def recorded(records, name, seconds=3):
    """The record of a transfer of name: the server writes it just after the client has its last block."""
    import time
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = [r for r in records if r['name'] == name]
        if found:
            return found[-1]
        time.sleep(0.02)
    raise AssertionError(f'no record of {name}')


BOOT = 'xdj/boot.itb'
FIT = b'\xd0\x0d\xfe\xed'
EVEN = FIT + b'x' * 1020


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, 'RETRY_SECONDS', 0.2)
    payload = FIT + bytes(range(256)) * 300            # 76,804 bytes: 151 blocks of 512
    (tmp_path / 'first.img').write_bytes(payload)
    (tmp_path / 'even.img').write_bytes(EVEN)             # a whole number of blocks: ends with an empty one
    (tmp_path / 'trial.itb').write_bytes(FIT + b'a fit')
    for name in ('first', 'even', 'trial'):
        catalog.add(name, next(tmp_path.glob(name + '.*')), checks=['a test'])
    catalog.select('first')
    records, stop = [], threading.Event()
    port = serve.serve(serve.selection(), '127.0.0.1', 0, records.append, stop)
    yield port, payload, records
    stop.set()


def test_a_file_is_served_whole_and_recorded(server):
    port, payload, records = server
    assert fetch(port, BOOT) == payload
    with pytest.raises(RuntimeError, match='File not found'):
        fetch(port, 'images/even')                  # only the boot name is served
    done = recorded(records, BOOT)
    assert done['passed'] and done['bytes'] == len(payload) and done['blocks'] == 151


def test_a_lost_acknowledgement_is_answered_by_the_block_again(server):
    port, payload, records = server
    assert fetch(port, BOOT, drop_first_ack_of=7) == payload
    assert recorded(records, BOOT)['resent'] >= 1


def test_the_block_size_a_client_asks_for_is_used(server):
    port, payload, records = server
    assert fetch(port, BOOT, options=b'blksize\0' + b'1400\0', block=1400) == payload
    assert recorded(records, BOOT)['block_size'] == 1400


def test_a_selection_takes_effect_at_the_next_request(server):
    port, payload, _ = server
    assert fetch(port, BOOT) == payload
    catalog.select('even')
    assert fetch(port, BOOT) == EVEN
    # a leading slash is the same name
    assert fetch(port, '/' + BOOT) == EVEN



def test_only_the_boot_names_and_named_images_are_served(server, store):
    port, _, records = server
    (store / 'secret.txt').write_text('not served')
    for name in ('catalog.json', 'secret.txt', '../secret.txt', 'images/first/boot.img', 'images/../secret.txt',
                 'images/none', 'images/', '/etc/passwd', 'xdj'):
        with pytest.raises(RuntimeError, match='File not found'):
            fetch(port, name)
    recorded(records, 'xdj')
    assert not any(r['passed'] for r in records)


def test_nothing_selected_serves_nothing(tmp_path):
    stop = threading.Event()
    port = serve.serve(serve.selection(), '127.0.0.1', 0, lambda entry: None, stop)
    try:
        with pytest.raises(RuntimeError, match='File not found'):
            fetch(port, BOOT)
    finally:
        stop.set()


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
    assert done.wait(5) and calls == [0, 0]


def windowed(port, name, block, window, tsize=False, drop_block=None):
    """An RFC 7440 client: asks for a block size and a window (and the transfer size), acknowledges the last block of
    each window, or the last in order after a gap; `drop_block` is lost once on the way. Returns (bytes, OACK options)."""
    link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    link.settimeout(5)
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


def test_a_window_of_large_blocks_is_served_whole_with_its_options_answered(server):
    port, payload, records = server
    data, answered = windowed(port, BOOT, 1468, 8, tsize=True)
    assert data == payload and answered == {'blksize': 1468, 'windowsize': 8, 'tsize': len(payload)}
    done = recorded(records, BOOT)
    assert done['passed'] and done['block_size'] == 1468 and done['window'] == 8 and done['blocks'] == len(payload) // 1468 + 1


def test_a_block_lost_in_a_window_is_sent_again_from_the_gap(server):
    port, payload, records = server
    data, _ = windowed(port, BOOT, 1468, 8, drop_block=11)
    assert data == payload and recorded(records, BOOT)['resent'] >= 1


def test_options_out_of_range_are_left_out_of_the_answer():
    assert serve.negotiate({'blksize': '4', 'windowsize': '0', 'tsize': '5'}, 100) == {}
    assert serve.negotiate({'blksize': '1468', 'windowsize': '16', 'tsize': '0'}, 100) == {'blksize': 1468, 'windowsize': 16, 'tsize': 100}
