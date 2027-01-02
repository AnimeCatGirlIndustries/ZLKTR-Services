# SPDX-License-Identifier: MIT
"""xs flashroot against a stand-in recovery controller: the system volume's check, the UBI volume table read off the
flash, the plan's refusals and its choice of writer, the install's order with its save and read-back, the update's
save, write and proof that the other volumes stayed, and the way back from each kind of recorded save and from a
whole-NAND snapshot."""
import json
import os
import struct
import zlib

from conftest import FULL_NAND, mtd_answer, tree
from conftest import TABLE as BOARD
import pytest

from zlktr_services import unit
from zlktr_services.delivery import flashroot
from zlktr_services.util import store as stores
from zlktr_services.util.errors import Refused
from zlktr_services.util.hashing import sha256

MiB = 1 << 20
ERASE = 0x20000
LEB = ERASE - 4096
# UBI headers need real pages and erase blocks. Shorten the span instead, keeping a
# nonzero prefix, two table copies, non-integral volume sizes and an interior bad block.
TABLE = BOARD if FULL_NAND else {'ubi': (5, 2 * ERASE, 16 * ERASE)}
BAD = 100 if FULL_NAND else 8
SYSTEM, CONFIG, DATA = (64 * MiB, 8 * MiB, 152 * MiB) if FULL_NAND else (2 * ERASE, ERASE, 6 * ERASE)
SYSTEM_LEBS, CONFIG_LEBS, DATA_LEBS = (529, 67, 1200) if FULL_NAND else (3, 2, 6)
START, END = TABLE['ubi'][1], TABLE['ubi'][1] + TABLE['ubi'][2]
LAYOUT = {'page_bytes': 2048, 'erase_block_bytes': ERASE, 'partition': {'name': 'ubi', 'start_bytes': START, 'end_bytes': END},
          'volumes': [{'name': 'system', 'bytes': SYSTEM}, {'name': 'config', 'bytes': CONFIG}, {'name': 'data', 'bytes': None}],
          'volume': 'system'}


def ubifs(size=4096):
    """The start of a UBIFS image: a superblock node first."""
    data = bytearray(size)
    struct.pack_into('<I', data, 0, flashroot.UBIFS_MAGIC)
    data[20] = flashroot.UBIFS_SB_NODE
    return bytes(data)


def volume(directory, image=None, layout=None, limit=SYSTEM - 65536, **change):
    """A system-volume store entry as zlktr-xz publishes it."""
    image = ubifs() if image is None else image
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'system.ubifs').write_bytes(image)
    manifest = dict(image='system.ubifs', sha256=sha256(image), bytes=len(image), limit_bytes=limit, kind='system-volume',
                    layout=layout or LAYOUT) | change
    (directory / 'manifest.json').write_text(json.dumps(manifest))
    return directory


def crc(data):
    return struct.pack('>I', zlib.crc32(data) ^ 0xFFFFFFFF)


