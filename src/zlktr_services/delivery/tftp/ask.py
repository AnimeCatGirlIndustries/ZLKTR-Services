# SPDX-License-Identifier: MIT
"""What `xs serve` is doing, asked of the running server itself and of the journal.

The question is the loader's own read request for the boot name with one option more, `CHECK`. The server finds
the image as it would for the loader and answers with its SHA-256: no bytes are sent, and since it is no fetch,
nothing is recorded. So the answer says that requests are answered now and which image the controller would get,
which a process or a lock that exists does not.
"""
import json
import re
import socket
import struct
import time

from zlktr_services import catalog
from zlktr_services.delivery.tftp.server import CHECK, ERROR, OACK, RRQ
from zlktr_services.util import journal
from zlktr_services.util.errors import require

ADDRESS, PORT = '127.0.0.1', 69
# how long one question waits, and how often it is asked before nothing is there: a server that starts again with new
# code is away for a second or two, and it reads the whole image before it answers
WAIT, TRIES = 3.0, 2
# between two looks of a watch
PERIOD = 10.0


def asked(address, port):
    """The server's answer: the image's SHA-256, `nothing`, `refused`, or `unknown` for anything else; None when nothing
    answers in time. What keeps the question from being sent is raised."""
    request = struct.pack('>H', RRQ) + f'{catalog.BOOT}\0octet\0{CHECK}\x001\0'.encode()
    for _ in range(TRIES):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
            link.settimeout(WAIT)
            link.sendto(request, (address, port))
            try:
                packet = link.recv(1024)
            except TimeoutError:
                continue
        found = re.fullmatch(struct.pack('>H', OACK) + CHECK.encode() + rb'\0([0-9a-f]{64})\0', packet)
        if found:
            return found[1].decode()
        # the codes `server.transfer` answers with: 1, no such file; 2, the catalog refuses the image
        return {struct.pack('>HH', ERROR, 1): 'nothing', struct.pack('>HH', ERROR, 2): 'refused'}.get(packet[:4], 'unknown')
    return None


def chosen():
    """(name, SHA-256) selected in this store; (`nothing`, `nothing`) when nothing is."""
    held = catalog.read()
    name = held['selected'].get(catalog.BOOT)
    if name is None:
        return 'nothing', 'nothing'
    require(name in held['images'], f'{name} is selected and not in the catalog')
    return name, held['images'][name]['sha256']


def serving(address, port):
    """(whether the controller would get what is selected, the line that says so)."""
    got = asked(address, port)
    name, sha = chosen()
    if got not in (None, 'unknown', sha):       # a selection made between the two: asked once more
        got = asked(address, port)
        name, sha = chosen()
    here = f'{name} ({sha[:12]})' if name != sha else 'nothing'
    if got is None:
        return False, f'FAULT: nothing answers on UDP port {port}: xs serve is not running, or takes longer than {WAIT:g} s'
    if got == 'unknown':
        return False, f'FAULT: what answers on UDP port {port} does not answer a check: another program, an older xs serve, or one that failed at it'
    if got == 'refused':
        return False, f'FAULT: the server refuses the image selected in its store; {here} is selected in this one'
    if got != sha:
        return False, f'FAULT: the server gives {got[:12]} and {here} is selected here: it serves another store'
    return True, f'up: {catalog.BOOT} is {here}' + (', as selected: the controller boots from its own flash' if here == 'nothing' else '')


def last():
    """The line about the last fetch of the boot name in the journal."""
    entry = next((e for e in journal.newest(['tftp transfer']) if str(e.get('name')).lstrip('/') == catalog.BOOT), None)
    if entry is None:
        return 'last fetched: nothing in the journal'
    sha = entry.get('sha256')
    names = [name for name, image in catalog.read()['images'].items() if image['sha256'] == sha]
    what = ' or '.join(names) or (f'{sha[:12]}, in no image here' if sha else 'no image')
    # the error can be the client's own words: quoted, so they cannot pass for a line of this or drive a terminal
    return f'last fetched: {what}, {"whole" if entry.get("passed") else f"NOT WHOLE ({json.dumps(entry.get("error"))})"}, {entry["at"]}'


def look(what, *args):
    """What `what` says; when it fails, that, as a fault: a look is for information, and never ends what asked for it."""
    try:
        return what(*args)
    except Exception as failure:  # a damaged store raises KeyError and TypeError too, whose text alone says little
        return False, f'FAULT: this cannot be looked at: {type(failure).__name__}: {failure}'


def check(address, port):
    """One look: whether the server is well, and its lines."""
    well, line = look(serving, address, port)
    readable, fetched = look(lambda: (True, last()))
    return well and readable, [line, fetched]


def watch(address, port):
    """Look until interrupted, and print each line when it is not what it was."""
    said = [None, None]
    while True:
        _, now = check(address, port)
        for before, line in zip(said, now, strict=True):
            if line != before:
                print(f'{time.strftime("%Y-%m-%d %H:%M:%S")}  {line}', flush=True)
        said = now
        time.sleep(PERIOD)
