# SPDX-License-Identifier: MIT
"""A read-only TFTP server: what the controller's boot loader fetches its image from.

It serves what a function from a requested name to bytes gives it, and nothing else: `selection`
below gives the boot name (catalog.BOOT) the bytes of the image selected for it, asked again at every
request, so a selection takes effect with no restart. Those bytes are the ones the catalog checked against
its entry, held for the whole transfer: nothing done to the store while a transfer runs changes what it sends.
An image the catalog refuses (its file is not the one that was added) is answered with an access violation,
which the boot loader does not retry: it goes on to its NAND slots.
Protocol: RFC 1350 read requests in octet mode. The options a client asks for are answered with an OACK (RFC 2347):
the block size (RFC 2348), the window size (RFC 7440: several blocks sent before an acknowledgement, the last one
acknowledged, a gap answered by sending again from the block after the last one acknowledged) and the transfer size
(RFC 2349). A client that asks for none gets 512-byte blocks, one at a time. One transfer a thread, each on its own
port.
Every transfer is recorded; the client's address never is. A check (ask.py) is no transfer.
"""
from pathlib import Path
import socket
import struct
import threading
import time

from zlktr_services import catalog
from zlktr_services.util.errors import Refused
from zlktr_services.util.hashing import sha256

RRQ, DATA, ACK, ERROR, OACK = 1, 3, 4, 5, 6
# the option of a request that is a check (ask.py): answered with the SHA-256 of what would be sent, and not recorded
CHECK = 'zlktr.check'
BLOCK = 512
BLOCK_RANGE, WINDOW_RANGE = (8, 65464), (1, 65535)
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


def negotiate(options, size):
    """{option: value} the server answers a request's options with, for a file of `size` bytes: those it takes, each
    within its RFC's range; the others are left out, as RFC 2347 lets a server do."""
    answer = {}
    for name, (low, high) in (('blksize', BLOCK_RANGE), ('windowsize', WINDOW_RANGE)):
        if options.get(name, '').isdecimal() and low <= int(options[name]) <= high:
            answer[name] = int(options[name])
    if options.get('tsize') == '0':
        answer['tsize'] = size
    return answer


def error(code, text):
    return struct.pack('>HH', ERROR, code) + text.encode() + b'\0'


def transfer(find, request, client, address, record, retry=None):
    """Serve one read request from a new port; record how it went. `find(name)` gives the bytes a name means, or
    None; its refusal, or any failure of it, is a refusal of the client."""
    retry = RETRY_SECONDS if retry is None else retry
    started, options = time.monotonic(), {}
    entry = {'client': client[0], 'name': None, 'bytes': 0, 'blocks': 0, 'resent': 0, 'passed': False}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.bind((address, 0))
        link.settimeout(retry)
        try:
            name, options = parse_request(request)
            entry['name'] = name
            try:
                data = find(name)
            except Exception as failure:  # a damaged store fails in more ways than it refuses, and the loader waits on silence
                # codes 1 and 2 are the ones the boot loader gives up on at once; any other it asks again
                link.sendto(error(2, 'Access violation'), client)
                # an OSError's own text has the file's whole path, which a record never has
                why = failure.strerror if isinstance(failure, OSError) else failure
                entry['error'] = f'refused: {why}' if isinstance(failure, Refused) else f'refused: {type(failure).__name__}: {why}'
                return
            if data is None:
                link.sendto(error(1, 'File not found'), client)
                entry['error'] = 'not found'
                return
            entry['sha256'] = sha256(data)
            if CHECK in options:
                link.sendto(struct.pack('>H', OACK) + f'{CHECK}\0{entry["sha256"]}\0'.encode(), client)
                return
            answer = negotiate(options, len(data))
            size, window = answer.get('blksize', BLOCK), answer.get('windowsize', 1)
            entry |= {'block_size': size, 'window': window}

            def acknowledged(low, high):
                """The block the client acknowledges, between `low` and `high` (numbered from 1, its 16 bits matched),
                or None after `retry` seconds; RuntimeError when the client says stop."""
                deadline = time.monotonic() + retry
                while time.monotonic() < deadline:
                    try:
                        packet, sender = link.recvfrom(64)
                    except OSError:
                        return None
                    if sender != client or len(packet) < 4:
                        continue
                    code, block = struct.unpack('>HH', packet[:4])
                    if code == ERROR:
                        raise RuntimeError('refused by the client: ' + packet[4:].rstrip(b'\0').decode(errors='replace'))
                    found = [n for n in range(low, high + 1) if n & 0xffff == block] if code == ACK else []
                    if found:
                        return found[-1]
                return None

            if answer:
                oack = struct.pack('>H', OACK) + b''.join(f'{k}\0{v}\0'.encode() for k, v in answer.items())
                for attempt in range(RETRIES):
                    link.sendto(oack, client)
                    entry['resent'] += attempt > 0
                    if acknowledged(0, 0) == 0:
                        break
                else:
                    entry['error'] = 'no acknowledgement of the options'
                    return
            total = len(data) // size + 1          # the last block is short, empty when the file fills its blocks
            done, silent = 0, 0
            while done < total:
                last = min(done + window, total)
                for number in range(done + 1, last + 1):
                    link.sendto(struct.pack('>HH', DATA, number & 0xffff) + data[(number - 1) * size:number * size], client)
                # only progress counts: a repeated acknowledgement of a block already acknowledged is stale (each
                # block of a resent window can bring one), and answering each would send the window again and again
                got = acknowledged(done + 1, last)
                if got is None:
                    silent += 1
                    if silent >= RETRIES:
                        entry['error'] = f'no acknowledgement of block {done + 1}'
                        return
                else:
                    silent, done = 0, got
                if got != last:
                    entry['resent'] += 1      # silence, or a gap: the window again from the block after the last acknowledged
            entry |= {'bytes': len(data), 'blocks': total}
            entry['passed'] = True
        except RuntimeError as failure:
            entry['error'] = str(failure)
        except (ValueError, OSError) as failure:
            entry['error'] = str(failure)
            try:
                link.sendto(error(4, 'Illegal TFTP operation'), client)
            except OSError:
                pass
        finally:
            entry['seconds'] = round(time.monotonic() - started, 2)
            entry['at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
            if CHECK not in options:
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
    """The function `serve` asks: the boot name is the bytes of the image selected for it, as the catalog
    checked them; nothing else is served."""
    def find(name):
        if name.lstrip('/') != catalog.BOOT:
            return None
        chosen = catalog.selected()
        return chosen[1] if chosen else None
    return find


def changes(source, also=(), settle=5.0, clock=time.monotonic):
    """A function for `serve`'s idle: True once the server's own code has changed, stayed the same for `settle`
    seconds, and no transfer is running. So a server started once picks up every change to it. `also`: the files
    beside the code that it starts again with. A name with no file is noted as that: git and uv take a file away before
    they put the new one there, and an editor's lock is a link to nothing."""
    def state(path):
        try:
            found = path.stat()
        except OSError:
            return str(path), 0, 0
        return str(path), found.st_mtime_ns, found.st_size

    def fingerprint():
        return sorted(state(path) for path in (*Path(source).rglob('*.py'), *also))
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
