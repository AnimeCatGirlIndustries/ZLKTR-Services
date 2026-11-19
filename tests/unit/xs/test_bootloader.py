# SPDX-License-Identifier: GPL-3.0-only
import json
import struct

import pytest

from xzii_services.delivery import bootloader as delivery
from xzii_services.image import bootloader, nand, package
from xzii_services.image.payload import digest


def fixture(tmp_path):
    # Synthetic raw data for update admission; BCH/ROM execution is covered by
    # the XZ emulator, not claimed by these byte-transformation tests.
    fcb = bytearray(512)
    fields = {4: 0x20424346, 8: 0x01000000, 20: 2048, 24: 2112, 28: 64,
              44: 4, 48: 512, 52: 512, 56: 4, 60: 10, 64: 3,
              104: 512, 108: 1024, 112: 113, 116: 113, 120: 256,
              124: 1999, 128: 0, 132: 2048}
    for at, value in fields.items():
        struct.pack_into('<I', fcb, at, value)
    struct.pack_into('<I', fcb, 0, ~sum(fcb[4:]) & 0xffffffff)
    page = bytearray(b'\xff' * nand.RAW_PAGE)
    page[12:524] = fcb
    page[524:1036] = bytes(map(nand.parity_13_8, fcb))
    before = bytearray(b'\xff' * bootloader.RAW_BOOT)
    for p in nand.FCB_PAGES:
        before[p * nand.RAW_PAGE:(p + 1) * nand.RAW_PAGE] = page
    a = nand.COPY_STARTS[0] // nand.PAGE * nand.RAW_PAGE
    before[a:a + 100] = bytes(range(100))
    before = nand.driver_view(before)
    data = bytearray(b'\0' * 0x8000)
    data[:0x400] = b'\xff' * 0x400
    struct.pack_into('<I', data, 0x400, 0x402000d1)
    struct.pack_into('<I', data, 0x428, 1)
    off, start = 0x800, 0x177ff000
    struct.pack_into('<11I', data, off, 0x402000d1, 0x17800000, 0, 0, start + off + 32, start + off, 0, 0, start, len(data), 0)
    firmware = nand.physical(b''.join(data[at:at + nand.PAGE] + b'\xff' * 64 for at in range(0, len(data), nand.PAGE)))
    inputs = dict(boot_raw=before, env_raw=b'\xff' * (nand.ENV_SIZE // nand.PAGE * nand.RAW_PAGE), firmware_raw=firmware,
                  writer=b'synthetic writer bytes', reboot=b'synthetic restart bytes')
    text = 'schema = 2\nformat = "nand-loader"\ntarget = "emulator"\nprovenance = "synthetic update admission fixture"\n'
    for name, data in inputs.items():
        (tmp_path / name).write_bytes(data)
        text += f'\n[inputs.{name}]\npath = "{name}"\nsha256 = "{digest(data)}"\n'
    spec = tmp_path / 'spec.toml'
    spec.write_text(text)
    package.package(spec, tmp_path / 'out')
    return tmp_path / 'out'


def test_package_preserves_a_and_orders_metadata_last(tmp_path):
    blobs, record = bootloader.read(fixture(tmp_path))
    offsets = [x['offset'] for x in record['actions']]
    assert offsets == [0x200000, 0x60000, 0x40000, 0x20000, 0]
    a, b = (x // nand.PAGE * nand.RAW_PAGE for x in nand.COPY_STARTS)
    assert blobs['before'][a:b] == blobs['after'][a:b]
    physical = nand.physical(blobs['after'])
    assert [nand.check_fcb(physical[p * nand.RAW_PAGE:(p + 1) * nand.RAW_PAGE]) for p in nand.FCB_PAGES] == [(113, 16)] * 4


def test_tampering_cannot_authorize_primary_changes(tmp_path):
    path = fixture(tmp_path)
    manifest = json.loads((path / 'manifest.json').read_text())
    data = bytearray((path / 'boot-after.raw').read_bytes())
    data[0x100000 // nand.PAGE * nand.RAW_PAGE] ^= 1
    (path / 'boot-after.raw').write_bytes(data)
    manifest['files']['after']['sha256'] = digest(data)
    (path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='protected bytes'):
        bootloader.read(path)


def test_interrupted_changes_are_bounded_and_keep_control_redundancy(tmp_path):
    blobs, record = bootloader.read(fixture(tmp_path))
    current = bytearray(blobs['before'])
    b = nand.COPY_STARTS[1] // nand.PAGE * nand.RAW_PAGE
    current[b:b + 3000] = b'\x55' * 3000  # interrupted B program
    assert delivery.state(current, blobs['env'], blobs, record) == record['actions']
    current[2000] ^= 1  # interrupted one FCB block; the others remain valid
    assert delivery.state(current, blobs['env'], blobs, record)
    for p in nand.FCB_PAGES[1:3]:
        current[p * nand.RAW_PAGE] ^= 1
    with pytest.raises(ValueError, match='two intact FCB'):
        delivery.state(current, blobs['env'], blobs, record)
    with pytest.raises(ValueError, match='environment differs'):
        delivery.state(blobs['before'], b'wrong', blobs, record)


def test_any_protected_block_change_refuses_resume(tmp_path):
    blobs, record = bootloader.read(fixture(tmp_path))
    for offset in (0x80000, 0x100000, 0x180000, 0x280000):
        current = bytearray(blobs['before'])
        current[offset // nand.PAGE * nand.RAW_PAGE] ^= 1
        with pytest.raises(ValueError, match='protected boot bytes'):
            delivery.state(current, blobs['env'], blobs, record)


def test_driver_layout_matches_independent_roundtrip():
    original = bytes((i * 17 + i // 256) % 256 for i in range(nand.RAW_PAGE * 3))
    view = nand.driver_view(original)
    assert view != original and nand.physical(view) == original
    with pytest.raises(ValueError):
        nand.physical(original[:-1])
