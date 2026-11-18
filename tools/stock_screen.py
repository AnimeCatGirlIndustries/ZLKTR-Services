# SPDX-License-Identifier: GPL-3.0-only
"""The stock screen as a PNG, to look at.

    uv run tools/stock_screen.py OUT.png                 # read /dev/fb0 off the controller now
    uv run tools/stock_screen.py OUT.png --from CAPTURE  # a capture taken earlier

`/dev/fb0` under the stock software is the panel's scan-out buffer: rows of 16-bit little-endian RGB565
pixels. Reading it writes nothing on the controller, so it takes no lease. Prints the number of distinct
colours, which tells a blank screen from a drawn one. Refuses an output file that exists.
"""
import argparse
from pathlib import Path
import struct
import sys
import zlib

from xzii_services import unit

WIDTH, HEIGHT = 800, 480


def rgb888(pixel):
    """One RGB565 pixel as three bytes, each channel scaled to the full range."""
    r, g, b = pixel >> 11, (pixel >> 5) & 63, pixel & 31
    return bytes((r * 255 // 31, g * 255 // 63, b * 255 // 31))


def chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def png(capture, width, height):
    """The PNG file's bytes and the number of distinct colours for a capture of at least width x height
    pixels; what follows the last row is ignored."""
    if width <= 0 or height <= 0:
        raise ValueError('width and height must be positive')
    if len(capture) < width * height * 2:
        raise ValueError(f'the capture holds {len(capture) // 2} pixels, fewer than {width}x{height}')
    pixels = struct.unpack(f'<{width * height}H', capture[:width * height * 2])
    table = {p: rgb888(p) for p in set(pixels)}
    # every row starts with filter type 0: the bytes as they are
    rows = b''.join(b'\0' + b''.join(table[p] for p in pixels[y * width:(y + 1) * width]) for y in range(height))
    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)     # 8 bits a channel, RGB
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''),
            len(table))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('out', type=Path)
    parser.add_argument('--from', dest='capture', type=Path, help='a capture of /dev/fb0 taken earlier')
    parser.add_argument('--size', default=f'{WIDTH}x{HEIGHT}', help='WIDTHxHEIGHT of the panel')
    args = parser.parse_args()
    width, height = (int(n) for n in args.size.split('x'))
    capture = args.capture.read_bytes() if args.capture else unit.run('cat /dev/fb0', timeout=60)
    data, colours = png(capture, width, height)
    with args.out.open('xb') as f:
        f.write(data)
    print(f'{args.out}: {colours} distinct colours')


if __name__ == '__main__':
    sys.exit(main())
