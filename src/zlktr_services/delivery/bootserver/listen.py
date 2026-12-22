# SPDX-License-Identifier: MIT
"""The boot server's answer on the network: one socket an interface, each answering a loader of ours
with the address this host has on that interface.

A question is a broadcast from a machine with no address yet, so the only thing that says which of the
host's addresses it can reach is the interface it arrived on. Each socket is therefore bound to one
interface, receives only what arrives there, and broadcasts its answer out of it. The host's interfaces
are read again every `PERIOD` seconds: a cable moved to another port, a new lease, Wi-Fi joined or left
are followed with no restart, and nothing anywhere holds an address of this host.

Every answer is recorded; the asking machine's address never is.
"""
import fcntl
import select
import socket
import struct
import sys

from zlktr_services.delivery.bootserver import answer

# how often the host's interfaces are read again, and the longest a stop waits
PERIOD = 2.0
# after a turn that failed, before the next: a failure that persists is said this often, not in a spin
FAILED_WAIT = 1.0
BROADCAST = '255.255.255.255'
# the request for an interface's IPv4 address, and binding a socket to one interface, by system
ADDRESS_OF = 0xc0206921 if sys.platform == 'darwin' else 0x8915
IP_BOUND_IF = 25            # macOS, IPPROTO_IP: an interface's index
SO_BINDTODEVICE = 25        # Linux, SOL_SOCKET: an interface's name


def interfaces():
    """{name: (index, IPv4 address)} of the host's interfaces that have one, the loopback left out."""
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        for index, name in socket.if_nameindex():
            try:
                reply = fcntl.ioctl(probe, ADDRESS_OF, struct.pack('16s16x', name.encode()[:15]))
            except OSError:
                continue            # no IPv4 address on it
            address = socket.inet_ntoa(reply[20:24])
            if not address.startswith('127.'):
                found[name] = (index, address)
    return found


def bound(name, index, port):
    """A socket that hears what arrives on one interface at `port` and broadcasts out of it."""
    link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for option in (socket.SO_REUSEADDR, socket.SO_REUSEPORT, socket.SO_BROADCAST):
            link.setsockopt(socket.SOL_SOCKET, option, 1)
        if sys.platform == 'darwin':
            link.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, index)
        else:
            link.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, name.encode() + b'\0')
        link.bind(('', port))
    except OSError:
        link.close()
        raise
    return link


def serve(record, stop, port=answer.SERVER_PORT, to=(BROADCAST, answer.CLIENT_PORT), found=interfaces, say=print):
    """Answer loaders of ours until `stop` is set, and only then return. `record(entry)` is given each
    answer and each failed turn; `found()` the host's interfaces (a test gives its own); `to` where an
    answer is sent."""
    links = {}                      # (name, index, address): its socket

    def follow():
        now = {(name, index, address) for name, (index, address) in found().items()}
        for gone in set(links) - now:
            links.pop(gone).close()
            say(f'boot server: no longer answering on {gone[0]} as {gone[2]}', flush=True)
        for new in now - set(links):
            try:
                links[new] = bound(new[0], new[1], port)
            except OSError as failure:
                say(f'boot server: cannot answer on {new[0]} as {new[2]}: {failure}', flush=True)
                continue
            say(f'boot server: answering a loader on {new[0]} as {new[2]}', flush=True)

    def turn():
        follow()
        ready, _, _ = select.select(list(links.values()), [], [], PERIOD) if links else ([], [], stop.wait(PERIOD))
        for key, link in list(links.items()):
            if link not in ready:
                continue
            try:
                packet, _ = link.recvfrom(2048)
            except OSError:
                continue
            asked = answer.question(packet)
            if asked is None:
                continue
            entry = {'interface': key[0], 'server': key[2], 'to': 'a discovery' if asked['kind'] == answer.DISCOVER else 'a request', 'passed': True}
            try:
                link.sendto(answer.answer(asked, key[2]), to)
            except OSError as failure:
                entry |= {'passed': False, 'error': str(failure)}
            record(entry)

    try:
        while not stop.is_set():
            # Whatever fails in a turn (the record's journal, reading the interfaces) is said and
            # recorded, and the next question is still answered: the answer never stops in silence.
            try:
                turn()
            except Exception as failure:  # noqa: BLE001: any failure is said, none ends the answer
                text = f'{type(failure).__name__}: {failure}'
                say(f'boot server: a turn failed, still answering: {text}', flush=True)
                try:
                    record({'passed': False, 'error': text})
                except Exception as again:  # noqa: BLE001
                    say(f'boot server: that failure could not be recorded: {type(again).__name__}: {again}', flush=True)
                stop.wait(FAILED_WAIT)
    finally:
        for link in links.values():
            link.close()
