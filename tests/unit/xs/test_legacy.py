# SPDX-License-Identifier: GPL-3.0-only
"""The slot image packer (xzii_services.image.legacy): the wrapping U-Boot checks, where the
parts land, and what it refuses. docs/components/kernel/spec/README.md#the-slot-image."""
import struct
import zlib

import pytest

from xzii_services.image import legacy as slotimg
from xzii_services.image import uimage


def zimage(length=0x4000, unpacked=0x100000, bss=0x8000, heap=0x10000):
    """A file with an ARM zImage's header and size table and nothing else."""
    z = bytearray(length)
    struct.pack_into("<3I", z, 0x24, slotimg.ZIMAGE_MAGIC, 0, length)
    struct.pack_into("<3I", z, 0x30, 0x04030201, slotimg.ZIMAGE_TABLE_MARK, 0x100)
    struct.pack_into("<7I", z, 0x100, 6, slotimg.ZIMAGE_TABLE_MAGIC, 0x200, bss, 0x8000, heap, 0)
    struct.pack_into("<I", z, 0x200, unpacked)
    return bytes(z)


TREE = struct.pack(">2I", slotimg.FDT_MAGIC, 64) + bytes(56)
ROOT = b"\x1f\x8b" + bytes(range(256)) * 3 + b"x"


def test_the_header_is_what_bootm_checks():
    image = slotimg.pack(zimage(), TREE, ROOT).image
    magic, header_crc, _, size, load, entry, data_crc, os_, arch, kind, comp = struct.unpack_from(">7I4B", image)
    assert (magic, os_, arch, kind, comp) == (0x27051956, 5, 2, 4, 0)
    assert load == entry == 0x10008000
    assert size == len(image) - 64 and data_crc == zlib.crc32(image[64:])
    assert zlib.crc32(image[:4] + bytes(4) + image[8:64]) == header_crc


def test_two_parts_kernel_then_root_each_padded_to_four_bytes():
    z = zimage(length=0x4002)
    layout = slotimg.pack(z, TREE, ROOT)
    kernel_len, root_len, end = struct.unpack_from(">3I", layout.image, 64)
    assert (root_len, end) == (len(ROOT), 0)
    kernel, tree, root = uimage.parts(layout.image)
    assert kernel == z and tree == TREE
    assert not any(layout.image[76 + len(z) + len(TREE):76 + kernel_len])
    assert root == ROOT
    assert len(layout.image) % 4 == 0
    assert layout.root_address == slotimg.LOAD_ADDRESS + 64 + 12 + (kernel_len + 3 & ~3)


def test_a_small_kernel_needs_no_padding():
    z = zimage()
    layout = slotimg.pack(z, TREE, ROOT)
    assert layout.kernel_part == len(z) + len(TREE)
    assert layout.root_address >= layout.moved_end


def test_the_root_image_is_kept_clear_of_the_zimage_after_it_moves():
    # an unpacked kernel that ends just under the load address: the zImage moves to beyond
    # it, which is where the root image would otherwise be
    z = zimage(unpacked=slotimg.LOAD_ADDRESS - slotimg.KERNEL_ADDRESS - 0x10000)
    layout = slotimg.pack(z, TREE, ROOT)
    assert layout.kernel_part > len(z) + len(TREE)
    assert layout.root_address >= layout.moved_end > slotimg.LOAD_ADDRESS
    assert uimage.parts(layout.image)[2] == ROOT


def test_an_image_longer_than_u_boot_reads_is_refused():
    with pytest.raises(slotimg.Unfit, match="too many"):
        slotimg.pack(zimage(), TREE, bytes(slotimg.SLOT_READ))
    assert slotimg.pack(zimage(), TREE, bytes(slotimg.SLOT_READ), read=slotimg.SLOT_SIZE)


def test_what_is_not_a_kernel_or_a_tree_is_refused():
    with pytest.raises(slotimg.Unfit, match="zImage"):
        slotimg.pack(bytes(0x4000), TREE, ROOT)
    with pytest.raises(slotimg.Unfit, match="appended"):
        slotimg.pack(zimage() + TREE, TREE, ROOT)
    with pytest.raises(slotimg.Unfit, match="tree"):
        slotimg.pack(zimage(), bytes(64), ROOT)


def test_a_damaged_image_does_not_unpack():
    image = bytearray(slotimg.pack(zimage(), TREE, ROOT).image)
    image[-10] ^= 1
    with pytest.raises(uimage.NotAnImage, match="checksum"):
        uimage.parts(bytes(image))


def test_size_table_and_word_must_be_inside_the_zimage():
    for at in (0x38, 0x108):
        data = bytearray(zimage())
        struct.pack_into('<I', data, at, len(data))
        with pytest.raises(slotimg.Unfit, match='outside'):
            slotimg.pack(data, TREE, ROOT)
