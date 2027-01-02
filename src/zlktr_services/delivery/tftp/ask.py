# SPDX-License-Identifier: MIT
"""What `xs serve` is doing, asked of the running server itself and of the journal.

The question is the loader's own read request for the boot name with one option more, `CHECK`. The server finds
the image as it would for the loader and answers with its SHA-256: no bytes are sent, and since it is no fetch,
nothing is recorded. So the answer says that requests are answered now and which image the controller would get,
which a process or a lock that exists does not.
"""
import socket
import struct
import time

from zlktr_services import catalog
from zlktr_services.delivery.tftp.server import CHECK, ERROR, OACK, RRQ
from zlktr_services.util import journal

ADDRESS, PORT = '127.0.0.1', 69
# how long one question waits, and how often it is asked before nothing is there: a server that starts again with new
# code is away for a second or two, and it reads the whole image before it answers
WAIT, TRIES = 3.0, 2
# between two looks of a watch
PERIOD = 10.0


def asked(address, port):
    """The server's answer: an image's SHA-256, or the words for none; None when nothing answers."""
    request = struct.pack('>H', RRQ) + f'{catalog.BOOT}\0octet\0{CHECK}\x001\0'.encode()
    for _ in range(TRIES):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
            link.settimeout(WAIT)
            try:
                link.sendto(request, (address, port))
                packet = link.recv(1024)
            except OSError:
                continue
        code, rest = struct.unpack('>H', packet[:2].rjust(2, b'\0'))[0], packet[2:].split(b'\0')
        if code == OACK and rest[0] == CHECK.encode():
            return rest[1].decode()
        # the codes `server.transfer` answers with: 1, no such file; 2, the catalog refuses the image
        return {(ERROR, 1): 'nothing', (ERROR, 2): 'refused'}.get((code, packet[3] if len(packet) > 3 else 0), 'unknown')
    return None


def serving(address, port):
    """(whether the controller would get what is selected, the line that says so)."""
    # read after the answer too: a selection made meanwhile is not the server's fault
    for _ in range(2):
        before = catalog.read()
        got = asked(address, port)
        if catalog.read()['selected'] == before['selected']:
            break
    name = before['selected'].get(catalog.BOOT)
    sha = before['images'][name]['sha256'] if name else 'nothing'
    chosen = f'{name} ({sha[:12]})' if name else 'nothing'
    if got is None:
        return False, f'FAULT: nothing answers on UDP port {port}: xs serve is not running, and the controller boots from its own flash'
    if got == 'unknown':
        return False, f'FAULT: what answers on UDP port {port} is not this xs serve, or runs older code'
    if got == 'refused':
        return False, f'FAULT: the server refuses {chosen}: its file is not the one that was added, or does not pass inspection'
    if got != sha:
        return False, f'FAULT: the server gives {got[:12]} and {chosen} is selected here: it serves another store'
    return True, f'up: {catalog.BOOT} is {chosen}' + ('' if name else ', as selected: the controller boots from its own flash')


def last():
    """The line about the last fetch of the boot name in the journal."""
    entry = next((e for e in journal.newest(['tftp transfer']) if str(e.get('name')).lstrip('/') == catalog.BOOT), None)
    if entry is None:
        return 'last fetched: nothing in the journal'
    sha = entry.get('sha256')
    names = [name for name, image in catalog.read()['images'].items() if image['sha256'] == sha]
    what = ' or '.join(names) or (f'{sha[:12]}, in no image here' if sha else 'no image')
    return f'last fetched: {what}, {"whole" if entry.get("passed") else f"NOT WHOLE ({entry.get("error")})"}, {entry["at"]}'


def check(address, port):
    """One look: whether the server is well, and its lines."""
    well, line = serving(address, port)
    return well, [line, last()]


def watch(address, port):
    """Look for good, and print each line when it is not what it was."""
    said = [None, None]
    while True:
        _, now = check(address, port)
        for before, line in zip(said, now, strict=True):
            if line != before:
                print(f'{time.strftime("%Y-%m-%d %H:%M:%S")}  {line}', flush=True)
        said = now
        time.sleep(PERIOD)
