# SPDX-License-Identifier: GPL-3.0-only
import struct

import pytest

from stock import slotimg
from stock.tftp import pack


def elf(span=0x7dbf14):
    data = bytearray(84)
    data[:6] = b'\x7fELF\x01\x01'
    struct.pack_into('<H', data, 18, 40)
    struct.pack_into('<I', data, 28, 52)
    struct.pack_into('<HH', data, 42, 32, 1)
    struct.pack_into('<8I', data, 52, 1, 0, 0x80000000, 0x80000000, 4096, span, 7, 4096)
    return data


def kernel():
    data = bytearray(3367208)
    data[:28] = struct.pack('<7I', *([0xe1a00000] * 7))
    struct.pack_into('<3I', data, 36, slotimg.ZIMAGE_MAGIC, 0, len(data))
    return bytes(data)


def test_tftp_keeps_root_outside_decompressor_relocation_and_kernel_copy():
    original, root = kernel(), b'captured root' * 100
    image, layout = pack(original, root, elf())
    part, extracted = slotimg.unpack(image)
    assert extracted == root and part[:len(original)] == original
    assert layout['root_address'] >= layout['decompressor_bound']
    assert slotimg.KERNEL_ADDRESS + len(part) <= slotimg.LOAD_ADDRESS
    root_offset = layout['root_address'] - slotimg.LOAD_ADDRESS
    assert image[root_offset:root_offset + len(root)] == root
    assert len(part) % 4 == 0
    damaged = bytearray(image)
    damaged[root_offset] ^= 1
    with pytest.raises(slotimg.Unfit):
        slotimg.unpack(damaged)


def test_layout_refuses_kernel_copy_overlapping_tftp_source():
    with pytest.raises(ValueError, match='overlap'):
        pack(kernel(), b'root', elf(16 * 1024 * 1024))
