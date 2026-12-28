# SPDX-License-Identifier: MIT
"""The boot server's answer: a loader of ours is told where this host is, and nobody else is told anything."""
import struct

from conftest import HUNG_SECONDS, until

from zlktr_services.delivery.bootserver import answer as boot

CHADDR = bytes((2, 0, 0, 0, 0, 1)) + bytes(10)


def asking(kind=boot.DISCOVER, vendor=boot.LOADER_CLASS, op=boot.REQUEST, xid=0x1234abcd, extra=b''):
    """A loader's broadcast as U-Boot sends it: no address anywhere, its hardware address, its options."""
    fixed = boot.FIXED.pack(op, 1, 6, 0, xid, 0, 0, bytes(4), bytes(4), bytes(4), bytes(4), CHADDR, b'', b'')
    tail = bytes((boot.MESSAGE_TYPE, 1, kind))
    if vendor is not None:
        tail += bytes((boot.VENDOR_CLASS, len(vendor))) + vendor
    return fixed + boot.COOKIE + tail + extra + bytes((boot.END,))


def test_a_loader_of_ours_is_given_the_boot_server_and_no_address():
    asked = boot.question(asking())
    reply = boot.answer(asked, '192.0.2.9')
    op, htype, hlen, _, xid, _, flags, ciaddr, yiaddr, siaddr, giaddr, chaddr, _, _ = boot.FIXED.unpack_from(reply)
    # what the loader checks before it takes the server: a reply, its transaction, its hardware address
    assert (op, htype, hlen, xid, chaddr) == (boot.REPLY, 1, 6, 0x1234abcd, CHADDR)
    # no address given is what marks the answer as a boot server's and not a lease
    assert yiaddr == bytes(4) and ciaddr == bytes(4) and giaddr == bytes(4)
    assert siaddr == bytes((192, 0, 2, 9))
    assert reply[boot.FIXED.size:boot.FIXED.size + 4] == boot.COOKIE
    told = boot.options(reply[boot.FIXED.size + 4:])
    assert told[boot.MESSAGE_TYPE] == bytes((boot.OFFER,)) and told[boot.SERVER_ID] == bytes((192, 0, 2, 9))
    assert len(reply) >= boot.SHORTEST


def test_a_request_is_acknowledged_as_a_discovery_is_offered():
    reply = boot.answer(boot.question(asking(kind=boot.DHCP_REQUEST)), '192.0.2.9')
    assert boot.options(reply[boot.FIXED.size + 4:])[boot.MESSAGE_TYPE] == bytes((boot.DHCP_ACK,))


def test_nobody_else_is_answered():
    # another U-Boot, a computer, a client with no class: the network's own server is theirs
    assert boot.question(asking(vendor=b'U-Boot.armv7')) is None
    assert boot.question(asking(vendor=b'PXEClient')) is None
    assert boot.question(asking(vendor=None)) is None
    # a server's reply, even one carrying our class; a release; a message cut short or with no cookie
    assert boot.question(asking(op=boot.REPLY)) is None
    assert boot.question(asking(kind=7)) is None
    assert boot.question(asking()[:100]) is None
    assert boot.question(asking()[:boot.FIXED.size] + b'\0\0\0\0' + asking()[boot.FIXED.size + 4:]) is None
    # an option that runs past the end
    assert boot.question(asking()[:-1][:boot.FIXED.size + 4 + 3] + bytes((boot.VENDOR_CLASS, 200)) + b'zl') is None


def test_options_before_the_class_and_padding_are_read():
    packet = asking(extra=bytes((boot.PAD, boot.PAD, 57, 2, 2, 64)))
    assert boot.question(packet)['kind'] == boot.DISCOVER
    assert struct.unpack_from('!I', packet, 4)[0] == 0x1234abcd


