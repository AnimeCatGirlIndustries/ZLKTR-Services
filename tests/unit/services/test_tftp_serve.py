# SPDX-License-Identifier: GPL-3.0-only
"""services/tftp/serve.py against a client on localhost."""
import hashlib
import socket
import struct
import threading

import pytest

from services.tftp import serve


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


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, 'RETRY_SECONDS', 0.2)
    (tmp_path / 'xdj').mkdir()
    payload = bytes(range(256)) * 300 + b'tail'          # 76,804 bytes: 151 blocks of 512
    (tmp_path / 'xdj' / 'boot.img').write_bytes(payload)
    (tmp_path / 'even.img').write_bytes(b'x' * 1024)     # a whole number of blocks: ends with an empty one
    (tmp_path.parent / 'outside.txt').write_text('not served')
    records, stop = [], threading.Event()
    port = serve.serve(tmp_path, '127.0.0.1', 0, records.append, stop)
    yield port, payload, records
    stop.set()


def test_a_file_is_served_whole_and_recorded(server):
    port, payload, records = server
    assert hashlib.sha256(fetch(port, 'xdj/boot.img')).digest() == hashlib.sha256(payload).digest()
    assert fetch(port, 'even.img') == b'x' * 1024
    done = recorded(records, 'xdj/boot.img')
    assert done['passed'] and done['bytes'] == len(payload) and done['blocks'] == 151


def test_a_lost_acknowledgement_is_answered_by_the_block_again(server):
    port, payload, records = server
    assert fetch(port, 'xdj/boot.img', drop_first_ack_of=7) == payload
    assert recorded(records, 'xdj/boot.img')['resent'] >= 1


def test_the_block_size_a_client_asks_for_is_used(server):
    port, payload, records = server
    assert fetch(port, 'xdj/boot.img', options=b'blksize\0' + b'1400\0', block=1400) == payload
    assert recorded(records, 'xdj/boot.img')['block_size'] == 1400


def test_nothing_outside_the_root_and_no_missing_file(server):
    port, _, records = server
    for name in ('../outside.txt', '/etc/passwd', 'xdj/none.img', 'xdj'):
        with pytest.raises(RuntimeError, match='File not found'):
            fetch(port, name)
    recorded(records, 'xdj')
    assert not any(r['passed'] for r in records)


def test_only_read_requests_in_octet_mode():
    assert serve.parse_request(b'\0\1xdj/boot.img\0octet\0') == ('xdj/boot.img', {})
    assert serve.parse_request(b'\0\1a\0OCTET\0blksize\0' + b'1024\0')[1] == {'blksize': '1024'}
    for packet in (b'\0\2a\0octet\0', b'\0\1a\0netascii\0', b'\0\1'):
        with pytest.raises(ValueError):
            serve.parse_request(packet)