def laid_out(size, volumes=(('system', SYSTEM_LEBS), ('config', CONFIG_LEBS), ('data', DATA_LEBS)), image=7, updating=False):
    """A partition's good blocks as ubiformat and three ubimkvol leave them: an erase counter header on every block,
    the volume table (two copies) in the first two, `volumes` as (name, logical blocks)."""
    def ec():
        head = struct.pack('>4sB3xQIII32x', b'UBI#', 1, 0, 2048, 4096, image)
        return head + crc(head)

    def vid(number):
        head = struct.pack('>4sBBBBII4xIIII4xQ12x', b'UBI!', 1, 1, 0, 5, flashroot.LAYOUT_VOLUME, number, 0, 0, 0, 0, number)
        return head + crc(head)
    records = b''
    for number in range(flashroot.RECORDS):
        name, blocks = volumes[number] if number < len(volumes) else ('', 0)
        body = struct.pack('>IIIBBH128sB23x', blocks, 1 if blocks else 0, 0, 1 if blocks else 0,
                           int(updating and number == 0), len(name), name.encode(), 0)
        records += body + crc(body)
    blank = ec() + b'\xff' * (ERASE - 64)
    table = [ec() + b'\xff' * (2048 - 64) + vid(n) + b'\xff' * (2048 - 64) + records + b'\xff' * (LEB - len(records)) for n in (0, 1)]
    return b''.join(table) + blank * (size // ERASE - 2)


class Controller:
    """Stands for the recovery image behind unit.run: its table and tree, sysfs, mtd-utils on its PATH, RAM scratch."""

    def __init__(self, table=TABLE, writable=True, attached=False, bad=0, corrupt=False, recovery=True, tools=flashroot.TOOLS,
                 unsteady=False, layout=False, meddle=False, program_ffs=False, old_nandwrite=False):
        self.table, self.writable, self.attached, self.bad, self.corrupt = table, writable, attached, bad, corrupt
        self.recovery, self.tools, self.unsteady, self.dumps, self.meddle = recovery, set(tools), unsteady, 0, meddle
        self.files, self.commands, self.volumes, self.up = {}, [], [], False
        self.limits = {}            # each command's time limit
        self.program_ffs, self.old_nandwrite, self.programmed = program_ffs, old_nandwrite, set()
        good = table['ubi'][2] - bad * ERASE if 'ubi' in table else 0
        # each page its own content, so that one put back elsewhere shows, and every seventh erased
        self.flash = laid_out(good) if layout else b''.join(b'\xff' * 2048 if n % 7 == 6 else struct.pack('<I', n + 1) * 512 for n in range(good // 2048))
        # a laid-out chip's volumes: their names, sizes and contents as UBI reads them
        self.sizes = [SYSTEM_LEBS * LEB, CONFIG_LEBS * LEB, DATA_LEBS * LEB] if layout else [SYSTEM, CONFIG, DATA]
        self.contents = [(ubifs(8192) + bytes(range(1, 252)) * ((self.sizes[0] - 16384) // 251)).ljust(self.sizes[0], b'\xff'), b'config'.ljust(self.sizes[1], b'\xff'),
                         b'data'.ljust(self.sizes[2], b'\xff')] if layout else []
        if layout:
            self.volumes = ['system', 'config', 'data']

    def volume(self, command):
        return int(command.split('ubi0_')[1].split('/')[0].split()[0])

    def run(self, command, data=None, timeout=30, check=True, **_):
        self.commands.append(command)
        self.limits[command] = timeout
        words = command.split()
        if command.startswith('cat /proc/mtd'):
            return mtd_answer(self.table, flags='0x400' if self.writable else '0x0', bad=str(self.bad))
        if command.startswith('cat /sys/firmware/fdt'):
            return tree(self.table)
        if command == 'cat /proc/cmdline':
            return b'console=ttymxc0 emu recovery rdinit=/init' if self.recovery else b'console=ttymxc0 emu dev rdinit=/init'
        if command.startswith('command -v '):
            return f'/usr/sbin/{words[2]}'.encode() if words[2] in self.tools else b''
        if words[0].startswith('/usr/sbin/') and words[1:2] == ['--version']:
            return f'{words[0].rsplit("/", 1)[1]} (mtd-utils) 2.2.1'.encode()
        if command.startswith('ls /sys/class/ubi'):
            return b'ubi0 ubi_ctrl\n' if self.attached or self.up else b'ubi_ctrl\n'
        if command.startswith('/usr/sbin/ubiattach'):
            self.up = True
            return b''
        if command.startswith('/usr/sbin/ubidetach'):
            self.up = False
            return b''
        if command.startswith('cat /sys/class/ubi/ubi0_') and command.endswith('/upd_marker'):
            return b'0'
        if command.startswith(('sha256sum /dev/ubi0_', 'cat /dev/ubi0_')):
            data = self.contents[self.volume(command)]
            return data if command.startswith('cat') else sha256(data).encode() + b'  x'
        if command.startswith('/usr/sbin/ubiupdatevol'):
            number = self.volume(words[1])
            self.contents[number:number + 1] = [self.files[words[2]].ljust(self.sizes[number], b'\xff')] if self.contents else []
            if self.meddle:
                self.contents[1] = b'changed'.ljust(self.sizes[1], b'\xff')
            return b''
        if command.startswith('cat /sys/class/ubi/ubi0/mtd_num'):
            return b'5'
        if command.startswith('test -d /sys/class/ubi'):
            return b'yes'
        if command.startswith('awk'):
            return b'tmpfs'
        if command.startswith('df -k'):
            return b'500000'
        if command.startswith('cat > '):
            self.files[words[2]] = data
            return b''
        if command.startswith('sha256sum '):
            return sha256(self.files[words[1]]).encode() + b'  x'
        if command.startswith('/usr/sbin/mtdinfo -M'):
            # the eraseblock map: four blocks a line, a bad one marked; the bad blocks start at BAD
            cells = [f'{n:5}: {n * ERASE:08x}' + ('    BAD' if BAD <= n < BAD + self.bad else '       ') for n in range(TABLE['ubi'][2] // ERASE)]
            return ('mtd5\nEraseblock map:\n' + '\n'.join(' '.join(cells[i:i + 4]) for i in range(0, len(cells), 4))).encode()
        if command.startswith('cat /sys/class/mtd/mtd5/writesize'):
            return b'2048'
        if command.startswith('/usr/sbin/nandwrite --help'):
            return b'Usage: nandwrite [OPTION] MTD_DEVICE [INPUTFILE|-]\n  -p, --pad\n' + (b'' if self.old_nandwrite else b'  -k, --skip-all-ffs\n')
        if command.startswith('/usr/sbin/nanddump -n -o'):
            # raw: each page and its 64-byte spare area; a programmed page carries parity, an erased one is all 0xFF
            pages = (self.flash[i:i + 2048] for i in range(0, len(self.flash), 2048))
            return b''.join(page + (b'\xff' * 64 if i not in self.programmed else b'\x00' * 64) if page == b'\xff' * 2048
                            else page + b'\x00' * 64 for i, page in enumerate(pages))
        if command.startswith('/usr/sbin/nanddump'):
            self.dumps += 1
            if self.unsteady and self.dumps == 2:                  # a second read that differs from the first
                return b'\x00' + self.flash[1:]
            return self.flash
        if command.startswith('/usr/sbin/ubimkvol'):
            self.volumes.append(words[words.index('-N') + 1])
            return b''
        if command.startswith('cat /sys/class/ubi/ubi0_') and '/name' in command:
            return self.volumes[self.volume(command)].encode()
        if command.startswith('cat /sys/class/ubi/ubi0_') and command.endswith('/data_bytes'):
            return str(self.sizes[self.volume(command)]).encode()
        if command.startswith('head -c'):
            image = (self.contents[self.volume(words[3])] if self.contents else next(iter(self.files.values()))) + (b'x' if self.corrupt else b'')
            return sha256(image[:int(words[2]) + self.corrupt]).encode() + b'  -'
        if command.startswith('/usr/sbin/nandwrite'):
            assert words[-1] == '-' and data is not None, 'the saved partition is streamed, not staged'
            self.flash = data
            if self.program_ffs or '--skip-all-ffs' not in words:     # a write that programs the pages of 0xFF too
                self.programmed = {i for i in range(len(data) // 2048) if data[i * 2048:(i + 1) * 2048] == b'\xff' * 2048}
            return b''
        return b''


@pytest.fixture
def controller(monkeypatch):
    def make(**options):
        made = Controller(**options)
        monkeypatch.setattr(unit, 'run', made.run)
        return made
    return make


def test_a_system_volume_is_its_manifests_ubifs_image_and_fits_its_volume(tmp_path):
    data, digest, layout = flashroot.system_volume(volume(tmp_path / 'good'))
    assert digest == sha256(ubifs()) and layout['partition']['name'] == 'ubi'
    with pytest.raises(Refused, match='not a UBIFS image'):
        flashroot.system_volume(volume(tmp_path / 'zeros', image=bytes(4096)))
    with pytest.raises(Refused, match='more than'):
        flashroot.system_volume(volume(tmp_path / 'big', limit=100))
    with pytest.raises(Refused, match='not a system-volume'):
        flashroot.system_volume(volume(tmp_path / 'kind', kind='recovery'))
    entry = volume(tmp_path / 'swapped')
    for another in (ubifs(8192), ubifs()[:-1] + b'\x01'):           # of another length, and of the same
        (entry / 'system.ubifs').write_bytes(another)
        with pytest.raises(Refused, match='another image than its manifest names'):
            flashroot.system_volume(entry)


def test_the_plan_refuses_a_table_without_the_partition_or_elsewhere(controller, tmp_path):
    controller(table={k: v for k, v in TABLE.items() if k != 'ubi'})
    with pytest.raises(Refused, match='no partition named ubi'):
        flashroot.plan(volume(tmp_path / 'v'))
    for elsewhere in ((5, START, TABLE['ubi'][2] - ERASE), (5, START + ERASE, TABLE['ubi'][2])):
        controller(table=TABLE | {'ubi': elsewhere})
        with pytest.raises(Refused, match='the layout has'):
            flashroot.plan(volume(tmp_path / 'w'))
    controller()
    with pytest.raises(Refused, match=f'in {ERASE}-byte blocks; the layout has .* in {2 * ERASE}'):
        flashroot.plan(volume(tmp_path / 'x', layout=LAYOUT | {'erase_block_bytes': 2 * ERASE}))


@pytest.mark.parametrize('start, answer, why', [
    ('test -d /sys/class/ubi', b'no', 'the running kernel has no UBI'),
    ('awk', b'ext4', '/tmp on the controller is not RAM'),
    ('df -k', b'1027', '/tmp on the controller has 1027 kB free, 1028 kB are needed')])
@pytest.mark.parametrize('write, options', [(flashroot.install, {}), (flashroot.update, {'layout': True})])
def test_no_write_starts_without_ubi_or_room_for_the_image(controller, tmp_path, store, monkeypatch, write, options, start, answer, why):
    made = controller(**options)
    says(monkeypatch, made, start, lambda _: answer)
    with pytest.raises(Refused, match=why):
        write(volume(tmp_path / 'v'), say=lambda line: None)
    assert no_write(made)


@pytest.mark.parametrize('options, why', [
    (dict(attached=True), 'UBI is attached'),
    (dict(writable=False), 'read-only'),
    (dict(recovery=False), 'runs from the recovery image'),
    (dict(tools=('ubiformat', 'nanddump')), 'no mtd-utils ubiattach'),
])
def test_the_plan_says_what_blocks_it(controller, tmp_path, options, why):
    made = controller(**options)
    review = flashroot.plan(volume(tmp_path / 'v'))
    assert not review['ready'] and any(why in b for b in review['blockers'])
    assert not any(c.startswith(('/usr/sbin/ubiformat ', '/usr/sbin/ubiattach ', '/usr/sbin/nandwrite ', '/usr/sbin/flash_erase '))
                   and '--version' not in c for c in made.commands)


def test_install_saves_first_then_lays_out_and_reads_back(controller, tmp_path, store):
    made = controller(bad=2)
    result = flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)
    assert result['passed'] and result['volume_bytes'] == {'system': SYSTEM, 'config': CONFIG, 'data': DATA}
    order = [c.split()[0].rsplit('/', 1)[-1] for c in made.commands if c.startswith('/usr/sbin/') and '--version' not in c]
    assert order == ['nanddump', 'nanddump', 'nanddump', 'ubiformat', 'ubiattach', 'ubimkvol', 'ubimkvol', 'ubimkvol', 'ubiupdatevol', 'ubidetach']
    assert any('--bb=skipbad' in c for c in made.commands if 'nanddump' in c)
    assert made.volumes == ['system', 'config', 'data']
    saved = next((store / 'flashroot').iterdir())
    assert (saved / 'before.bin').stat().st_size == TABLE['ubi'][2] - 2 * ERASE
    assert json.loads((saved / 'result.json').read_text())['passed']


def test_every_read_of_a_whole_volume_has_the_same_time(controller, tmp_path, store):
    for entry, write, options in (('new', flashroot.install, {}), ('laid-out', flashroot.update, {'layout': True})):
        c = controller(**options)
        write(volume(tmp_path / entry), say=lambda line: None)
        reads = {command: limit for command, limit in c.limits.items() if command.startswith(('head -c', 'sha256sum /dev/ubi0_', 'cat /dev/ubi0_'))}
        assert reads and set(reads.values()) == {flashroot.VOLUME_READ_SECONDS}, reads


def test_a_read_back_that_differs_stops_and_names_the_way_back(controller, tmp_path, store):
    controller(corrupt=True)
    with pytest.raises(Refused, match='does NOT read back') as stopped:
        flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)
    assert 'xs flashroot restore' in str(stopped.value)
    saved = next((store / 'flashroot').iterdir())
    assert 'error' in json.loads((saved / 'result.json').read_text())


def saved_install(controller, tmp_path, bad=1):
    """A recorded save, as an install leaves it."""
    controller(bad=bad)
    flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)
    return next((stores.store() / 'flashroot').iterdir())


def test_restore_writes_a_recorded_save_back(controller, tmp_path, store):
    saved = saved_install(controller, tmp_path)
    made = controller(bad=1)
    flashroot.restore(saved, say=lambda line: None)
    order = [c.split()[0].rsplit('/', 1)[-1] for c in made.commands if c.startswith('/usr/sbin/') and '--help' not in c
             and '--version' not in c]
    assert order == ['flash_erase', 'nandwrite', 'nanddump', 'nanddump']
    assert any(c.startswith('/usr/sbin/nandwrite -p --skip-all-ffs ') for c in made.commands)


def test_a_restore_that_programs_the_erased_pages_is_refused(controller, tmp_path, store):
    saved = saved_install(controller, tmp_path)
    made = controller(bad=1, program_ffs=True)
    made.flash = b'\xff' * 4096 + made.flash[4096:]
    (saved / 'before.bin').write_bytes(made.flash)
    record = json.loads((saved / 'result.json').read_text()) | {'before_sha256': sha256(made.flash)}
    (saved / 'result.json').write_text(json.dumps(record))
    blank = sum(made.flash[at:at + 2048] == b'\xff' * 2048 for at in range(0, len(made.flash), 2048))
    with pytest.raises(Refused, match=f'{blank} pages of /dev/mtd5 read 0xFF through ECC but are programmed'):
        flashroot.restore(saved, say=lambda line: None)


def test_a_restore_needs_a_nandwrite_that_skips_pages_of_0xff(controller, tmp_path, store):
    saved = saved_install(controller, tmp_path)
    made = controller(bad=1, old_nandwrite=True)
    with pytest.raises(Refused, match='has no --skip-all-ffs'):
        flashroot.restore(saved, say=lambda line: None)
    assert not any(c.startswith(('/usr/sbin/flash_erase -q', '/usr/sbin/nandwrite -p')) for c in made.commands)


def test_restore_refuses_a_file_that_is_not_the_recorded_save(controller, tmp_path, store):
    saved = saved_install(controller, tmp_path)
    (saved / 'before.bin').write_bytes(b'\x33' * len((saved / 'before.bin').read_bytes()))
    made = controller(bad=1)
    with pytest.raises(Refused, match='not the save its record names'):
        flashroot.restore(saved / 'before.bin', say=lambda line: None)
    assert not any('flash_erase' in c or 'nandwrite' in c for c in made.commands)


def test_restore_refuses_when_the_bad_blocks_changed(controller, tmp_path, store):
    saved = saved_install(controller, tmp_path)
    made = controller(bad=3)
    with pytest.raises(Refused, match='bad blocks have changed'):
        flashroot.restore(saved, say=lambda line: None)
    assert not any(c.startswith(('/usr/sbin/flash_erase', '/usr/sbin/nandwrite')) for c in made.commands)


def test_install_writes_nothing_when_two_reads_of_the_partition_differ(controller, tmp_path, store):
    made = controller(unsteady=True)
    with pytest.raises(Refused, match='two reads of /dev/mtd5 through ECC differ'):
        flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)
    assert not any(c.startswith(('/usr/sbin/ubiformat ', '/usr/sbin/ubiattach ')) and '--version' not in c for c in made.commands)


def test_the_volume_table_is_read_off_the_flash_and_chooses_the_writer():
    table = flashroot.ubi_table(laid_out(40 * ERASE), ERASE)
    assert table['leb_bytes'] == LEB
    assert [(v['id'], v['name'], v['bytes']) for v in table['volumes']] == [(0, 'system', SYSTEM_LEBS * LEB), (1, 'config', CONFIG_LEBS * LEB), (2, 'data', DATA_LEBS * LEB)]
    assert flashroot.operation(LAYOUT, table) == 'update'
    assert flashroot.operation(LAYOUT, flashroot.ubi_table(laid_out(40 * ERASE, volumes=(('system', 600), ('config', CONFIG_LEBS), ('data', 9))), ERASE)) == 'install'
    assert flashroot.operation(LAYOUT, flashroot.ubi_table(laid_out(40 * ERASE, volumes=(('rootfs', SYSTEM_LEBS),)), ERASE)) == 'install'
    assert flashroot.ubi_table(b'\x5a' * 40 * ERASE, ERASE) is None                       # not UBI: stock's, or anything
    two = laid_out(4 * ERASE) + laid_out(4 * ERASE, image=8)[2 * ERASE:]
    assert flashroot.ubi_table(two, ERASE) is None                                          # blocks of two UBI images
    broken = bytearray(laid_out(4 * ERASE))
    broken[4096 + 20] ^= 1                                                                  # one copy's record fails its check:
    assert flashroot.ubi_table(bytes(broken), ERASE)                                        #   the other copy stands
    broken[ERASE + 4096 + 20] ^= 1
    assert flashroot.ubi_table(bytes(broken), ERASE) is None
    assert flashroot.operation(LAYOUT, None) == 'install'


def test_the_plan_names_the_writer_the_chip_takes(controller, tmp_path):
    controller(layout=True)
    assert flashroot.plan(volume(tmp_path / 'v'))['operation'] == 'update'
    controller()
    assert flashroot.plan(volume(tmp_path / 'w'))['operation'] == 'install'


def test_install_refuses_a_laid_out_chip(controller, tmp_path, store):
    made = controller(layout=True)
    with pytest.raises(Refused, match='would erase config, data: a new system goes in with xs flashroot update'):
        flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)
    assert not any(c.startswith(('/usr/sbin/ubiformat', '/usr/sbin/ubiattach')) and '--version' not in c for c in made.commands)


def test_update_refuses_a_chip_not_laid_out(controller, tmp_path, store):
    made = controller()
    with pytest.raises(Refused, match='laid out with xs flashroot install'):
        flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)
    assert not any(c.startswith(('/usr/sbin/ubiattach', '/usr/sbin/ubiupdatevol')) and '--version' not in c for c in made.commands)


def test_update_saves_the_system_volume_then_writes_it_alone(controller, tmp_path, store):
    made = controller(layout=True)
    before = made.contents[0]
    image = ubifs(4096)
    result = flashroot.update(volume(tmp_path / 'v', image=image), say=lambda line: None)
    assert result['passed'] and set(result['kept']) == {'config', 'data'}
    order = [c.split()[0].rsplit('/', 1)[-1] for c in made.commands
             if c.startswith(('/usr/sbin/', 'cat /dev/ubi', 'sha256sum /dev/ubi')) and '--version' not in c]
    assert order == ['nanddump', 'ubiattach', 'sha256sum', 'sha256sum', 'cat', 'cat', 'ubiupdatevol', 'sha256sum', 'sha256sum', 'ubidetach']
    assert any(c.startswith('/usr/sbin/ubiupdatevol /dev/ubi0_0 ') for c in made.commands)
    assert made.contents[0].startswith(image) and made.contents[1].startswith(b'config') and not made.up
    saved = next((store / 'flashroot').iterdir())
    assert (saved / 'system.bin').read_bytes() == before and result['saved_sha256'] == sha256(before)


def gone(made, after):
    """The controller answers nothing more once a command that starts with `after` has been sent."""
    answer, lost = made.run, []

    def run(command, *args, **options):
        if lost:
            raise unit.Unreachable('the controller did not answer within 30 s')
        if command.startswith(after) and '--version' not in command:
            lost.append(command)
            record = json.loads((next((stores.store() / 'flashroot').iterdir()) / 'result.json').read_text())
            assert 'saved_sha256' in record or 'before_sha256' in record, 'the save is on record before the first write'
            raise unit.Unreachable('the controller did not answer within 600 s')
        return answer(command, *args, **options)
    return run


@pytest.mark.parametrize('fault', ['reads back differently', 'stops answering'])
def test_an_update_that_fails_after_its_save_leaves_a_save_that_restores(controller, tmp_path, store, monkeypatch, fault):
    made = controller(layout=True, corrupt=fault == 'reads back differently')
    before = made.contents[0]
    if fault == 'stops answering':
        monkeypatch.setattr(unit, 'run', gone(made, '/usr/sbin/ubiupdatevol'))
    with pytest.raises(Refused, match='does NOT read back|did not answer within 600 s') as failed:
        flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)
    saved = next((store / 'flashroot').iterdir())
    assert f'xs flashroot restore {saved}' in str(failed.value)
    again = controller(layout=True)
    again.contents[0] = b'half written'.ljust(len(before), b'\xff')
    flashroot.restore(saved, say=lambda line: None)
    assert again.contents[0] == before


def test_an_install_that_loses_the_controller_leaves_a_save_that_restores(controller, tmp_path, store, monkeypatch):
    made = controller()
    before = made.flash
    monkeypatch.setattr(unit, 'run', gone(made, '/usr/sbin/ubiformat'))
    with pytest.raises(Refused, match='within 600 s; the partition as it was: xs flashroot restore'):
        flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)
    again = controller()
    again.flash = b'\x00' * len(before)
    flashroot.restore(next((store / 'flashroot').iterdir()), say=lambda line: None)
    assert again.flash == before


WRITES = ('/usr/sbin/ubiformat', '/usr/sbin/ubiupdatevol', '/usr/sbin/flash_erase', '/usr/sbin/nandwrite')


def writes(command):
    return command.startswith(WRITES) and not command.endswith(('--version', '--help 2>&1 || true')) and '--version' not in command


def says(monkeypatch, made, start, answer):
    """The stand-in answers the commands that start with `start` with `answer(its own answer)`."""
    def run(command, *args, **options):
        said = made.run(command, *args, **options)
        return answer(said) if command.startswith(start) else said
    monkeypatch.setattr(unit, 'run', run)


def no_write(made):
    return not any(writes(command) for command in made.commands)


def cut(made, at, answers):
    """The controller's `run`, where command number `at` fails half done: a write to the flash leaves half of what it
    was to put there, and nothing answers afterwards unless `answers`."""
    whole, count = made.run, [0]

    def run(command, data=None, **options):
        count[0] += 1
        if count[0] < at or (answers and count[0] > at):
            return whole(command, data, **options)
        if count[0] == at and writes(command):
            whole(command, data, **options)
            if 'ubiupdatevol' in command and made.contents:
                number = made.volume(command)
                kept = made.contents[number]
                made.contents[number] = kept[:len(kept) // 2].ljust(len(kept), b'\xff')
            elif 'ubi' not in command.split()[0]:
                made.flash = made.flash[:len(made.flash) // 2].ljust(len(made.flash), b'\xff')
        raise unit.Unreachable('the controller did not answer within 30 s')
    return run


def steps_after_the_save(controller, write, **options):
    """The numbers of the commands a whole run of `write` sends once its save is on record, and how many it sends."""
    made, first = controller(**options), []
    whole = made.run

    def run(command, data=None, **kinds):
        answer = whole(command, data, **kinds)
        records = [json.loads(p.read_text()) for p in (stores.store() / 'flashroot').glob('*/result.json')] if (stores.store() / 'flashroot').is_dir() else []
        if not first and any('saved_sha256' in r or 'before_sha256' in r for r in records):
            first.append(len(made.commands))
        return answer
    made.run = run
    unit.run = run
    write()
    for done in (stores.store() / 'flashroot').iterdir():
        for file in done.iterdir():
            file.unlink()
        done.rmdir()
    return range(first[0], len(made.commands) + 1)


@pytest.mark.parametrize('answers', [True, False], ids=['one command fails', 'nothing answers after it'])
def test_an_update_that_fails_at_any_step_after_its_save_is_undone_byte_for_byte(controller, tmp_path, store, monkeypatch, answers):
    entry = volume(tmp_path / 'v', image=ubifs(6000))
    monkeypatch.setattr(unit, 'run', unit.run)
    steps = steps_after_the_save(controller, lambda: flashroot.update(entry, say=lambda line: None), layout=True)
    assert len(steps) >= 6
    for at in steps:
        made = controller(layout=True)
        before = [bytes(c) for c in made.contents]
        monkeypatch.setattr(unit, 'run', cut(made, at, answers))
        try:
            flashroot.update(entry, say=lambda line: None)
        except Refused as failed:
            saved = max((store / 'flashroot').iterdir(), key=lambda path: path.stat().st_ctime_ns)
            assert f'xs flashroot restore {saved}' in str(failed), at
        else:
            assert at == steps[-1], 'only the clearing up may fail unseen'
            continue
        made.up = made.up and answers                     # gone, it is started again on the recovery image, which attaches nothing
        monkeypatch.setattr(unit, 'run', made.run)
        flashroot.restore(saved, say=lambda line: None)
        assert made.contents == before, f'after command {at}'


@pytest.mark.parametrize('answers', [True, False], ids=['one command fails', 'nothing answers after it'])
def test_an_install_that_fails_at_any_step_after_its_save_is_undone_byte_for_byte(controller, tmp_path, store, monkeypatch, answers):
    entry = volume(tmp_path / 'v')
    monkeypatch.setattr(unit, 'run', unit.run)
    steps = steps_after_the_save(controller, lambda: flashroot.install(entry, say=lambda line: None))
    assert len(steps) >= 12
    for at in steps:
        made = controller()
        before = bytes(made.flash)
        monkeypatch.setattr(unit, 'run', cut(made, at, answers))
        if at == steps[-1]:                                  # the clearing up alone: the write has passed
            assert flashroot.install(entry, say=lambda line: None)['passed']
            continue
        with pytest.raises(Refused) as failed:
            flashroot.install(entry, say=lambda line: None)
        saved = max((store / 'flashroot').iterdir(), key=lambda path: path.stat().st_ctime_ns)
        assert f'xs flashroot restore {saved}' in str(failed.value), at
        made.up, made.flash = made.up and answers, b'\x00' * len(before)          # formatted, or half so
        monkeypatch.setattr(unit, 'run', made.run)
        flashroot.restore(saved, say=lambda line: None)
        assert made.flash == before, f'after command {at}'


@pytest.mark.parametrize('write, options, names', [(flashroot.install, {}, {'before.bin', 'result.json'}),
                                                   (flashroot.update, {'layout': True}, {'system.bin', 'result.json'})])
def test_what_was_there_and_its_record_are_on_the_disk_before_the_first_write(controller, tmp_path, store, kept, monkeypatch, write, options, names):
    made, seen = controller(**options), []

    def run(command, *args, **kinds):
        if writes(command) and not seen:
            seen.append({p.name for p in kept(next((store / 'flashroot').iterdir()))})
        return Controller.run(made, command, *args, **kinds)
    monkeypatch.setattr(unit, 'run', run)
    write(volume(tmp_path / 'v'), say=lambda line: None)
    assert seen == [names]


def failed_update(controller, tmp_path, store, monkeypatch):
    """A stand-in whose update failed at its volume's write, and the save's directory."""
    made = controller(layout=True)
    monkeypatch.setattr(unit, 'run', lambda command, *a, **o: gone_at(made, 'ubiupdatevol', command, *a, **o))
    with pytest.raises(Refused, match='xs flashroot restore'):
        flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)
    monkeypatch.setattr(unit, 'run', made.run)
    return made, next((store / 'flashroot').iterdir())


def gone_at(made, tool, command, *args, **options):
    if f'/{tool} /' in command:
        raise unit.Unreachable('the controller did not answer within 600 s')
    return Controller.run(made, command, *args, **options)


@pytest.mark.parametrize('answer, why', [('command -v pidof', 'still running on the controller'), ('ls /sys/class/ubi', 'UBI is attached')])
def test_a_restore_waits_for_a_write_left_running_and_for_no_attached_partition(controller, tmp_path, store, monkeypatch, answer, why):
    made, saved = failed_update(controller, tmp_path, store, monkeypatch)
    before = list(made.contents)
    says(monkeypatch, made, answer, lambda _: b'ubi0')
    with pytest.raises(Refused, match=why):
        flashroot.restore(saved, say=lambda line: None)
    assert made.contents == before


@pytest.mark.parametrize('answer, said, why', [('command -v pidof', b'812', 'still running on the controller'), ('command -v pidof', b'none', 'has no pidof'),
                                               ('ls /sys/class/ubi', b'ubi0', 'UBI is attached')])
@pytest.mark.parametrize('write', ['install', 'update', 'snapshot restore'])
def test_no_write_starts_beside_one_left_running_or_on_an_attached_partition(controller, tmp_path, store, monkeypatch, write, answer, said, why):
    made = controller(layout=write == 'update')
    work = {'install': lambda: flashroot.install(volume(tmp_path / 'v'), say=lambda line: None),
            'update': lambda: flashroot.update(volume(tmp_path / 'v'), say=lambda line: None),
            'snapshot restore': lambda: flashroot.restore(snapshot(tmp_path / 's', chip_with([1] * (TABLE['ubi'][2] // ERASE))), say=lambda line: None)}[write]
    says(monkeypatch, made, answer, lambda _: said)
    with pytest.raises(Refused, match=why):
        work()
    assert no_write(made)


def test_a_volume_restore_that_leaves_anything_after_the_save_is_refused(controller, tmp_path, store, monkeypatch):
    made, saved = failed_update(controller, tmp_path, store, monkeypatch)

    def run(command, *args, **options):
        answer = made.run(command, *args, **options)
        if '/ubiupdatevol /' in command:
            made.contents[0] = made.contents[0][:-1] + b'\x00'
        return answer
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises(Refused, match='does NOT read back whole'):
        flashroot.restore(saved, say=lambda line: None)


def test_a_partition_restore_whose_bytes_come_back_otherwise_is_refused(controller, tmp_path, store, monkeypatch):
    made = controller()
    flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)

    def run(command, *args, **options):
        answer = made.run(command, *args, **options)
        if '/nandwrite ' in command and command.endswith(' -'):
            made.flash = made.flash[ERASE:] + made.flash[:ERASE]
        return answer
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises(Refused, match='read'):
        flashroot.restore(next((store / 'flashroot').iterdir()), say=lambda line: None)


def test_a_disk_full_at_the_last_record_does_not_hide_the_failure_or_the_save(controller, tmp_path, store, monkeypatch):
    made = controller(layout=True, corrupt=True)
    before, write, count = made.contents[0], flashroot.render.write, [0]

    def full(path, data):
        count[0] += 1
        if count[0] > 1:
            raise OSError(28, 'No space left on device')
        write(path, data)
    monkeypatch.setattr(flashroot.render, 'write', full)
    with pytest.raises(Refused, match='does NOT read back.*xs flashroot restore'):
        flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)
    made.corrupt = False
    flashroot.restore(next((store / 'flashroot').iterdir()), say=lambda line: None)
    assert made.contents[0] == before


def test_a_disk_full_at_the_last_record_of_a_write_that_passed_is_said(controller, tmp_path, store, monkeypatch):
    controller(layout=True)
    write, count = flashroot.render.write, [0]

    def full(path, data):
        count[0] += 1
        if count[0] > 1:
            raise OSError(28, 'No space left on device')
        write(path, data)
    monkeypatch.setattr(flashroot.render, 'write', full)
    with pytest.raises(OSError, match='No space left'):
        flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)


def killed(work):
    """Run `work` in a process of its own; its exit status. The status 9 stands for a kill or a power loss: the process
    ends where it is, and no `finally` runs."""
    child = os.fork()
    if not child:
        try:
            work()
        finally:
            os._exit(1)
    return os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])


def test_a_kill_at_the_first_write_leaves_a_save_that_restores(controller, tmp_path, store, monkeypatch):
    made = controller(layout=True)
    before, whole = made.contents[0], made.run
    monkeypatch.setattr(unit, 'run', lambda command, *a, **o: os._exit(9) if writes(command) else whole(command, *a, **o))
    assert killed(lambda: flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)) == 9
    again = controller(layout=True)
    again.contents[0] = b'half written'.ljust(len(before), b'\xff')
    flashroot.restore(next((store / 'flashroot').iterdir()), say=lambda line: None)
    assert again.contents[0] == before


def test_a_kill_between_the_save_and_its_record_has_written_nothing_and_says_so(controller, tmp_path, store, monkeypatch):
    made = controller(layout=True)
    whole, sent = made.run, tmp_path / 'sent'
    monkeypatch.setattr(unit, 'run', lambda command, *a, **o: (sent.open('a').write(command + '\n') if writes(command) else None, whole(command, *a, **o))[1])
    replace = os.replace

    def dies_at_the_record(source, target):
        if str(target).endswith('result.json'):
            os._exit(9)
        return replace(source, target)
    monkeypatch.setattr(os, 'replace', dies_at_the_record)
    assert killed(lambda: flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)) == 9
    monkeypatch.setattr(os, 'replace', replace)
    assert not sent.exists()
    saved = next((store / 'flashroot').iterdir())
    assert (saved / 'system.bin').read_bytes() == made.contents[0] and not (saved / 'result.json').exists()
    with pytest.raises(Refused, match='has no record beside it'):
        flashroot.restore(saved, say=lambda line: None)


