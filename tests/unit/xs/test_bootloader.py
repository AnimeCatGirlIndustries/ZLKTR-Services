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


class Unit:
    """Stands for a recovery controller behind unit.run: mtd0 and mtd2 raw, the block writer, RAM scratch.
    `ecc_wrong`: B reads back through ECC as other data (wrong parity). `fail_at`: the writer fails there."""

    def __init__(self, blobs, ecc_wrong=False, fail_at=None, env=None):
        self.boot, self.env = bytearray(blobs['before']), env if env is not None else blobs['env']
        self.files, self.writes, self.ecc_wrong, self.fail_at = {}, [], ecc_wrong, fail_at

    def raw_read(self, offset, size, source):
        at = offset // nand.PAGE * nand.RAW_PAGE
        return bytes(source[at:at + size // nand.PAGE * nand.RAW_PAGE])

    def run(self, command, data=None, timeout=30, check=True, named=False):
        def say(text):
            return (text + '\n').encode()
        words = command.split()
        if command == 'cat /proc/cmdline':
            return say('console=ttymxc0 recovery rdinit=/init')
        if command == 'cat /proc/device-tree/model':
            return say('Pioneer DJ XDJ-XZ (QEMU xdj-xz)')
        if command.startswith('for f in name'):
            number = command.split('/sys/class/mtd/mtd')[1][0]
            name, size = {'0': ('boot', nand.BOOT_SIZE), '2': ('env', 0x100000),
                          '3': ('kernel_a', 0xa00000), '4': ('kernel_b', 0xa00000)}[number]
            return say('\n'.join([name, 'nand', str(size), str(nand.ERASE), str(nand.PAGE), '64', '0', '0x400']))
        if command.startswith('awk'):
            return say('tmpfs')
        if command.startswith('df -k'):
            return say('65536')
        if command == '/sbin/mtd-block-write --version':
            return say('mtd-block-write v1')
        if command.startswith('sha256sum /sbin/'):
            tool = words[1].rsplit('/', 1)[1]
            return say(digest({'mtd-block-write': b'synthetic writer bytes', 'recovery-reboot': b'synthetic restart bytes'}[tool]) + '  x')
        if command.startswith('cat /sys/class/reboot-mode'):
            return say('normal secondary')
        if command.startswith('i=0; while pidof'):
            return say('done')
        if command.startswith('cat /proc/sys/kernel/random/boot_id'):
            return say('boot-1')
        if command == 'cat /sys/class/mtd/mtd0/ecc_failures':
            return say('0')
        if command.startswith('busybox nanddump -n -o'):
            offset, size, device = int(words[words.index('-s') + 1]), int(words[words.index('-l') + 1]), words[-1]
            slots = {'/dev/mtd3ro': b'\xa3' * (0xa00000 // nand.PAGE * nand.RAW_PAGE),
                     '/dev/mtd4ro': b'\xb4' * (0xa00000 // nand.PAGE * nand.RAW_PAGE)}
            source = self.boot if device == '/dev/mtd0ro' else self.env if device == '/dev/mtd2ro' else slots[device]
            return self.raw_read(offset, size, source)
        if command.startswith('busybox nanddump --bb=padbad'):
            offset, size = int(words[words.index('-s') + 1]), int(words[words.index('-l') + 1])
            data = bootloader.data_pages(self.raw_read(offset, size, self.boot))
            return data[:-1] + b'\0' if self.ecc_wrong else data
        if command.startswith('mkdir') or command.startswith('chmod'):
            return b''
        if command.startswith('cat > '):
            self.files[words[2]] = data
            return b''
        if command.startswith('sha256sum /tmp/'):
            return say(digest(self.files[words[1]]) + '  x')
        if command.startswith('/sbin/mtd-block-write'):
            offset, name = int(words[2]), words[3]
            if offset == self.fail_at:
                raise ValueError('program failed')
            at = offset // nand.PAGE * nand.RAW_PAGE
            self.boot[at:at + bootloader.RAW_BLOCK] = self.files[name]
            self.writes.append(offset)
            return b''
        raise AssertionError(f'unexpected command: {command}')


@pytest.fixture
def controller(monkeypatch, tmp_path):
    from xzii_services import unit as unit_module
    from xzii_services.delivery import kexec

    def make(path, **options):
        blobs, _ = bootloader.read(path)
        made = Unit(blobs, **options)
        monkeypatch.setattr(unit_module, 'run', made.run)
        monkeypatch.setattr(kexec, 'clean_runtime', lambda: [])
        monkeypatch.setenv('XS_STORE', str(tmp_path / 'store'))
        (tmp_path / 'store').mkdir(exist_ok=True)
        return made, blobs
    return make


def test_install_writes_b_then_fcbs_and_verifies_everything(tmp_path, controller):
    path = fixture(tmp_path)
    unit_, blobs = controller(path)
    result = delivery.install(path, say=lambda line: None)
    assert result['installed'] and bytes(unit_.boot) == blobs['after']
    assert unit_.writes == [0x200000, 0x60000, 0x40000, 0x20000, 0]
    assert delivery.plan(path)['installed']


def test_b_that_does_not_read_through_ecc_changes_no_fcb(tmp_path, controller):
    path = fixture(tmp_path)
    unit_, _ = controller(path, ecc_wrong=True)
    with pytest.raises(ValueError, match='through ECC'):
        delivery.install(path, say=lambda line: None)
    assert unit_.writes == [0x200000]


def test_a_failed_write_keeps_its_own_error_and_a_retry_finishes(tmp_path, controller):
    path = fixture(tmp_path)
    unit_, blobs = controller(path, fail_at=0x40000)
    with pytest.raises(ValueError, match='program failed'):
        delivery.install(path, say=lambda line: None)
    saved = json.loads(next((tmp_path / 'store' / 'bootloader').glob('*/result.json')).read_text())
    assert saved['error'] == 'program failed' and saved['completed'] == [0x200000, 0x60000] and not saved['complete']
    unit_.fail_at = None
    unit_.env = b'\0' * len(unit_.env)          # the boot loader ran in between: a resume does not care
    delivery.install(path, say=lambda line: None)
    assert bytes(unit_.boot) == blobs['after'] and unit_.writes[-3:] == [0x40000, 0x20000, 0]


def test_a_fresh_install_needs_the_snapshotted_environment(tmp_path, controller):
    path = fixture(tmp_path)
    unit_, _ = controller(path)
    unit_.env = b'\0' * len(unit_.env)
    with pytest.raises(ValueError, match='environment differs'):
        delivery.install(path, say=lambda line: None)
    assert unit_.writes == []


def test_firmware_with_a_bad_block_marker_is_refused(tmp_path):
    path = fixture(tmp_path)
    blobs, _ = bootloader.read(path)
    marked = bytearray(blobs['firmware'])
    marked[nand.PAGE] = 0
    with pytest.raises(ValueError, match='bad-block marker'):
        bootloader.firmware_pages(bytes(marked))


def test_a_capture_holds_both_kernel_slots_as_well(tmp_path, controller):
    path = fixture(tmp_path)
    unit_, blobs = controller(path)
    record = delivery.capture(tmp_path / 'capture')
    names = sorted(p.name for p in (tmp_path / 'capture').iterdir())
    assert names == ['boot.raw', 'capture.json', 'env.raw', 'kernel_a.raw', 'kernel_b.raw']
    assert (tmp_path / 'capture' / 'boot.raw').read_bytes() == blobs['before']
    assert set(record['geometry']) == {'boot', 'env', 'kernel_a', 'kernel_b'}
    assert record['kernel_b_sha256'] == digest((tmp_path / 'capture' / 'kernel_b.raw').read_bytes())
