# SPDX-License-Identifier: GPL-3.0-only
import struct

import pytest

from images.stock_observe.package import board_entry, kernel_reservation, legacy_atags
from tools.bench.kexec_stock import command_line, validate_placement


def kernel():
    data = bytearray(128)
    data[:28] = struct.pack('<7I', *([0xe1a00000] * 7))
    struct.pack_into('<I', data, 36, 0x016f2818)
    return bytes(data)


def test_legacy_tags_keep_the_physical_xz_revision_and_ram():
    data = legacy_atags(0x63715)
    tags = {}
    while len(data) >= 8:
        size, kind = struct.unpack_from('<II', data)
        if size == 0:
            assert kind == 0 and len(data) == 8
            break
        tags[kind] = struct.unpack_from('<' + 'I' * (size - 2), data, 8)
        data = data[size * 4:]
    assert tags[0x54410001] == (0, 0, 0)
    assert tags[0x54410002] == (0x40000000, 0x10000000)
    assert tags[0x54410007] == (0x63715,)
    assert tags[0x54410006] == (0, 0)
    with pytest.raises(ValueError):
        legacy_atags(0)  # generic board configuration is not the XZ wiring


def test_reservation_includes_load_padding_and_bss():
    elf = bytearray(84)
    elf[:6] = b'\x7fELF\x01\x01'
    struct.pack_into('<H', elf, 18, 40)
    struct.pack_into('<I', elf, 28, 52)
    struct.pack_into('<HH', elf, 42, 32, 1)
    struct.pack_into('<8I', elf, 52, 1, 0, 0x80000000, 0x80000000, 0x7524ec, 0x7dbf14, 7, 4096)
    assert kernel_reservation(elf) == (0x7dbf14, 0x900000)


def test_first_trial_overlap_is_rejected_before_execution():
    old = 'Kernel: address=0x10008000 size=0x007d2b0e\nInitrd: address=0x107db000 size=0x01c5803a'
    with pytest.raises(ValueError):
        validate_placement(old, 0x900000, 0x1c5803a)
    corrected = 'Kernel: address=0x10008000 size=0x00900000\nInitrd: address=0x10908000 size=0x01c5803a'
    assert validate_placement(corrected, 0x900000, 0x1c5803a)['reserved_end'] == 0x10908000


def test_board_adapter_preserves_all_but_the_entry_nop():
    original = kernel()
    adapted = board_entry(original)
    assert adapted[4:] == original[4:]
    # ARM encoding of MOVW r1,#3980, also checked with the cross disassembler.
    assert adapted[:4] == bytes.fromhex('8c1f00e3')
    with pytest.raises(ValueError):
        board_entry(adapted)  # double wrapping must not silently succeed


@pytest.mark.parametrize('data', [b'', b'not a kernel', kernel().replace(b'\x18\x28\x6f\x01', b'xxxx')])
def test_wrong_images_are_rejected(data):
    with pytest.raises(ValueError):
        board_entry(data)


RUNNING = ('console=ttymxc0,115200 fec_mac=02:00:5e:10:00:01 ti_tsc=1 jtag=on '
           'root=/dev/mtdblock5 ubi.mtd=settings mtdparts=old rdinit=/unsafe '
           'nohz_full=3 irqaffinity=0-1 isolcpus=2 xzii.trial=old xzii.source=tftp '
           'xzii.image=aaaaaaaaaaaa xzii.utility.address=192.0.2.2/24')


def test_legacy_boot_does_not_inherit_storage_or_mainline_policy():
    line = command_line(RUNNING, 'bbbbbbbbbbbb', '192.0.2.2', '255.255.255.0', False)
    words = line.split()
    for prefix in ('root=', 'ubi.', 'mtdparts=', 'nohz_full=', 'irqaffinity=', 'xzii.trial=', 'xzii.utility.'):
        assert not any(word.startswith(prefix) for word in words)
    assert [word for word in words if word.startswith('rdinit=')] == ['rdinit=/init']
    assert [word for word in words if word.startswith('isolcpus=')] == ['isolcpus=3']
    assert 'mem=1024M@0x10000000' in words
    assert 'xzii.observe.app=0' in words
    assert 'xzii.source=kexec' in words
    assert 'xzii.image=bbbbbbbbbbbb' in words


@pytest.mark.parametrize('running', [RUNNING + ' ti_tsc=0', RUNNING.replace('jtag=on ', '')])
def test_missing_or_ambiguous_board_identity_is_rejected(running):
    with pytest.raises(ValueError):
        command_line(running, 'bbbbbbbbbbbb', '192.0.2.2', '255.255.255.0', True)


def test_invalid_addresses_and_long_legacy_command_lines_are_rejected():
    with pytest.raises(ValueError):
        command_line(RUNNING, 'bbbbbbbbbbbb', 'not-an-address', '255.255.255.0', True)
    with pytest.raises(ValueError):
        command_line(RUNNING.replace('jtag=on', 'jtag=' + 'a' * 1100),
                     'bbbbbbbbbbbb', '192.0.2.2', '255.255.255.0', True)