def test_update_refuses_when_another_volume_changed(controller, tmp_path, store):
    made = controller(layout=True, meddle=True)
    with pytest.raises(Refused, match='config changed while only the system volume was written') as stopped:
        flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)
    assert 'xs flashroot restore' in str(stopped.value) and not made.up


def test_a_volume_restore_puts_the_saved_system_back_alone(controller, tmp_path, store):
    made = controller(layout=True)
    before = made.contents[0]
    flashroot.update(volume(tmp_path / 'v', image=ubifs(4096)), say=lambda line: None)
    saved = next((store / 'flashroot').iterdir())
    assert flashroot.restore(saved, say=lambda line: None) == sha256(before)
    assert made.contents[0] == before and made.contents[1].startswith(b'config') and not made.up
    assert not any(c.startswith(('/usr/sbin/flash_erase', '/usr/sbin/nandwrite', '/usr/sbin/ubiformat')) and '--version' not in c
                   for c in made.commands)


def test_a_volume_restore_after_a_release_ran_keeps_config_and_data_as_they_are_now(controller, tmp_path, store):
    made = controller(layout=True)
    before = made.contents[0]
    flashroot.update(volume(tmp_path / 'v', image=ubifs(4096)), say=lambda line: None)
    made.contents[1] = b'the release wrote this'.ljust(made.sizes[1], b'\xff')    # the release's own writes
    saved = next((store / 'flashroot').iterdir())
    review = flashroot.restore(saved, plan=True)
    assert review['writes'] == 'the system volume alone' and review['keeps'].startswith('config, data as they are now')
    flashroot.restore(saved, say=lambda line: None)
    assert made.contents[0] == before and made.contents[1].startswith(b'the release wrote this')