def test_a_question_on_an_interface_is_answered_with_the_address_the_host_has_there():
    """On the loopback, which `interfaces()` leaves out and a test may give: a loader's question in, the
    answer out naming that interface's address, one record; another client's question, nothing."""
    import socket
    import threading

    from zlktr_services.delivery.bootserver import listen

    name = next(n for _, n in socket.if_nameindex() if n.startswith('lo'))
    index = socket.if_nametoindex(name)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
        free.bind(('127.0.0.1', 0))
        port = free.getsockname()[1]
    client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    client.bind(('127.0.0.1', 0))
    client.settimeout(HUNG_SECONDS)
    records, said, stop = [], [], threading.Event()
    worker = threading.Thread(target=listen.serve, args=(records.append, stop), daemon=True,
                              kwargs={'port': port, 'to': client.getsockname(), 'found': lambda: {name: (index, '127.0.0.1')}, 'say': lambda text, **_: said.append(text)})
    worker.start()
    try:
        until(lambda: said)
        assert said == [f'boot server: answering a loader on {name} as 127.0.0.1']
        client.sendto(asking(vendor=b'PXEClient'), ('127.0.0.1', port))
        client.sendto(asking(kind=boot.DHCP_REQUEST), ('127.0.0.1', port))
        reply, _ = client.recvfrom(2048)
        assert boot.FIXED.unpack_from(reply)[9] == bytes((127, 0, 0, 1))
        until(lambda: records)                     # written just after the answer is sent
    finally:
        stop.set()
        worker.join(HUNG_SECONDS)
        client.close()
    # all it will ever write: the other client's question, a discovery, came first and has none
    assert records == [{'interface': name, 'server': '127.0.0.1', 'to': 'a request', 'passed': True}]


def test_a_record_that_fails_is_said_and_the_next_question_is_still_answered(monkeypatch):
    """The journal refuses one answer's record: the failure is said and recorded, and the answer goes on."""
    import socket
    import threading

    from zlktr_services.delivery.bootserver import listen

    monkeypatch.setattr(listen, 'FAILED_WAIT', 0.01)
    name = next(n for _, n in socket.if_nameindex() if n.startswith('lo'))
    index = socket.if_nametoindex(name)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
        free.bind(('127.0.0.1', 0))
        port = free.getsockname()[1]
    client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    client.bind(('127.0.0.1', 0))
    client.settimeout(HUNG_SECONDS)
    records, said, stop = [], [], threading.Event()

    def record(entry):
        records.append(entry)
        if len(records) == 1:
            raise OSError('the journal is full')

    def found():
        if len(records) == 2 and not any('interfaces' in text for text in said):
            said.append('interfaces failed once')
            raise RuntimeError('the interfaces could not be read')
        return {name: (index, '127.0.0.1')}

    worker = threading.Thread(target=listen.serve, args=(record, stop), daemon=True,
                              kwargs={'port': port, 'to': client.getsockname(), 'found': found, 'say': lambda text, **_: said.append(text)})
    worker.start()
    try:
        # a question sent before it listens is lost
        until(lambda: said)
        assert said == [f'boot server: answering a loader on {name} as 127.0.0.1']
        for _ in range(2):
            client.sendto(asking(), ('127.0.0.1', port))
            assert boot.FIXED.unpack_from(client.recvfrom(2048)[0])[9] == bytes((127, 0, 0, 1))
        answered = {'interface': name, 'server': '127.0.0.1', 'to': 'a discovery', 'passed': True}
        # the first answer's record failed and is recorded as a failure; reading the interfaces then
        # failed once, also recorded; the second question was answered and recorded all the same
        until(lambda: answered in records[2:])
        assert records[0] == answered and records[1] == {'passed': False, 'error': 'OSError: the journal is full'}
        assert 'boot server: a turn failed, still answering: OSError: the journal is full' in said
        assert worker.is_alive()
    finally:
        stop.set()
        worker.join(HUNG_SECONDS)
        client.close()
    assert not worker.is_alive()


def test_the_hosts_interfaces_are_read_and_the_loopback_left_out():
    from zlktr_services.delivery.bootserver import listen
    found = listen.interfaces()
    assert all(not address.startswith('127.') and index > 0 for index, address in found.values())
