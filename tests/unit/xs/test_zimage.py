# SPDX-License-Identifier: GPL-3.0-only
"""The zImage header reader (xzii_services.image.zimage): its sizes, and what it refuses."""
import struct

import pytest

from xzii_services.image import zimage as header
from xzii_services.util.errors import Refused


def zimage(length=0x4000, unpacked=0x100000, bss=0x8000, heap=0x10000):
    """A file with an ARM zImage's header and size table and nothing else."""
    z = bytearray(length)
    struct.pack_into('<3I', z, 0x24, header.MAGIC, 0, length)
    struct.pack_into('<3I', z, 0x30, 0x04030201, header.TABLE_MARK, 0x100)
    struct.pack_into('<7I', z, 0x100, 6, header.TABLE_MAGIC, 0x200, bss, 0x8000, heap, 0)
    struct.pack_into('<I', z, 0x200, unpacked)
    return bytes(z)


def test_the_sizes_are_the_tables():
    assert header.sizes(zimage()) == (0x100000, 0x8000, 0x10000)


def test_what_is_not_a_zimage_or_has_something_appended_is_refused():
    with pytest.raises(Refused, match='zImage'):
        header.sizes(bytes(0x4000))
    with pytest.raises(Refused, match='appended'):
        header.sizes(zimage() + bytes(64))


def test_size_table_and_word_must_be_inside_the_zimage():
    for at in (0x38, 0x108):
        data = bytearray(zimage())
        struct.pack_into('<I', data, at, len(data))
        with pytest.raises(Refused, match='outside'):
            header.sizes(bytes(data))
