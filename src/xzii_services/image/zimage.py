# SPDX-License-Identifier: GPL-3.0-only
"""The ARM zImage's own header (arch/arm/boot/compressed/head.S and vmlinux.lds.S)."""
import struct

from xzii_services.util.errors import Refused

MAGIC_AT = 0x24
MAGIC = 0x016F2818
END_AT = 0x2C
TABLE_MARK_AT = 0x34
TABLE_MARK = 0x45454545
TABLE_AT = 0x38
TABLE_MAGIC = 0x5A534C4B


def sizes(zimage):
    """(unpacked kernel bytes, kernel bss bytes, the unpacker's heap bytes) from the zImage's table."""
    if len(zimage) < 0x40 or struct.unpack_from('<I', zimage, MAGIC_AT)[0] != MAGIC:
        raise Refused('the kernel is not an ARM zImage')
    if struct.unpack_from('<I', zimage, END_AT)[0] != len(zimage):
        raise Refused("the zImage's stated end is not its length: something is already appended to it")
    if struct.unpack_from('<I', zimage, TABLE_MARK_AT)[0] != TABLE_MARK:
        raise Refused('the zImage has no size table')
    table = struct.unpack_from('<I', zimage, TABLE_AT)[0]
    if not 0 <= table <= len(zimage) - 24:
        raise Refused('zImage size table is outside the image')
    _, magic, size_at, bss, _, heap = struct.unpack_from('<6I', zimage, table)
    if magic != TABLE_MAGIC:
        raise Refused("the zImage's size table is not where its header says")
    if not 0 <= size_at <= len(zimage) - 4:
        raise Refused('zImage size word is outside the image')
    return struct.unpack_from('<I', zimage, size_at)[0], bss, heap


def memory(system_map):
    """What the unpacked kernel occupies with its zeroed data, from its System.map: from its first byte to _end. The
    first byte is the lower of _text and _stext: _text on the modern kernels, _stext on the stock 3.0 one, whose _text
    follows its init sections."""
    symbols = {}
    for words in map(str.split, system_map.splitlines()):
        if len(words) == 3 and words[2] in ('_text', '_stext', '_end'):
            if words[2] in symbols:
                raise Refused(f'System.map has {words[2]} twice')
            symbols[words[2]] = int(words[0], 16)
    if set(symbols) != {'_text', '_stext', '_end'}:
        raise Refused('System.map does not bound the kernel with _text, _stext and _end')
    size = symbols['_end'] - min(symbols['_text'], symbols['_stext'])
    if size <= 0:
        raise Refused('System.map does not bound the kernel with _text, _stext and _end')
    return size
