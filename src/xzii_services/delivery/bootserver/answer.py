# SPDX-License-Identifier: MIT
"""The boot server's answer: how the controller's boot loader learns where this host is.

The loader asks DHCP for its address by broadcast and takes the lease from whatever DHCP server the
network has. It takes its boot server from a second answer to the same broadcast, a proxyDHCP answer:
a BOOTP reply that gives no address (its `yiaddr` is zero) and names the boot server (`siaddr`). That
answer is made here, by the host that runs `xs serve`, so the network's DHCP server holds nothing about
this host or the controller, and the answer names whichever address the host has on the interface the
question came in on.

Only a loader of ours is answered: one whose vendor class (option 60) is LOADER_CLASS, which its boot
command sets. Every other DHCP client on the network is left to the network's own server; a host that
answered them would be a second DHCP server.

Pure: bytes in, bytes out. The sockets are in `listen.py`.
"""
import ipaddress
import struct

# What a loader of ours sends as its vendor class (xz-uboot's boot command sets `bootp_vci` to it).
LOADER_CLASS = b'zlktr.loader'

CLIENT_PORT, SERVER_PORT = 68, 67
REQUEST, REPLY = 1, 2
COOKIE = bytes((99, 130, 83, 99))
# the fixed part of a BOOTP message, before the cookie and the options
FIXED = struct.Struct('!BBBBIHH4s4s4s4s16s64s128s')
# option codes read or written
MESSAGE_TYPE, SERVER_ID, VENDOR_CLASS, END, PAD = 53, 54, 60, 255, 0
DISCOVER, OFFER, DHCP_REQUEST, DHCP_ACK = 1, 2, 3, 5
# a BOOTP message is at least this long (RFC 951); shorter answers are padded to it
SHORTEST = 300


def options(tail):
    """{code: value} of a message's options, the bytes after its cookie; None when they do not parse."""
    found, at = {}, 0
    while at < len(tail):
        code = tail[at]
        if code == END:
            return found
        if code == PAD:
            at += 1
            continue
        if at + 1 >= len(tail) or at + 2 + tail[at + 1] > len(tail):
            return None
        found[code] = tail[at + 2:at + 2 + tail[at + 1]]
        at += 2 + tail[at + 1]
    return found


def question(packet):
    """What a loader of ours asked, or None for anything else: a reply, another client's request, a
    message that does not parse."""
    if len(packet) < FIXED.size + len(COOKIE) or packet[FIXED.size:FIXED.size + len(COOKIE)] != COOKIE:
        return None
    op, htype, hlen, _, xid, _, _, _, _, _, _, chaddr, _, _ = FIXED.unpack_from(packet)
    asked = options(packet[FIXED.size + len(COOKIE):])
    if op != REQUEST or asked is None or asked.get(VENDOR_CLASS) != LOADER_CLASS:
        return None
    kind = asked.get(MESSAGE_TYPE, b'')
    if kind not in (bytes((DISCOVER,)), bytes((DHCP_REQUEST,))):
        return None
    return {'htype': htype, 'hlen': hlen, 'xid': xid, 'chaddr': chaddr, 'kind': kind[0]}


def answer(asked, server):
    """The reply to `question`'s result that names `server` (an IPv4 address as text) as the boot
    server and gives no address: an offer to a discovery, an acknowledgement to a request."""
    address = ipaddress.IPv4Address(server).packed
    nothing = bytes(4)
    fixed = FIXED.pack(REPLY, asked['htype'], asked['hlen'], 0, asked['xid'], 0, 0,
                       nothing, nothing, address, nothing, asked['chaddr'], b'', b'')
    kind = OFFER if asked['kind'] == DISCOVER else DHCP_ACK
    tail = bytes((MESSAGE_TYPE, 1, kind, SERVER_ID, 4)) + address + bytes((VENDOR_CLASS, len(LOADER_CLASS))) + LOADER_CLASS + bytes((END,))
    reply = fixed + COOKIE + tail
    return reply + bytes(max(0, SHORTEST - len(reply)))
