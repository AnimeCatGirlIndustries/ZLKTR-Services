# SPDX-License-Identifier: GPL-3.0-only
"""What the boot loader fetches: a U-Boot legacy multi-image of two parts, and those parts.

  part 1   the kernel's zImage with its device tree appended
  part 2   the root, a compressed cpio archive

`parts` checks both checksums and gives the kernel, the tree and the root as three separate pieces,
which is what a kexec load takes.
"""
import struct
import subprocess
import tempfile
import zlib

HEADER = struct.Struct('>7I4B32s')
MAGIC, TYPE_MULTI = 0x27051956, 4
ZIMAGE_MAGIC, FDT_MAGIC = 0x016F2818, 0xD00DFEED


class NotAnImage(Exception):
    """The file is not a boot image of this form; the text says what is wrong."""


def parts(image):
    """(kernel, tree, root) of a boot image."""
    if len(image) < HEADER.size:
        raise NotAnImage('shorter than a header')
    fields = list(HEADER.unpack_from(image))
    magic, header_crc, _, size, _, _, data_crc, _, _, kind, _, _ = fields
    fields[1] = 0
    data = image[HEADER.size:HEADER.size + size]
    if magic != MAGIC or kind != TYPE_MULTI:
        raise NotAnImage('not a U-Boot multi-image')
    if zlib.crc32(HEADER.pack(*fields)) != header_crc or len(data) != size or zlib.crc32(data) != data_crc:
        raise NotAnImage('a checksum does not match')
    first, second, end = struct.unpack_from('>3I', data)
    if end != 0 or not first or not second:
        raise NotAnImage('not exactly two parts')
    kernel_part = data[12:12 + first]
    at = 12 + (first + 3 & ~3)
    root = data[at:at + second]
    if len(kernel_part) < 0x30 or struct.unpack_from('<I', kernel_part, 0x24)[0] != ZIMAGE_MAGIC:
        raise NotAnImage('the first part is not a zImage')
    start, stop = struct.unpack_from('<2I', kernel_part, 0x28)
    kernel = kernel_part[:stop - start]
    if len(kernel_part) < len(kernel) + 8 or struct.unpack_from('>I', kernel_part, len(kernel))[0] != FDT_MAGIC:
        raise NotAnImage('no device tree follows the zImage')
    tree = kernel_part[len(kernel):len(kernel) + struct.unpack_from('>I', kernel_part, len(kernel) + 4)[0]]
    return kernel, tree, root


def bootargs(tree):
    """The words of /chosen/bootargs in a device tree: the command line the image's builder gave it."""
    with tempfile.NamedTemporaryFile(suffix='.dtb') as file:
        file.write(tree)
        file.flush()
        found = subprocess.run(['fdtget', '-t', 's', file.name, '/chosen', 'bootargs'], capture_output=True, text=True)
    return found.stdout.split() if found.returncode == 0 else []
