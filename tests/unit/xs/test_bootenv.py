# SPDX-License-Identifier: MIT
"""The environment partition: the block's form, and the steps of writing a saved block back."""
import hashlib
import struct
import zlib

from conftest import mtd_answer
import pytest

from zlktr_services import unit
from zlktr_services.delivery import bootenv
from zlktr_services.util.errors import Refused
from zlktr_services.util.hashing import sha256

FACTORY = {'bootdelay': '0', 'bootcmd': 'run bootcmd_nand', 'bootcmd_nand': 'run bootargs_base bootargs_nand; bootm',
           'bootargs_base': 'setenv bootargs console=ttymxc0,115200 fec_mac=${ethaddr}', 'loadaddr': '0x10800000',
           'ethaddr': '02:00:00:00:00:01', 'serverip': '192.0.2.9', 'serial_num': 'TEST0001', 'ubifs_formatted': 'true'}
# what the partition holds now: one setting different from the saved FACTORY block
EARLIER = FACTORY | {'bootcmd': 'run bootcmd_net'}


def test_a_block_round_trips_and_is_checked():
    block = bootenv.encode(FACTORY)
    assert len(block) == bootenv.SIZE and bootenv.decode(block) == FACTORY and list(bootenv.decode(block)) == list(FACTORY)
    with pytest.raises(ValueError, match='checksum'):
        bootenv.decode(block[:100] + b'X' + block[101:])
    with pytest.raises(ValueError, match='exactly 128 KiB'):
        bootenv.decode(summed(block[4:-1]))
    for entry in ({'bad name': 'x'}, {'name': 'two\nlines'}):
        with pytest.raises(ValueError, match='not an environment entry'):
            bootenv.encode(entry)
    with pytest.raises(ValueError, match='does not fit'):
        bootenv.encode({'big': 'x' * bootenv.SIZE})


def summed(data):
    return struct.pack('<I', zlib.crc32(data)) + data


@pytest.mark.parametrize('data, why', [
    (b'a=1\0'.ljust(bootenv.SIZE - 4, b'x'), 'has no end'),
    (b'word\0\0', 'not an environment entry'),
    (b'bad name=1\0\0', 'not an environment entry'),
    (b'a=1\0a=2\0\0', 'not an environment entry')])
def test_a_block_with_a_right_checksum_and_no_environment_in_it_is_refused(data, why):
    with pytest.raises(ValueError, match=why):
        bootenv.decode(summed(data.ljust(bootenv.SIZE - 4, b'\0')))


class Controller:
    """Stands for the controller behind unit.run: an env partition, RAM scratch, and the commands the write uses.
    `factory`: the factory's system: its own flash_erase, md5sum but no sha256sum, no sysfs bad_blocks or flags."""

    def __init__(self, block, corrupt=False, writable=True, factory=False, missing=()):
        self.flash, self.files, self.commands, self.corrupt, self.writable = bytearray(block), {}, [], corrupt, writable
        self.factory, self.missing = factory, set(missing)

    def run(self, command, data=None, timeout=30, check=True):
        self.commands.append('upload' if command.startswith('cat >') else 'md5sum' if self.factory and '|| md5sum' in command else command.split()[0])
        if command.startswith('cat /proc/mtd'):
            if self.factory:
                return mtd_answer({'env': (2, 0x400000, 0x100000)}, flags='-', bad='-')
            return mtd_answer({'env': (2, 0x400000, 0x100000)}, flags='0x400' if self.writable else '0x0')
        if command.startswith('command -v '):
            tool = command.split()[2]
            present = {'flash_erase', 'md5sum'} if self.factory else {'sha256sum', 'flash_erase'} - self.missing
            return (b'/usr/bin/' + tool.encode() + b'\n') if tool in present else b''
        if command.startswith('nanddump'):
            return bytes(self.flash)
        if command.startswith('awk'):
            return b'tmpfs\n'
        if command.startswith('df -k'):
            return b'100000\n'
        if command.startswith('cat > /tmp/'):
            self.files[command.split('/tmp/')[1]] = data
            return b''
        if command.startswith('sha256sum /tmp/'):
            data = self.files[command.split()[1].split('/tmp/')[1]]
            return (hashlib.md5(data).hexdigest() if self.factory else sha256(data)).encode() + b'  x\n'
        if command.startswith('/usr/bin/flash_erase'):
            assert command.split()[-3:] == ['/dev/mtd2', '0', '1']
            self.flash[:] = b'\xff' * bootenv.SIZE
            return b''
        if command.startswith('nandwrite'):
            assert bytes(self.flash) == b'\xff' * bootenv.SIZE, 'written without an erase'
            self.flash[:] = self.files['xs-env/env.bin']
            if self.corrupt:
                self.flash[9] ^= 1
            return b''
        return b''


