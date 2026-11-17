#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""A read-only TFTP server for the bench: serves one directory, records every transfer.

    uv run services/tftp/serve.py --root DIR --address ADDRESS [--port 69] [--log FILE]

What it is for: the unit's boot loader fetches its image by TFTP from one fixed address. This serves that
from the bench computer, so no image is stored on, or published through, the relay. It never writes a file
it is asked for and refuses any name that leaves the root.
Protocol: RFC 1350 read requests in octet mode, with the block size option of RFC 2348 when a client asks
(the unit's U-Boot does not: 512-byte blocks). One transfer a thread, each on its own port.
"""
import argparse
import json
from pathlib import Path
import socket
import struct
import sys
import threading
import time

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


def resolve(root, name):
    """The file under root that a requested name means, or None: no name leaves the root, and only files are served."""
    root = Path(root).resolve()
    path = (root / name.lstrip('/')).resolve()
    return path if path.is_file() and root in path.parents else None


def error(code, text):
    return struct.pack('>HH', ERROR, code) + text.encode() + b'\0'


def transfer(root, request, client, address, record, retry=None):
    """Serve one read request from a new port; record how it went."""
    retry = RETRY_SECONDS if retry is None else retry
    started = time.monotonic()
    entry = {'client': client[0], 'name': None, 'bytes': 0, 'blocks': 0, 'resent': 0, 'passed': False}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.bind((address, 0))
        link.settimeout(retry)
        try:
            name, options = parse_request(request)
            entry['name'] = name
            path = resolve(root, name)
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


def serve(root, address, port, record, stop=None):
    """Answer read requests on (address, port) until stop is set; returns the bound port."""
    link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    link.bind((address, port))
    link.settimeout(0.5)
    bound = link.getsockname()[1]

    def loop():
        with link:
            while stop is None or not stop.is_set():
                try:
                    request, client = link.recvfrom(1024)
                except OSError:
                    continue
                threading.Thread(target=transfer, args=(root, request, client, address, record), daemon=True).start()

    if stop is None:
        loop()
    else:
        threading.Thread(target=loop, daemon=True).start()
    return bound


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--address', default='0.0.0.0', help='the address to listen on. The default, every address, is how an ordinary process may take port 69 on macOS; the root it serves is read-only images')
    parser.add_argument('--port', type=int, default=69, help='69 needs privilege; a test may use another')
    parser.add_argument('--log', type=Path, help='a line of JSON for each transfer (the client\'s address is not written)')
    args = parser.parse_args()
    if not args.root.is_dir():
        parser.error('--root must be a directory')

    def record(entry):
        shown = {key: value for key, value in entry.items() if key != 'client'}
        line = json.dumps(shown, sort_keys=True)
        print(line, flush=True)
        if args.log:
            with args.log.open('a') as out:
                out.write(line + '\n')

    print(f'serving {args.root} on port {args.port}', flush=True)
    serve(args.root, args.address, args.port, record)


if __name__ == '__main__':
    sys.exit(main())
