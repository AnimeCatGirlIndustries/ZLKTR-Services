# SPDX-License-Identifier: GPL-3.0-only
"""xs flashroot against a stand-in controller: the image's check, the plan's refusals, the install's order with
its save and read-back, and the way back."""
import hashlib
import json
import struct

import pytest

from xzii_services import unit
from xzii_services.delivery import flashroot

MiB = 1 << 20
FAKE_TOOLS = {name: f'tool {name}'.encode() for name in flashroot.TOOLS}


def ubifs(size=4096):
    """The start of a UBIFS image: a superblock node first."""
    data = bytearray(size)
    struct.pack_into('<I', data, 0, flashroot.UBIFS_MAGIC)
    data[20] = flashroot.UBIFS_SB_NODE
    return bytes(data)


class Controller:
    """Stands for the controller behind unit.run: /proc/mtd, sysfs, RAM scratch, and the commands the layout uses."""

    def __init__(self, table=True, size=flashroot.SIZE, writable=True, attached=False, bad=0, corrupt=False):
        self.table, self.size, self.writable, self.attached, self.bad, self.corrupt = table, size, writable, attached, bad, corrupt
        self.files, self.commands, self.volumes, self.flash = {}, [], [], b'\x5a' * (flashroot.SIZE - bad * flashroot.ERASE)

    def run(self, command, data=None, timeout=30, check=True, **_):
        self.commands.append(command)
        if command == 'cat /proc/mtd':
            rows = 'mtd4: 00a00000 00020000 "kernel_b"\n' + (f'mtd5: {self.size:08x} 00020000 "ubi"\n' if self.table else '')
            return rows.encode()
        if command.startswith('cat /sys/class/mtd/mtd5/flags'):
            return b'0x400' if self.writable else b'0x0'
        if command.startswith('cat /sys/class/mtd/mtd5/bad_blocks'):
            return str(self.bad).encode()
        if command.startswith('ls /sys/class/ubi'):
            return b'ubi0 ubi_ctrl\n' if self.attached or self.volumes else b'ubi_ctrl\n'
        if command.startswith('cat /sys/class/ubi/ubi0/mtd_num'):
            return b'5'
        if command.startswith('test -d /sys/class/ubi') or command.startswith(f'test -e {flashroot.MUSL}'):
            return b'yes'
        if command.startswith('awk'):
            return b'tmpfs'
        if command.startswith('df -k'):
            return b'500000'
        if command.startswith('cat > '):
            self.files[command.split('/')[-1]] = data
            return b''
        if command.startswith('sha256sum '):
            return hashlib.sha256(self.files[command.split('/')[-1]]).hexdigest().encode() + b'  x'
        if command.startswith(flashroot.STAGE + '/nanddump'):
            return self.flash
        if command.startswith(flashroot.STAGE + '/ubimkvol'):
            self.volumes.append(command.split(' -N ')[1].split()[0])
            return b''
        if command.startswith('cat /sys/class/ubi/ubi0_') and command.endswith('/name'):
            return self.volumes[int(command.split('ubi0_')[1].split('/')[0])].encode()
        if command.startswith('cat /sys/class/ubi/ubi0_') and command.endswith('/data_bytes'):
            return str({0: 64 * MiB, 1: 8 * MiB, 2: 152 * MiB}[int(command.split('ubi0_')[1].split('/')[0])]).encode()
        if command.startswith('head -c'):
            image = self.files['system.img'] + (b'x' if self.corrupt else b'')
            return hashlib.sha256(image[:int(command.split()[2]) + self.corrupt]).hexdigest().encode() + b'  -'
        if command.startswith(flashroot.STAGE + '/nandwrite'):
            assert command.endswith(' -') and data is not None, 'the saved partition is streamed, not staged'
            self.flash = data
            return b''
        return b''


@pytest.fixture
def controller(monkeypatch):
    def make(**options):
        made = Controller(**options)
        monkeypatch.setattr(unit, 'run', made.run)
        monkeypatch.setattr(flashroot, 'tools', lambda: dict(FAKE_TOOLS))
        return made
    return make


