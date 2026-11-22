# SPDX-License-Identifier: GPL-3.0-only
"""The ARM zImage's own header (arch/arm/boot/compressed/head.S and vmlinux.lds.S)."""
import struct

MAGIC_AT = 0x24
MAGIC = 0x016F2818
END_AT = 0x2C
TABLE_MARK_AT = 0x34
TABLE_MARK = 0x45454545
TABLE_AT = 0x38
TABLE_MAGIC = 0x5A534C4B


class Unfit(ValueError):
    """The kernel is not a zImage this reads; the text says what is wrong."""


def sizes(zimage):
    """(unpacked kernel bytes, kernel bss bytes, the unpacker's heap bytes) from the zImage's table."""
    if len(zimage) < 0x40 or struct.unpack_from('<I', zimage, MAGIC_AT)[0] != MAGIC:
        raise Unfit('the kernel is not an ARM zImage')
    if struct.unpack_from('<I', zimage, END_AT)[0] != len(zimage):
        raise Unfit("the zImage's stated end is not its length: something is already appended to it")
    if struct.unpack_from('<I', zimage, TABLE_MARK_AT)[0] != TABLE_MARK:
        raise Unfit('the zImage has no size table')
    table = struct.unpack_from('<I', zimage, TABLE_AT)[0]
    if not 0 <= table <= len(zimage) - 24:
        raise Unfit('zImage size table is outside the image')
    _, magic, size_at, bss, _, heap = struct.unpack_from('<6I', zimage, table)
    if magic != TABLE_MAGIC:
        raise Unfit("the zImage's size table is not where its header says")
    if not 0 <= size_at <= len(zimage) - 4:
        raise Unfit('zImage size word is outside the image')
    return struct.unpack_from('<I', zimage, size_at)[0], bss, heap
