# SPDX-License-Identifier: GPL-3.0-only
"""A read-only TFTP server: what the controller's boot loader fetches its image from.

It serves what a function from a requested name to a file gives it, and nothing else: `selection`
below gives, for each name a boot loader asks for (catalog.LOADERS), the image selected for it, read
again at every request, so a selection takes effect with no restart.
Protocol: RFC 1350 read requests in octet mode, with the block size option of RFC 2348 when a client
asks (the controller's U-Boot does not: 512-byte blocks). One transfer a thread, each on its own port.
Every transfer is recorded; the client's address never is.
"""
from pathlib import Path
import socket
import struct
import threading
import time

from xzii_services import catalog
from xzii_services.util.errors import Refused

# A named image, for a check that fetches one that is not selected: images/NAME
PREFIX = 'images/'

RRQ, DATA, ACK, ERROR, OACK = 1, 3, 4, 5, 6
BLOCK = 512
# how long a block waits for its acknowledgement, and how often it is sent again before the transfer is given up
RETRY_SECONDS = 1.0
RETRIES = 8


def parse_request(packet):
    """(name, {option: value}) of a read request in octet mode; ValueError for anything else."""
    if len(packet) < 4 or struct.unpack('>H', packet[:2])[0] != RRQ:
        raise ValueError('only read requests are served')
    words = packet[2:].split(b'\0')
    if len(words) < 3 or words[1].lower() != b'octet':
        raise ValueError('only octet mode is served')
    options = {words[i].lower().decode(): words[i + 1].decode() for i in range(2, len(words) - 1, 2) if words[i]}
    return words[0].decode(), options


def error(code, text):
    return struct.pack('>HH', ERROR, code) + text.encode() + b'\0'


def transfer(find, request, client, address, record, retry=None):
    """Serve one read request from a new port; record how it went. `find(name)` gives the file a name means, or None."""
    retry = RETRY_SECONDS if retry is None else retry
    started = time.monotonic()
    entry = {'client': client[0], 'name': None, 'bytes': 0, 'blocks': 0, 'resent': 0, 'passed': False}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.bind((address, 0))
        link.settimeout(retry)
        try:
            name, options = parse_request(request)
            entry['name'] = name
            path = find(name)
            if path is None:
                link.sendto(error(1, 'File not found'), client)
                entry['error'] = 'not found'
                return
            size = BLOCK
            if 'blksize' in options and 8 <= int(options['blksize']) <= 65464:
                size = int(options['blksize'])

            def exchange(packet, expect):
                """Send until the block `expect` is acknowledged; False when the client says stop or goes silent."""
                for attempt in range(RETRIES):
                    link.sendto(packet, client)
                    entry['resent'] += attempt > 0
                    deadline = time.monotonic() + retry
                    while time.monotonic() < deadline:
                        try:
                            answer, sender = link.recvfrom(64)
                        except OSError:
                            break
                        if sender != client or len(answer) < 4:
                            continue
                        code, block = struct.unpack('>HH', answer[:4])
                        if code == ERROR:
                            entry['error'] = 'refused by the client: ' + answer[4:].rstrip(b'\0').decode(errors='replace')
                            return False
                        if code == ACK and block == expect & 0xffff:
                            return True
                entry['error'] = f'no acknowledgement of block {expect}'
                return False

            if size != BLOCK and not exchange(struct.pack('>H', OACK) + b'blksize\0' + str(size).encode() + b'\0', 0):
                return
            entry['block_size'] = size
            with path.open('rb') as source:
                number = 0
                while True:
                    data = source.read(size)
                    number += 1
                    if not exchange(struct.pack('>HH', DATA, number & 0xffff) + data, number):
                        return
                    entry['bytes'] += len(data)
                    entry['blocks'] = number
                    if len(data) < size:
                        break
            entry['passed'] = True
        except (ValueError, OSError) as failure:
            entry['error'] = str(failure)
            try:
                link.sendto(error(4, 'Illegal TFTP operation'), client)
            except OSError:
                pass
        finally:
            entry['seconds'] = round(time.monotonic() - started, 2)
            entry['at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
            record(entry)


def serve(find, address, port, record, stop=None, idle=None):
    """Answer read requests on (address, port); returns the bound port. With `stop`, in a thread until it is set; without, for good.
    `idle(active)` is called about twice a second with the number of transfers running; it returning True ends the loop."""
    link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    link.bind((address, port))
    link.settimeout(0.5)
    bound = link.getsockname()[1]
    running = []

    def counted(*args):
        running.append(1)
        try:
            transfer(*args)
        finally:
            running.pop()

    def loop():
        with link:
            while stop is None or not stop.is_set():
                try:
                    request, client = link.recvfrom(1024)
                except OSError:
                    if idle is not None and idle(len(running)):
                        return
                    continue
                threading.Thread(target=counted, args=(find, request, client, address, record), daemon=True).start()

    if stop is None:
        loop()
    else:
        threading.Thread(target=loop, daemon=True).start()
    return bound


def selection():
    """The function `serve` asks: each boot name is the image selected for it; images/NAME is that image;
    nothing else is served."""
    def find(name):
        name = name.lstrip('/')
        if name in catalog.LOADERS:
            chosen = catalog.selected(name)
            return chosen[1] if chosen else None
        if name.startswith(PREFIX):
            try:
                path = catalog.image_path(name[len(PREFIX):])
            except Refused:
                return None
            return path if path.is_file() else None
        return None
    return find


def changes(source, settle=5.0, clock=time.monotonic):
    """A function for `serve`'s idle: True once the server's own code has changed, stayed the same for `settle`
    seconds, and no transfer is running. So a server started once picks up every change to it."""
    def fingerprint():
        return sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in Path(source).rglob('*.py'))
    started, seen = fingerprint(), {'print': None, 'since': None}

    def idle(active):
        now = fingerprint()
        if now == started:
            seen['print'] = None
            return False
        if now != seen['print']:
            seen['print'], seen['since'] = now, clock()
            return False
        return not active and clock() - seen['since'] >= settle
    return idle