@pytest.fixture
def controller(monkeypatch):
    def make(values, **options):
        made = Controller(bootenv.encode(values), **options)
        monkeypatch.setattr(unit, 'run', made.run)
        return made
    return make


def test_write_saves_erases_writes_and_reads_back(controller, store):
    unit_ = controller(EARLIER)
    new = bootenv.encode(FACTORY)
    said = []
    kept = bootenv.write(new, say=said.append)
    assert bytes(unit_.flash) == new and kept.read_bytes() == bootenv.encode(EARLIER)
    assert [line[:2] for line in said] == ['1.', '2.', '3.', '4.', '5.']
    order = [c for c in unit_.commands if c in ('upload', '/usr/bin/flash_erase', 'nandwrite')]
    assert order == ['upload', '/usr/bin/flash_erase', 'nandwrite']
    # the way out: the saved block written back gives the environment as it was
    bootenv.write(kept.read_bytes(), say=said.append)
    assert bootenv.decode(bytes(unit_.flash)) == EARLIER


def test_writing_what_is_already_there_touches_nothing(controller):
    unit_ = controller(FACTORY)
    bootenv.write(bootenv.encode(FACTORY), say=lambda text: None)
    assert '/usr/bin/flash_erase' not in unit_.commands and 'nandwrite' not in unit_.commands


def test_a_read_back_that_differs_stops_with_the_saved_block_named(controller):
    controller(EARLIER, corrupt=True)
    with pytest.raises(Refused, match='Do not power the controller off') as stopped:
        bootenv.write(bootenv.encode(FACTORY), say=lambda text: None)
    assert 'xs bootenv write --file' in str(stopped.value)


@pytest.mark.parametrize('at', ['/usr/bin/flash_erase', 'nandwrite', 'nanddump'])
def test_a_write_that_fails_once_the_erase_is_sent_names_the_block_that_was_there(controller, store, monkeypatch, at):
    made, erased = controller(EARLIER), []
    answer = made.run

    def run(command, *args, **options):
        if command.startswith('/usr/bin/flash_erase'):
            erased.append(command)
        if erased and command.startswith(at):
            raise unit.Unreachable('the controller did not answer within 60 s')
        return answer(command, *args, **options)
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises(Refused, match='within 60 s.*xs bootenv write --file') as failed:
        bootenv.write(bootenv.encode(EARLIER | {'bootdelay': '3'}), say=lambda text: None)
    kept = str(failed.value).rsplit(' ', 1)[-1]
    monkeypatch.setattr(unit, 'run', answer)
    with open(kept, 'rb') as saved:
        bootenv.write(saved.read(), say=lambda text: None)
    assert bootenv.decode(bootenv.read()) == bootenv.decode(bootenv.encode(EARLIER))


@pytest.mark.parametrize('stop, seen', [(ValueError('the env partition has 1 bad block'), Refused), (BrokenPipeError(32, 'Broken pipe'), Refused),
                                        (KeyboardInterrupt(), KeyboardInterrupt)])
def test_whatever_stops_a_write_after_the_erase_names_the_block_that_was_there(controller, store, monkeypatch, stop, seen):
    made, erased = controller(EARLIER), []
    answer = made.run

    def run(command, *args, **options):
        if erased and command.startswith('nandwrite'):
            raise stop
        if command.startswith('/usr/bin/flash_erase'):
            erased.append(command)
        return answer(command, *args, **options)
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises(seen, match='Do not power the controller off.*xs bootenv write --file'):
        bootenv.write(bootenv.encode(EARLIER | {'bootdelay': '3'}), say=lambda text: None)


def test_what_was_there_is_on_the_disk_before_the_erase(controller, store, kept, monkeypatch):
    made, seen = controller(EARLIER), []
    answer = made.run

    def run(command, *args, **options):
        if command.startswith('/usr/bin/flash_erase'):
            seen.extend(kept(store / 'bootenv'))
        return answer(command, *args, **options)
    monkeypatch.setattr(unit, 'run', run)
    bootenv.write(bootenv.encode(EARLIER | {'bootdelay': '3'}), say=lambda text: None)
    assert len(seen) == 1 and seen[0].read_bytes() == bootenv.encode(EARLIER)


def test_a_controller_gone_at_the_clearing_up_does_not_hide_that_the_block_is_wrong(controller, monkeypatch):
    made = controller(EARLIER, corrupt=True)
    answer = made.run

    def run(command, *args, **options):
        if command == f'rm -rf {bootenv.STAGE}':
            raise unit.Unreachable('the controller did not answer within 30 s')
        return answer(command, *args, **options)
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises(Refused, match='Do not power the controller off'):
        bootenv.write(bootenv.encode(FACTORY), say=lambda text: None)


