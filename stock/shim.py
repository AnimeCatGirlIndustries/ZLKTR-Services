# SPDX-License-Identifier: GPL-3.0-only
"""The shim in front of a 3.0 zImage: one kernel image that a modern loader or kexec can start.

Stock loader A starts the 3.0 kernel with the board's number and a tag list. Loader B and kexec
hand over a device tree. The shim (shim.S, shim.c, built by build_shim.sh) is entered in the
zImage's place, writes the tag list from the tree and enters the zImage, which is not changed. It
has a zImage header of its own, so the whole is a zImage to `kexec` and to `xs package`; `wrap`
writes the three words of that header that depend on the kernel behind it.
"""
import struct
import zlib

from stock.slotimg import (
    ZIMAGE_END_AT,
    ZIMAGE_MAGIC,
    ZIMAGE_MAGIC_AT,
    ZIMAGE_TABLE_MAGIC,
    ZIMAGE_TABLE_MARK,
    ZIMAGE_TABLE_MARK_AT,
)

SIZE = 0x2000
START_AT = ZIMAGE_END_AT - 4
# The shim's own header (shim.S): its size table directly after the header, and in it the two words
# `wrap` writes.
TABLE = 0x3C
LENGTH_WORD_AT, BSS_AT = 0x44, 0x48
MIB = 1024 * 1024


def zimage_length(kernel):
    """The length an ARM zImage states of itself; refuses anything else."""
    if len(kernel) < 0x30 or struct.unpack_from('<I', kernel, ZIMAGE_MAGIC_AT)[0] != ZIMAGE_MAGIC:
        raise ValueError('not an ARM zImage')
    start, end = struct.unpack_from('<2I', kernel, START_AT)
    if not 0 < end - start <= len(kernel):
        raise ValueError("the zImage's stated length is not within the file")
    return end - start


def unpacked(kernel):
    """(where the zImage holds its unpacked kernel's length, that length).

    A 3.0 zImage is the unpacker followed by the kernel as one gzip member, whose last four bytes
    are the unpacked length: the word the unpacker itself reads.
    """
    start = kernel.find(b'\x1f\x8b\x08')
    while start >= 0:
        stream = zlib.decompressobj(31)
        try:
            length = len(stream.decompress(kernel[start:]))
        except zlib.error:
            length = 0
        if stream.eof and length > MIB:
            at = len(kernel) - len(stream.unused_data) - 4
            if struct.unpack_from('<I', kernel, at)[0] != length:
                raise ValueError("the gzip member's length word is not the unpacked length")
            return at, length
        start = kernel.find(b'\x1f\x8b\x08', start + 1)
    raise ValueError('no gzip-compressed kernel in the zImage')


def wrap(shim, kernel, memory):
    """The shim and `kernel` (an unmodified zImage) as one zImage.

    `memory` is what the unpacked kernel occupies with its zeroed data; the header's table states
    it as the unpacked length and the rest, which is how kexec keeps the root clear of the kernel.
    """
    if len(shim) != SIZE or struct.unpack_from('<I', shim, ZIMAGE_MAGIC_AT)[0] != ZIMAGE_MAGIC:
        raise ValueError('not the shim')
    if (struct.unpack_from('<2I', shim, ZIMAGE_TABLE_MARK_AT) != (ZIMAGE_TABLE_MARK, TABLE)
            or struct.unpack_from('<2I', shim, TABLE) != (6, ZIMAGE_TABLE_MAGIC)):
        raise ValueError("the shim's size table is not where this packer writes it")
    if any(struct.unpack_from('<I', shim, at)[0] for at in (START_AT, ZIMAGE_END_AT, LENGTH_WORD_AT, BSS_AT)):
        raise ValueError('the shim is already wrapped around a kernel')
    zimage_length(kernel)
    if len(kernel) % 4:
        raise ValueError('the zImage is not a whole number of words')
    at, length = unpacked(kernel)
    if not length <= memory < 128 * MIB:
        raise ValueError("the kernel's memory is less than its unpacked length")
    image = bytearray(shim + kernel)
    struct.pack_into('<I', image, ZIMAGE_END_AT, len(image))
    struct.pack_into('<2I', image, LENGTH_WORD_AT, SIZE + at, memory - length)
    return bytes(image)
