# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import struct
import subprocess

import pytest

from images.slot import slotimg
from images.stock_observe.tftp import pack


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
    struct.pack_into('<I', data, 36, slotimg.ZIMAGE_MAGIC)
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


@pytest.mark.parametrize(('line', 'expected'), [
    ('xzii.utility.address=192.168.77.2/24 xzii.source=tftp', '192.168.77.2 255.255.255.0'),
    ('xzii.utility.address=192.0.2.2/20', '192.0.2.2 255.255.240.0'),
    ('xzii.utility.address=192.0.2.2/32', '192.0.2.2 255.255.255.255'),
    ('xzii.observe.address=192.0.2.2 xzii.observe.netmask=255.255.255.0', '192.0.2.2 255.255.255.0'),
])
def test_saved_boot_entry_network_arguments(line, expected):
    script = Path(__file__).resolve().parents[3] / 'images/stock_observe/network.sh'
    assert subprocess.check_output(['sh', str(script), line], text=True).strip() == expected


@pytest.mark.parametrize('line', ['console=test', 'xzii.utility.address=192.0.2.2/33',
                                 'xzii.utility.address=192.0.2.999/24',
                                 'xzii.utility.address=192.0.2/24',
                                 'xzii.observe.address=192.0.2.2'])
def test_bad_network_arguments_stop_startup(line):
    script = Path(__file__).resolve().parents[3] / 'images/stock_observe/network.sh'
    assert subprocess.run(['sh', str(script), line], capture_output=True).returncode != 0
