# SPDX-License-Identifier: MIT
"""xs flashroot against a stand-in recovery controller: the system volume's check, the plan's refusals, the install's
order with its save and read-back, and the way back from a recorded save."""
import json
import struct

from conftest import TABLE, mtd_answer, tree
import pytest

from xzii_services import unit
from xzii_services.delivery import flashroot
from xzii_services.util import store as stores
from xzii_services.util.errors import Refused
from xzii_services.util.hashing import sha256

MiB = 1 << 20
ERASE = 0x20000
START, END = TABLE['ubi'][1], TABLE['ubi'][1] + TABLE['ubi'][2]
LAYOUT = {'page_bytes': 2048, 'erase_block_bytes': ERASE, 'partition': {'name': 'ubi', 'start_bytes': START, 'end_bytes': END},
          'volumes': [{'name': 'system', 'bytes': 64 * MiB}, {'name': 'config', 'bytes': 8 * MiB}, {'name': 'data', 'bytes': None}],
          'volume': 'system'}


def ubifs(size=4096):
    """The start of a UBIFS image: a superblock node first."""
    data = bytearray(size)
    struct.pack_into('<I', data, 0, flashroot.UBIFS_MAGIC)
    data[20] = flashroot.UBIFS_SB_NODE
    return bytes(data)


def volume(directory, image=None, layout=None, limit=64 * MiB - 65536, **change):
    """A system-volume store entry as zlktr-xz publishes it."""
    image = ubifs() if image is None else image
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'system.ubifs').write_bytes(image)
    manifest = dict(image='system.ubifs', sha256=sha256(image), bytes=len(image), limit_bytes=limit, kind='system-volume',
                    layout=layout or LAYOUT) | change
    (directory / 'manifest.json').write_text(json.dumps(manifest))
    return directory


class Controller:
    """Stands for the recovery image behind unit.run: its table and tree, sysfs, mtd-utils on its PATH, RAM scratch."""

    def __init__(self, table=TABLE, writable=True, attached=False, bad=0, corrupt=False, recovery=True, tools=flashroot.TOOLS,
                 unsteady=False):
        self.table, self.writable, self.attached, self.bad, self.corrupt = table, writable, attached, bad, corrupt
        self.recovery, self.tools, self.unsteady, self.dumps = recovery, set(tools), unsteady, 0
        self.files, self.commands, self.volumes = {}, [], []
        self.flash = b'\x5a' * (table['ubi'][2] - bad * ERASE) if 'ubi' in table else b''

    def run(self, command, data=None, timeout=30, check=True, **_):
        self.commands.append(command)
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
            return b'ubi0 ubi_ctrl\n' if self.attached or self.volumes else b'ubi_ctrl\n'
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
        if command.startswith('/usr/sbin/nanddump'):
            self.dumps += 1
            if self.unsteady and self.dumps == 2:                  # a second read that differs from the first
                return b'\x00' + self.flash[1:]
            return self.flash
        if command.startswith('/usr/sbin/ubimkvol'):
            self.volumes.append(words[words.index('-N') + 1])
            return b''
        if command.startswith('cat /sys/class/ubi/ubi0_') and command.endswith('/name'):
            return self.volumes[int(command.split('ubi0_')[1].split('/')[0])].encode()
        if command.startswith('cat /sys/class/ubi/ubi0_') and command.endswith('/data_bytes'):
            return str({0: 64 * MiB, 1: 8 * MiB, 2: 152 * MiB}[int(command.split('ubi0_')[1].split('/')[0])]).encode()
        if command.startswith('head -c'):
            image = next(iter(self.files.values())) + (b'x' if self.corrupt else b'')
            return sha256(image[:int(words[2]) + self.corrupt]).encode() + b'  -'
        if command.startswith('/usr/sbin/nandwrite'):
            assert words[-1] == '-' and data is not None, 'the saved partition is streamed, not staged'
            self.flash = data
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
    (entry / 'system.ubifs').write_bytes(ubifs(8192))
    with pytest.raises(Refused, match='another image than its manifest names'):
        flashroot.system_volume(entry)


def test_the_plan_refuses_a_table_without_the_partition_or_elsewhere(controller, tmp_path):
    controller(table={k: v for k, v in TABLE.items() if k != 'ubi'})
    with pytest.raises(Refused, match='no partition named ubi'):
        flashroot.plan(volume(tmp_path / 'v'))
    controller(table=TABLE | {'ubi': (5, START, 200 * MiB)})
    with pytest.raises(Refused, match='the layout has'):
        flashroot.plan(volume(tmp_path / 'w'))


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
    assert result['passed'] and result['volume_bytes'] == {'system': 64 * MiB, 'config': 8 * MiB, 'data': 152 * MiB}
    order = [c.split()[0].rsplit('/', 1)[-1] for c in made.commands if c.startswith('/usr/sbin/') and '--version' not in c]
    assert order == ['nanddump', 'nanddump', 'ubiformat', 'ubiattach', 'ubimkvol', 'ubimkvol', 'ubimkvol', 'ubiupdatevol', 'ubidetach']
    assert any('--bb=skipbad' in c for c in made.commands if 'nanddump' in c)
    assert made.volumes == ['system', 'config', 'data']
    saved = next((store / 'flashroot').iterdir())
    assert (saved / 'before.bin').stat().st_size == TABLE['ubi'][2] - 2 * ERASE
    assert json.loads((saved / 'result.json').read_text())['passed']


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
    order = [c.split()[0].rsplit('/', 1)[-1] for c in made.commands if c.startswith('/usr/sbin/') and '--version' not in c]
    assert order == ['flash_erase', 'nandwrite', 'nanddump']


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
