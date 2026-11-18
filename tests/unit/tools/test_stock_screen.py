# SPDX-License-Identifier: GPL-3.0-only
"""tools/stock_screen.py: the PNG, without the controller."""
import struct
import zlib

import pytest

from tools import stock_screen


def decode(data):
    """Width, height and the rows of an 8-bit RGB PNG with one IDAT and no filtering."""
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    chunks, at = {}, 8
    while at < len(data):
        size, kind = struct.unpack('>I4s', data[at:at + 8])
        body = data[at + 8:at + 8 + size]
        assert struct.unpack('>I', data[at + 8 + size:at + 12 + size])[0] == zlib.crc32(kind + body)
        chunks[kind] = body
        at += 12 + size
    width, height, depth, colour = struct.unpack('>IIBB', chunks[b'IHDR'][:10])
    assert (depth, colour) == (8, 2)
    raw = zlib.decompress(chunks[b'IDAT'])
    rows = [raw[y * (1 + width * 3):(y + 1) * (1 + width * 3)] for y in range(height)]
    assert all(r[0] == 0 for r in rows)
    return width, height, [r[1:] for r in rows]


def test_pixels_scale_to_the_full_range():
    # red, green, blue, white on the first row; black and a mid grey on the second
    capture = struct.pack('<6H', 0xF800, 0x07E0, 0x001F, 0xFFFF, 0x0000, 0x8410) + b'\0\0\0\0'
    data, colours = stock_screen.png(capture, 4, 2)
    width, height, rows = decode(data)
    assert (width, height, colours) == (4, 2, 6)
    assert rows[0] == bytes((255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255))
    assert rows[1] == bytes((0, 0, 0, 131, 129, 131, 0, 0, 0, 0, 0, 0))


def test_what_follows_the_last_row_is_ignored():
    data, colours = stock_screen.png(struct.pack('<3H', 1, 1, 0xFFFF), 2, 1)
    assert (decode(data)[:2], colours) == ((2, 1), 1)


def test_a_short_capture_is_refused():
    with pytest.raises(ValueError):
        stock_screen.png(b'\0' * 6, 2, 2)
    with pytest.raises(ValueError):
        stock_screen.png(b'', 0, 1)
