# SPDX-License-Identifier: GPL-3.0-only
"""Kernel slot B from a nand-slot package, against a stand-in recovery controller."""
import json

import pytest

from xzii_services import unit
from xzii_services.delivery import kexec, slot
from xzii_services.image import nand
from xzii_services.image.payload import digest

RAW = slot.RAW_SIZE
BLOCKS = slot.PARTITION['size'] // nand.ERASE


def package(directory, before, after, ecc, operation='install'):
    """A nand-slot package as xzboot writes it, with its actions computed from before and after."""
    directory.mkdir(parents=True, exist_ok=True)
    files = {'before': ('kernel_b-before.raw', before), 'after': ('kernel_b-after.raw', after), 'ecc': ('slot-ecc.bin', ecc)}
    for name, data in files.values():
        (directory / name).write_bytes(data)
    actions = [dict(offset=o, nand_offset=slot.PARTITION['nand_offset'] + o, bytes=nand.ERASE,
                    before_sha256=digest(slot.block(before, o)), after_sha256=digest(slot.block(after, o)))
               for o in range(0, slot.PARTITION['size'], nand.ERASE) if slot.block(before, o) != slot.block(after, o)]
    manifest = dict(schema=3, kind='nand-slot', operation=operation, target='emulator', platform='pioneerdj,xdj-xz',
                    partition=dict(slot.PARTITION), snapshot=dict(kernel_b_sha256=digest(before)),
                    files={k: dict(file=n, bytes=len(d), sha256=digest(d)) for k, (n, d) in files.items()}, actions=actions)
    (directory / 'manifest.json').write_text(json.dumps(manifest))
    return directory


def with_blocks(base, changes):
    """A copy of raw slot bytes with whole erase blocks replaced: {block number: fill byte}."""
    data = bytearray(base)
    for number, fill in changes.items():
        at = number * nand.ERASE // nand.PAGE * nand.RAW_PAGE
        data[at:at + slot.RAW_BLOCK] = bytes([fill]) * slot.RAW_BLOCK
    return bytes(data)