def test_the_image_must_be_ubifs_and_fit_the_system_volume(tmp_path):
    good = tmp_path / 'system.img'
    good.write_bytes(ubifs())
    assert flashroot.check_image(good)[1] == hashlib.sha256(ubifs()).hexdigest()
    other = tmp_path / 'other.img'
    other.write_bytes(b'\0' * 4096)
    with pytest.raises(flashroot.Refused, match='not a UBIFS image'):
        flashroot.check_image(other)
    big = tmp_path / 'big.img'
    big.write_bytes(ubifs(64 * MiB + 1))
    with pytest.raises(flashroot.Refused, match='more than'):
        flashroot.check_image(big)


def test_the_plan_refuses_the_old_table(controller):
    controller(table=False)
    with pytest.raises(flashroot.Refused, match='no partition named ubi'):
        flashroot.plan()


@pytest.mark.parametrize('options, why', [
    (dict(attached=True), 'UBI is attached'),
    (dict(writable=False), 'read-only'),
    (dict(size=200 * MiB), 'not the design'),
])
def test_the_plan_says_what_blocks_it(controller, options, why):
    made = controller(**options)
    review = flashroot.plan()
    assert not review['ready'] and any(why in b for b in review['blockers'])
    assert not any(word in c for c in made.commands for word in ('ubiformat', 'ubiattach', 'nandwrite', 'flash_erase'))


def test_install_saves_first_then_lays_out_and_reads_back(controller, tmp_path, store):
    made = controller(bad=2)
    image = tmp_path / 'system.img'
    image.write_bytes(ubifs())
    said = []
    result = flashroot.install(image, say=said.append)
    assert result['passed'] and result['volumes'] == {'system': 64 * MiB, 'config': 8 * MiB, 'data': 152 * MiB}
    order = [c.split()[0].rsplit('/', 1)[-1] for c in made.commands if flashroot.STAGE + '/' in c.split()[0]]
    assert order == ['nanddump', 'ubiformat', 'ubiattach', 'ubimkvol', 'ubimkvol', 'ubimkvol', 'ubiupdatevol', 'ubidetach']
    assert any('--bb=skipbad' in c for c in made.commands if 'nanddump' in c)
    assert made.volumes == ['system', 'config', 'data']
    saved = next((store / 'flashroot').iterdir())
    assert (saved / 'before.bin').stat().st_size == flashroot.SIZE - 2 * flashroot.ERASE
    assert json.loads((saved / 'result.json').read_text())['passed']


def test_a_read_back_that_differs_stops_and_names_the_way_back(controller, tmp_path, store):
    controller(corrupt=True)
    image = tmp_path / 'system.img'
    image.write_bytes(ubifs())
    with pytest.raises(flashroot.Refused, match='does NOT read back') as stopped:
        flashroot.install(image, say=lambda line: None)
    assert 'xs flashroot restore' in str(stopped.value)
    saved = next((store / 'flashroot').iterdir())
    assert 'error' in json.loads((saved / 'result.json').read_text())


def test_restore_writes_the_saved_partition_back(controller, tmp_path):
    made = controller(bad=1)
    before = tmp_path / 'before.bin'
    before.write_bytes(b'\x33' * (flashroot.SIZE - flashroot.ERASE))
    flashroot.restore(before, say=lambda line: None)
    order = [c.split()[0].rsplit('/', 1)[-1] for c in made.commands if flashroot.STAGE + '/' in c.split()[0]]
    assert order == ['flash_erase', 'nandwrite', 'nanddump']


def test_restore_refuses_when_the_bad_blocks_changed(controller, tmp_path):
    made = controller(bad=3)
    before = tmp_path / 'before.bin'
    before.write_bytes(b'\x33' * (flashroot.SIZE - flashroot.ERASE))
    with pytest.raises(flashroot.Refused, match='bad blocks have changed'):
        flashroot.restore(before, say=lambda line: None)
    assert not any('flash_erase' in c or 'nandwrite' in c for c in made.commands)