def test_a_kernel_that_keeps_the_partition_read_only_is_refused_before_anything_is_saved_or_sent(controller, store):
    unit_ = controller(EARLIER, writable=False)
    with pytest.raises(Refused, match='read-only'):
        bootenv.write(bootenv.encode(FACTORY), say=lambda text: None)
    assert 'upload' not in unit_.commands and not (store / 'bootenv').exists()
    # reading is still possible
    assert bootenv.decode(bootenv.read()) == EARLIER


def test_a_partition_with_a_bad_block_or_no_nand_is_refused(monkeypatch):
    monkeypatch.setattr(unit, 'run', lambda command, **options: b'dev: size erasesize name\n--\n')
    with pytest.raises(Refused, match='no partition named env'):
        bootenv.device()
    monkeypatch.setattr(unit, 'run', lambda command, **options: mtd_answer({'env': (2, 0x400000, 0x100000)}, bad='1'))
    with pytest.raises(Refused, match='bad block'):
        bootenv.device()


def test_a_partition_in_blocks_of_another_size_is_refused(monkeypatch):
    monkeypatch.setattr(unit, 'run', lambda command, **options: mtd_answer({'env': (2, 0x400000, 0x100000)}, erase=0x40000))
    with pytest.raises(Refused, match=f'erase block is {2 * bootenv.SIZE} bytes'):
        bootenv.device()


@pytest.mark.parametrize('start, answer, why', [
    ('nanddump', lambda block: block[:-1], f'read {bootenv.SIZE - 1} bytes of the environment'),
    ('awk', lambda _: b'ext4', '/tmp on the controller is not RAM'),
    ('df -k', lambda _: b'511', '/tmp on the controller has 511 kB free, 512 kB are needed'),
    ('sha256sum /tmp/', lambda _: b'', 'neither sha256sum nor md5sum'),
    ('sha256sum /tmp/', lambda _: b'0' * 64 + b'  x', 'env.bin arrived on the controller with other bytes')])
def test_nothing_is_erased_before_the_block_there_is_read_and_the_new_one_is_whole_in_ram(controller, store, monkeypatch, start, answer, why):
    made = controller(EARLIER)

    def run(command, *args, **options):
        said = made.run(command, *args, **options)
        return answer(said) if command.startswith(start) else said
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises((Refused, unit.Unreachable), match=why):
        bootenv.write(bootenv.encode(FACTORY), say=lambda line: None)
    assert '/usr/bin/flash_erase' not in made.commands and bootenv.decode(bytes(made.flash)) == EARLIER


def test_the_factory_system_writes_with_its_own_tools(controller, store):
    unit_ = controller(EARLIER, factory=True)
    new = bootenv.encode(FACTORY)
    said = []
    bootenv.write(new, say=said.append)
    assert bytes(unit_.flash) == new and '/usr/bin/flash_erase' in said[1]
    order = [c for c in unit_.commands if c in ('upload', '/usr/bin/flash_erase', 'nandwrite', 'md5sum', 'sha256sum')]
    assert order == ['upload', 'md5sum', '/usr/bin/flash_erase', 'nandwrite']


def test_a_write_never_drops_what_a_wipe_cannot_bring_back(controller, store):
    unit_ = controller(EARLIER)
    without = {name: value for name, value in FACTORY.items() if name != 'ubifs_formatted'}
    with pytest.raises(Refused, match='ubifs_formatted.*formats its settings'):
        bootenv.write(bootenv.encode(without), say=lambda line: None)
    assert bootenv.decode(bytes(unit_.flash)) == EARLIER
    other = FACTORY | {'serial_num': 'ANOTHER'}
    with pytest.raises(Refused, match='serial_num'):
        bootenv.write(bootenv.encode(other), say=lambda line: None)
    bootenv.write(bootenv.encode(FACTORY), say=lambda line: None)      # keeps them all
    assert bootenv.decode(bytes(unit_.flash))['ubifs_formatted'] == 'true'


def test_a_lost_environment_can_be_written_back(controller, store):
    unit_ = controller(EARLIER)
    unit_.flash[:4] = b'\0\0\0\0'                 # the checksum no longer matches: lost
    said = []
    bootenv.write(bootenv.encode(EARLIER), say=said.append)
    assert bootenv.decode(bytes(unit_.flash)) == EARLIER and any('does not decode' in line for line in said)


def test_a_system_without_flash_erase_is_refused_before_anything_is_read(controller, store):
    unit_ = controller(EARLIER, missing={'flash_erase'})
    with pytest.raises(Refused, match='no flash_erase'):
        bootenv.write(bootenv.encode(FACTORY), say=lambda line: None)
    assert 'nanddump' not in unit_.commands and not (store / 'bootenv').exists()