class Controller:
    """mtd0 (boot), mtd2 (env), mtd3 (kernel_a), mtd4 (kernel_b) as raw bytes; the block writer; RAM scratch."""

    def __init__(self, kernel_b, ecc_for=None, fail_at=None):
        sizes = {0: nand.BOOT_SIZE, 2: nand.ENV_SIZE, 3: slot.PARTITION['size'], 4: slot.PARTITION['size']}
        self.mtd = {n: bytearray(bytes([n]) * (size // nand.PAGE * nand.RAW_PAGE)) for n, size in sizes.items()}
        self.mtd[4] = bytearray(kernel_b)
        self.files, self.writes, self.ecc_for, self.fail_at, self.reads = {}, [], ecc_for or {}, fail_at, 0

    def run(self, command, data=None, timeout=30, check=True, named=False, fresh=False):
        say = lambda text: (text + '\n').encode()  # noqa: E731
        words = command.split()
        names = {0: 'boot', 2: 'env', 3: 'kernel_a', 4: 'kernel_b'}
        if command == 'cat /proc/cmdline':
            return say('console=ttymxc0 recovery rdinit=/init')
        if command == 'cat /proc/device-tree/model':
            return say('Pioneer DJ XDJ-XZ (QEMU xdj-xz)')
        if command.startswith('for f in name'):
            number = int(command.split('/sys/class/mtd/mtd')[1][0])
            size = {0: nand.BOOT_SIZE, 2: 0x100000, 3: 0xa00000, 4: 0xa00000}[number]
            return say('\n'.join([names[number], 'nand', str(size), str(nand.ERASE), str(nand.PAGE), '64', '0', '0x400']))
        if command == '/sbin/mtd-block-write --version':
            return say('mtd-block-write v1')
        if command.startswith('i=0; while pidof'):
            return say('done')
        if command == 'cat /sys/class/mtd/mtd4/ecc_failures /sys/class/mtd/mtd4/corrected_bits':
            self.reads += 1
            return say(f'0 {3 * (self.reads // 2)}')
        if command.startswith('busybox nanddump -n -o'):
            offset, size, number = int(words[words.index('-s') + 1]), int(words[words.index('-l') + 1]), int(words[-1][8])
            at = offset // nand.PAGE * nand.RAW_PAGE
            return bytes(self.mtd[number][at:at + size // nand.PAGE * nand.RAW_PAGE])
        if command.startswith('busybox nanddump --bb=padbad -l'):
            return self.ecc_for.get(digest(bytes(self.mtd[4])), b'not readable')
        if command.startswith(('mkdir', 'chmod')):
            return b''
        if command.startswith('cat > '):
            self.files[words[2]] = data
            return b''
        if command.startswith('sha256sum /tmp/'):
            return say(digest(self.files[words[1]]) + '  x')
        if command.startswith('/sbin/mtd-block-write /dev/mtd'):
            number, offset = int(words[1][8:]), int(words[2])
            assert number == 4, 'only kernel_b is ever written'
            if offset == self.fail_at:
                raise ValueError('program failed')
            at = offset // nand.PAGE * nand.RAW_PAGE
            self.mtd[4][at:at + slot.RAW_BLOCK] = self.files[words[3]]
            self.writes.append(offset)
            return b''
        raise AssertionError(command)


@pytest.fixture
def controller(monkeypatch, store):
    def make(kernel_b, **options):
        made = Controller(kernel_b, **options)
        monkeypatch.setattr(unit, 'run', made.run)
        monkeypatch.setattr(kexec, 'clean_runtime', lambda: [])
        return made
    return make


STOCK = b'\x5a' * RAW
FIT = with_blocks(STOCK, {0: 0x11, 1: 0x22, 2: 0x33, BLOCKS - 1: 0xff})
ECC = b'\x11' * nand.ERASE + b'\x22' * nand.ERASE + b'\x33' * nand.ERASE + b'\xff' * (slot.PARTITION['size'] - 3 * nand.ERASE)


def test_install_writes_exactly_the_packages_blocks_and_nothing_else(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    unit_ = controller(STOCK, ecc_for={digest(FIT): ECC})
    before = {n: bytes(unit_.mtd[n]) for n in (0, 2, 3)}
    result = slot.write(path, 'install', say=lambda line: None)
    assert bytes(unit_.mtd[4]) == FIT and unit_.writes == [0, nand.ERASE, 2 * nand.ERASE, (BLOCKS - 1) * nand.ERASE]
    assert result['complete'] and result['protected_unchanged'] and all(bytes(unit_.mtd[n]) == before[n] for n in (0, 2, 3))
    assert result['corrected_bits'] == 3
    assert slot.plan(path)['written']


def test_restore_is_the_same_writer_on_another_package(tmp_path, controller):
    path = package(tmp_path / 'restore', FIT, STOCK, b'\x5a' * slot.PARTITION['size'], operation='restore')
    unit_ = controller(FIT, ecc_for={digest(STOCK): b'\x5a' * slot.PARTITION['size']})
    slot.write(path, 'restore', say=lambda line: None)
    assert bytes(unit_.mtd[4]) == STOCK
    with pytest.raises(ValueError, match='a package for restore, not install'):
        slot.write(path, 'install', say=lambda line: None)


def test_a_package_whose_actions_are_not_the_differing_blocks_is_refused(tmp_path):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    manifest = json.loads((path / 'manifest.json').read_text())
    manifest['actions'] = manifest['actions'][1:]
    (path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='not exactly the blocks that differ'):
        slot.read(path, 'install')
    manifest = json.loads((package(tmp_path / 'other', STOCK, FIT, ECC) / 'manifest.json').read_text())
    manifest['partition'] = dict(manifest['partition'], name='kernel_a', mtd=3, nand_offset=0x500000)
    (tmp_path / 'other' / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='not for kernel_b'):
        slot.read(tmp_path / 'other', 'install')


def test_a_slot_that_differs_outside_the_packages_blocks_is_refused(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    unit_ = controller(with_blocks(STOCK, {40: 0x77}))
    with pytest.raises(ValueError, match='outside the package'):
        slot.write(path, 'install', say=lambda line: None)
    assert unit_.writes == []


def test_a_failed_write_keeps_its_error_and_the_same_package_finishes_it(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    unit_ = controller(STOCK, ecc_for={digest(FIT): ECC}, fail_at=2 * nand.ERASE)
    with pytest.raises(ValueError, match='program failed'):
        slot.write(path, 'install', say=lambda line: None)
    saved = json.loads(next((slot.store() / 'slots').glob('*/result.json')).read_text())
    assert saved['error'] == 'program failed' and saved['completed'] == [0, nand.ERASE]
    unit_.fail_at = None
    slot.write(path, 'install', say=lambda line: None)
    assert bytes(unit_.mtd[4]) == FIT and unit_.writes[-2:] == [2 * nand.ERASE, (BLOCKS - 1) * nand.ERASE]


def test_a_slot_that_does_not_read_back_through_ecc_is_an_error(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    controller(STOCK)
    with pytest.raises(ValueError, match='through ECC'):
        slot.write(path, 'install', say=lambda line: None)
