# SPDX-License-Identifier: MIT
"""The zImage header reader (zlktr_services.image.zimage): its sizes, and what it refuses."""
import struct

from conftest import zimage
import pytest

from zlktr_services.image import zimage as header
from zlktr_services.util.errors import Refused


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