def test_a_volume_restore_refuses_volumes_other_than_the_update_found(controller, tmp_path, store):
    made = controller(layout=True)
    flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)
    saved = next((store / 'flashroot').iterdir())
    made.sizes[1] += LEB
    with pytest.raises(Refused, match='the config volume is'):
        flashroot.restore(saved, say=lambda line: None)
    assert sum(c.startswith('/usr/sbin/ubiupdatevol /dev/') for c in made.commands) == 1 and not made.up


def snapshot(directory, chip, bad=(), **change):
    """A whole-NAND snapshot as one is kept: the chip's corrected data, bad blocks padded with 0xFF."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'nand.data').write_bytes(chip)
    meta = {'started': '2026-12-05T00:58:00-0500', 'bad_blocks': list(bad),
            'whole': {'data': {'file': 'nand.data', 'bytes': len(chip), 'sha256': sha256(chip)}},
            'partitions': [{'name': 'boot', 'data': {'second_read_same': True}}]} | change
    (directory / 'snapshot.json').write_text(json.dumps(meta))
    return directory


def chip_with(span_blocks):
    """A chip whose flash-root span holds `span_blocks` (one byte a block, repeated), the rest 0x11."""
    span = b''.join(bytes([value]) * ERASE for value in span_blocks)
    return b'\x11' * START + span + b'\x11' * ERASE


def test_a_snapshot_restore_writes_the_span_without_the_blocks_bad_now_and_saves_first(controller, tmp_path, store):
    blocks = [(n % 250) + 1 for n in range(TABLE['ubi'][2] // ERASE)]
    blocks[BAD] = 0xff                                              # bad in the snapshot too: padded
    first = START // ERASE
    made = controller(bad=1)
    made.flash = b'\x77' * len(made.flash)
    before = made.flash
    flashroot.restore(snapshot(tmp_path / 's', chip_with(blocks), bad=[first + BAD]), say=lambda line: None)
    want = b''.join(bytes([value]) * ERASE for n, value in enumerate(blocks) if n != BAD)
    assert made.flash == want
    order = [c.split()[0].rsplit('/', 1)[-1] for c in made.commands if c.startswith('/usr/sbin/') and '--help' not in c
             and '--version' not in c]
    assert order == ['mtdinfo', 'nanddump', 'nanddump', 'flash_erase', 'nandwrite', 'nanddump', 'nanddump']
    saved = next((store / 'flashroot').iterdir())
    assert (saved / 'before.bin').read_bytes() == before
    record = json.loads((saved / 'result.json').read_text())
    assert record['passed'] and record['bad_then'] == [BAD] and record['bad_now'] == [BAD]
    flashroot.restore(saved, say=lambda line: None)                 # and its own save is a way back
    assert made.flash == before


@pytest.mark.parametrize('answers', [True, False], ids=['one command fails', 'nothing answers after it'])
def test_a_snapshot_restore_that_fails_at_any_step_after_its_save_is_undone_byte_for_byte(controller, tmp_path, store, monkeypatch, answers):
    source = snapshot(tmp_path / 's', chip_with([(n % 250) + 1 for n in range(TABLE['ubi'][2] // ERASE)]))
    monkeypatch.setattr(unit, 'run', unit.run)
    steps = steps_after_the_save(controller, lambda: flashroot.restore(source, say=lambda line: None))
    assert len(steps) >= 4
    for at in steps:
        made = controller()
        before = bytes(made.flash)
        monkeypatch.setattr(unit, 'run', cut(made, at, answers))
        with pytest.raises(Refused) as failed:
            flashroot.restore(source, say=lambda line: None)
        saved = max((store / 'flashroot').iterdir(), key=lambda path: path.stat().st_ctime_ns)
        assert f'xs flashroot restore {saved}' in str(failed.value), at
        monkeypatch.setattr(unit, 'run', made.run)
        flashroot.restore(saved, say=lambda line: None)
        assert made.flash == before, f'after command {at}'


def test_a_journal_that_cannot_be_written_does_not_hide_the_failure(controller, tmp_path, store, monkeypatch):
    controller(layout=True, corrupt=True)
    record = flashroot.journal.record

    def full(verb, **fields):
        if 'FAILED' in verb:
            raise OSError(28, 'No space left on device')
        return record(verb, **fields)
    monkeypatch.setattr(flashroot.journal, 'record', full)
    with pytest.raises(Refused, match='does NOT read back.*xs flashroot restore'):
        flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)


def test_a_snapshot_restore_plan_writes_nothing(controller, tmp_path, store):
    made = controller(bad=1)
    blocks = [5] * (TABLE['ubi'][2] // ERASE)
    blocks[BAD] = 0xff                                              # gone bad since, but held nothing then
    review = flashroot.restore(snapshot(tmp_path / 's', chip_with(blocks)), plan=True)
    assert review['kind'] == 'snapshot' and review['bad_now'] == [BAD] and review['bad_then'] == []
    assert review['written_bytes'] == TABLE['ubi'][2] - ERASE
    assert not any(c.startswith(('/usr/sbin/flash_erase -q', '/usr/sbin/nandwrite -p', '/usr/sbin/nanddump --bb')) for c in made.commands)
    assert not (store / 'flashroot').exists() or not any((store / 'flashroot').iterdir())


def test_a_snapshot_restore_refuses_a_block_gone_bad_that_held_data(controller, tmp_path, store):
    made = controller(bad=1)
    with pytest.raises(Refused, match=rf'blocks \[{BAD}\] of /dev/mtd5 have gone bad since the snapshot'):
        flashroot.restore(snapshot(tmp_path / 's', chip_with([5] * (TABLE['ubi'][2] // ERASE))), say=lambda line: None)
    assert not any(c.startswith(('/usr/sbin/flash_erase -q', '/usr/sbin/nandwrite -p')) for c in made.commands)


def test_a_snapshot_restore_refuses_a_snapshot_not_as_recorded(controller, tmp_path, store):
    controller(bad=0)
    directory = snapshot(tmp_path / 's', chip_with([5] * (TABLE['ubi'][2] // ERASE)))
    (directory / 'nand.data').write_bytes(chip_with([6] * (TABLE['ubi'][2] // ERASE)))
    with pytest.raises(Refused, match='is not the data its snapshot names'):
        flashroot.restore(directory, say=lambda line: None)
    unsteady = snapshot(tmp_path / 'u', chip_with([5] * (TABLE['ubi'][2] // ERASE)),
                        partitions=[{'name': 'gui', 'data': {'second_read_same': False}}])
    with pytest.raises(Refused, match='two reads differed'):
        flashroot.restore(unsteady, say=lambda line: None)


@pytest.mark.parametrize('change, why', [
    (dict(image=ubifs()[:20]), 'too short an image to be UBIFS'),
    (dict(image=b'\0' + ubifs()[1:]), 'not a UBIFS image'),
    (dict(image=ubifs()[:20] + b'\0' + ubifs()[21:]), 'not a UBIFS image'),
    (dict(layout=LAYOUT | {'volumes': []}), 'volumes are not sized'),
    (dict(layout=LAYOUT | {'volumes': [LAYOUT['volumes'][0], {'name': 'config', 'bytes': None}, LAYOUT['volumes'][2]]}), 'volumes are not sized'),
    (dict(layout=LAYOUT | {'volumes': [{'name': 'system', 'bytes': 4095}, *LAYOUT['volumes'][1:]]}), 'does not fit the system volume'),
    (dict(layout=LAYOUT | {'volume': 'root'}), 'does not fit the root volume'),
])
def test_a_system_volume_whose_image_or_layout_cannot_be_written_is_refused(tmp_path, change, why):
    with pytest.raises(Refused, match=why):
        flashroot.system_volume(volume(tmp_path / 'v', **change))


def test_install_writes_nothing_when_a_read_of_the_partition_is_short(controller, tmp_path, store, monkeypatch):
    made = controller()
    says(monkeypatch, made, '/usr/sbin/nanddump --bb=skipbad -q', lambda data: data[:-2048])
    with pytest.raises(Refused, match='not its .* bytes of good blocks'):
        flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)
    assert no_write(made)


def test_an_install_whose_volumes_come_back_by_another_name_is_refused(controller, tmp_path, store, monkeypatch):
    made = controller()
    says(monkeypatch, made, 'cat /sys/class/ubi/ubi0_1/name', lambda _: b'other')
    with pytest.raises(Refused, match="the volumes read back as .*'other'.*xs flashroot restore"):
        flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)


def test_an_install_whose_volumes_come_back_smaller_is_refused(controller, tmp_path, store):
    made = controller()
    made.sizes[1] = CONFIG - 1
    with pytest.raises(Refused, match=f'the config volume is {CONFIG - 1} bytes, less than {CONFIG}.*xs flashroot restore'):
        flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)


@pytest.mark.parametrize('start, answer, why', [
    ('cat /sys/class/ubi/ubi0_1/name', lambda _: b'other', 'the attached volumes are .*other'),
    ('cat /sys/class/ubi/ubi0_0/upd_marker', lambda _: b'1', 'holds an interrupted update'),
])
def test_update_writes_nothing_to_other_volumes_than_the_layouts_or_over_a_cut_update(controller, tmp_path, store, monkeypatch, start, answer, why):
    made = controller(layout=True)
    says(monkeypatch, made, start, answer)
    with pytest.raises(Refused, match=why):
        flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)
    assert no_write(made) and not made.up


def test_update_writes_nothing_when_two_reads_of_the_volume_differ(controller, tmp_path, store, monkeypatch):
    made, reads = controller(layout=True), []

    def unsteady(data):
        reads.append(1)
        return data if len(reads) == 1 else b'\x00' + data[1:]
    says(monkeypatch, made, 'cat /dev/ubi0_0', unsteady)
    with pytest.raises(Refused, match='two reads of /dev/ubi0_0 differ'):
        flashroot.update(volume(tmp_path / 'v'), say=lambda line: None)
    assert no_write(made) and not made.up


# What the running kernel may say of the partition that no way back is written over: (the stand-in's options, the
# refusal of a save's restore, that of a snapshot's, which takes the span by offset and so the place as it is)
ELSEWHERE = {
    'not recovery': (dict(recovery=False), 'runs from the recovery image', 'runs from the recovery image'),
    'no partition': (dict(table={'boot': (0, 0, 2 * ERASE)}), 'no partition named ubi', 'no partition named ubi'),
    'read-only': (dict(writable=False), 'not the writable partition', 'read-only'),
    'moved': (dict(table=TABLE | {'ubi': (5, START + ERASE, TABLE['ubi'][2])}), 'not the writable partition', None),
    'shorter': (dict(table=TABLE | {'ubi': (5, START, TABLE['ubi'][2] - ERASE)}), 'not the writable partition', None),
}


@pytest.mark.parametrize('case', ELSEWHERE)
def test_no_save_is_put_back_without_recovery_and_the_writable_partition_it_came_from(controller, tmp_path, store, case):
    options, why, _ = ELSEWHERE[case]
    saved = saved_install(controller, tmp_path, bad=0)
    made = controller(**options)
    with pytest.raises(Refused, match=why):
        flashroot.restore(saved, say=lambda line: None)
    assert no_write(made)


def test_no_save_is_put_back_in_blocks_of_another_size(controller, tmp_path, store):
    saved = saved_install(controller, tmp_path, bad=0)
    record = json.loads((saved / 'result.json').read_text())
    (saved / 'result.json').write_text(json.dumps(record | {'erase': 2 * ERASE}))
    made = controller()
    with pytest.raises(Refused, match='not the writable partition'):
        flashroot.restore(saved, say=lambda line: None)
    assert no_write(made)


@pytest.mark.parametrize('case', [case for case in ELSEWHERE if ELSEWHERE[case][2]])
def test_no_snapshot_is_put_back_without_recovery_and_a_writable_partition(controller, tmp_path, store, case):
    options, _, why = ELSEWHERE[case]
    made = controller(**options)
    with pytest.raises(Refused, match=why):
        flashroot.restore(snapshot(tmp_path / 's', chip_with([5] * (TABLE['ubi'][2] // ERASE))), say=lambda line: None)
    assert no_write(made)


def test_a_run_that_kept_no_save_has_none_to_put_back(controller, tmp_path, store):
    made = controller(unsteady=True)                     # refused at the save
    with pytest.raises(Refused, match='differ'):
        flashroot.install(volume(tmp_path / 'v'), say=lambda line: None)
    with pytest.raises(Refused, match='holds no save'):
        flashroot.restore(next((store / 'flashroot').iterdir()), say=lambda line: None)
    assert no_write(made)


def test_a_restore_whose_raw_read_is_not_whole_pages_is_refused(controller, tmp_path, store, monkeypatch):
    saved = saved_install(controller, tmp_path)
    says(monkeypatch, controller(bad=1), '/usr/sbin/nanddump -n -o', lambda raw: raw[:-1])
    with pytest.raises(Refused, match='not whole pages'):
        flashroot.restore(saved, say=lambda line: None)


def test_a_snapshot_restore_needs_the_kernels_count_of_bad_blocks(controller, tmp_path, store, monkeypatch):
    source = snapshot(tmp_path / 's', chip_with([5] * (TABLE['ubi'][2] // ERASE)))
    made = controller(bad=1)
    says(monkeypatch, made, '/usr/sbin/mtdinfo -M', lambda text: text.replace(b'BAD', b'   '))
    with pytest.raises(Refused, match='mtdinfo marks 0 bad blocks in /dev/mtd5; the kernel counts 1'):
        flashroot.restore(source, say=lambda line: None)
    assert no_write(made)


def test_a_snapshot_that_ends_before_the_partition_does_is_refused(controller, tmp_path, store):
    made = controller()
    with pytest.raises(Refused, match='ends before ubi does'):
        flashroot.restore(snapshot(tmp_path / 'short', chip_with([5] * (TABLE['ubi'][2] // ERASE))[:END - ERASE]), say=lambda line: None)
    assert no_write(made)
