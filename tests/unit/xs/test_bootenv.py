# SPDX-License-Identifier: GPL-3.0-only
"""The boot loader's settings: the block's form, what netboot and stock make of an environment, and the write's steps."""
import hashlib
import re

import pytest

from xzii_services import unit
from xzii_services.delivery import bootenv

FACTORY = {'bootdelay': '0', 'bootcmd': 'run bootcmd_nand', 'bootcmd_nand': 'run bootargs_base bootargs_nand; bootm',
           'bootargs_base': 'setenv bootargs console=ttymxc0,115200 fec_mac=${ethaddr}', 'loadaddr': '0x10800000',
           'ethaddr': '02:00:00:00:00:01', 'serverip': '192.0.2.9', 'serial_num': 'TEST0001', 'ubifs_formatted': 'true'}
# settings changed by hand: another boot command
EARLIER = FACTORY | {'bootcmd': 'run bootcmd_net'}


def test_a_block_round_trips_and_is_checked():
    block = bootenv.encode(FACTORY)
    assert len(block) == bootenv.SIZE and bootenv.decode(block) == FACTORY and list(bootenv.decode(block)) == list(FACTORY)
    with pytest.raises(ValueError, match='checksum'):
        bootenv.decode(block[:100] + b'X' + block[101:])
    with pytest.raises(ValueError):
        bootenv.decode(block[:-1])
    with pytest.raises(ValueError):
        bootenv.encode({'bad name': 'x'})
    with pytest.raises(ValueError, match='does not fit'):
        bootenv.encode({'big': 'x' * bootenv.SIZE})


def test_netboot_is_the_factory_settings_plus_ours_and_holds_no_address():
    made = bootenv.netboot(EARLIER)
    ours = {name: value for name, value, _ in bootenv.NETBOOT}
    assert made == FACTORY | ours
    # nothing of ours names an address or a file: the network's answer does
    assert not any(re.search(r'(\d{1,3}\.){3}\d{1,3}|\.img', value) for value in ours.values())
    # every variable a step reads exists, and every step `run` names exists
    for value in ours.values():
        for name in re.findall(r'\$\{(\w+)\}', value):
            assert name in made or name == 'bootargs', name
    for name in made['netboot'].split()[1:]:
        assert name in made
    assert made['bootcmd'].endswith('; run bootcmd_nand')
    # from the factory's own environment it is the same, and making it twice changes nothing
    assert bootenv.netboot(FACTORY) == made and bootenv.netboot(made) == made


def test_stock_takes_everything_of_ours_out():
    assert bootenv.stock(EARLIER) == FACTORY
    assert bootenv.stock(bootenv.netboot(EARLIER)) == FACTORY
    with pytest.raises(bootenv.Refused):
        bootenv.stock({'bootcmd': 'x'})
    with pytest.raises(bootenv.Refused, match='ethaddr'):
        bootenv.netboot({k: v for k, v in FACTORY.items() if k != 'ethaddr'})


def test_the_trial_reverts_itself_before_it_tries():
    made = bootenv.trial(EARLIER)
    assert made['bootcmd'] == 'run netboot_trial'
    steps = [step.strip() for step in made['netboot_trial'].split(';')]
    # the factory boot command is put back and saved before the network is touched, and is what follows a failure
    assert steps == ['setenv bootcmd run bootcmd_nand', 'saveenv', 'run netboot', 'run bootcmd_nand']
    assert {k: v for k, v in made.items() if k not in ('bootcmd', 'netboot_trial')} == {k: v for k, v in bootenv.netboot(EARLIER).items() if k != 'bootcmd'}
    # what the boot loader leaves after the trial; netboot from there is the permanent setting
    spent = made | {'bootcmd': 'run bootcmd_nand'}
    assert bootenv.state(spent) == 'trial spent'
    assert 'netboot_trial' not in bootenv.netboot(spent) and bootenv.stock(spent) == FACTORY


def test_state_names_what_an_environment_is():
    assert bootenv.state(FACTORY) == 'stock'
    assert bootenv.state(bootenv.netboot(FACTORY)) == 'netboot'
    assert bootenv.state(bootenv.trial(FACTORY)) == 'trial'
    assert bootenv.state(EARLIER) == 'other'
    assert bootenv.state(bootenv.netboot(FACTORY) | {'netretry': 'yes'}) == 'other'


def test_changes_lists_what_goes_what_comes_and_what_differs():
    lines = bootenv.changes(EARLIER, bootenv.netboot(EARLIER))
    assert ('+', 'netboot_fetch', 'dhcp ${loadaddr}') in lines and not any(sign == '-' for sign, _, _ in lines)
    assert ('~', 'bootcmd', 'run netboot; run bootcmd_nand') in lines
    assert not any(name == 'bootdelay' for _, name, _ in lines)


class Controller:
    """Stands for the controller behind unit.run: an env partition, RAM scratch, and the commands the write uses.
    `factory`: the factory's system: its own flash_erase, md5sum but no sha256sum, no sysfs bad_blocks or flags."""

    def __init__(self, block, corrupt=False, writable=True, factory=False):
        self.flash, self.files, self.commands, self.corrupt, self.writable = bytearray(block), {}, [], corrupt, writable
        self.factory = factory

    def run(self, command, data=None, timeout=30, check=True):
        self.commands.append(command.split()[0] if not command.startswith('cat >') else 'upload')
        if command == 'cat /proc/mtd':
            return b'dev:    size   erasesize  name\nmtd2: 00100000 00020000 "env"\n'
        if command.startswith('command -v '):
            tool = command.split()[2]
            present = {'flash_erase', 'md5sum'} if self.factory else {'sha256sum'}
            return (b'/usr/bin/' + tool.encode() + b'\n') if tool in present else b''
        if command.startswith('cat /sys/class/mtd/mtd2/'):
            if self.factory:
                return b''
            return {'bad_blocks': b'0', 'flags': b'0x400' if self.writable else b'0x0'}[command.split()[1].rsplit('/', 1)[1]]
        if command.startswith('nanddump'):
            return bytes(self.flash)
        if command.startswith('awk'):
            return b'tmpfs\n'
        if command.startswith('cat > /tmp/'):
            self.files[command.split('/tmp/')[1]] = data
            return b''
        if command.startswith('sha256sum /tmp/'):
            return bootenv.sha256(self.files[command.split('/tmp/')[1]]).encode() + b'  x\n'
        if command.startswith('md5sum /tmp/'):
            return hashlib.md5(self.files[command.split('/tmp/')[1]]).hexdigest().encode() + b'  x\n'
        if command.startswith(('/tmp/xs-flash_erase', '/usr/bin/flash_erase')):
            assert command.split()[-3:] == ['/dev/mtd2', '0', '1']
            self.flash[:] = b'\xff' * bootenv.SIZE
            return b''
        if command.startswith('nandwrite'):
            assert bytes(self.flash) == b'\xff' * bootenv.SIZE, 'written without an erase'
            self.flash[:] = self.files['xs-env.bin']
            if self.corrupt:
                self.flash[9] ^= 1
            return b''
        return b''


@pytest.fixture
def controller(monkeypatch):
    def make(values, **options):
        made = Controller(bootenv.encode(values), **options)
        monkeypatch.setattr(unit, 'run', made.run)
        monkeypatch.setattr(bootenv, 'flash_erase', lambda: b'the erase tool')
        return made
    return make


def test_write_saves_erases_writes_and_reads_back(controller, store):
    unit_ = controller(EARLIER)
    new = bootenv.encode(bootenv.netboot(EARLIER))
    said = []
    kept = bootenv.write(new, say=said.append)
    assert bytes(unit_.flash) == new and kept.read_bytes() == bootenv.encode(EARLIER)
    assert [line[:2] for line in said] == ['1.', '2.', '3.', '4.', '5.']
    order = [c for c in unit_.commands if c in ('upload', '/tmp/xs-flash_erase', 'nandwrite')]
    assert order == ['upload', 'upload', '/tmp/xs-flash_erase', 'nandwrite']
    # the way out: the saved block written back gives the environment as it was
    bootenv.write(kept.read_bytes(), say=said.append)
    assert bootenv.decode(bytes(unit_.flash)) == EARLIER


def test_writing_what_is_already_there_touches_nothing(controller):
    unit_ = controller(bootenv.netboot(FACTORY))
    bootenv.write(bootenv.encode(bootenv.netboot(FACTORY)), say=lambda text: None)
    assert '/tmp/xs-flash_erase' not in unit_.commands and 'nandwrite' not in unit_.commands


def test_a_read_back_that_differs_stops_with_the_saved_block_named(controller):
    controller(EARLIER, corrupt=True)
    with pytest.raises(bootenv.Refused, match='Do not power the controller off') as stopped:
        bootenv.write(bootenv.encode(bootenv.netboot(EARLIER)), say=lambda text: None)
    assert 'xs bootenv write --file' in str(stopped.value)


def test_a_kernel_that_keeps_the_partition_read_only_is_refused_before_anything_is_saved_or_sent(controller, store):
    unit_ = controller(EARLIER, writable=False)
    with pytest.raises(bootenv.Refused, match='read-only'):
        bootenv.write(bootenv.encode(bootenv.netboot(EARLIER)), say=lambda text: None)
    assert 'upload' not in unit_.commands and not (store / 'bootenv').exists()
    # reading is still possible
    assert bootenv.decode(bootenv.read()) == EARLIER


def test_a_partition_with_a_bad_block_or_no_nand_is_refused(monkeypatch):
    monkeypatch.setattr(unit, 'run', lambda command, **options: b'dev: size erasesize name\n')
    with pytest.raises(bootenv.Refused, match='no partition named env'):
        bootenv.device()
    monkeypatch.setattr(unit, 'run', lambda command, **options: b'mtd2: 00100000 00020000 "env"\n' if 'proc' in command else
                        (b'131072' if 'erasesize' in command else b'1'))
    with pytest.raises(bootenv.Refused, match='bad block'):
        bootenv.device()


def test_the_factory_system_writes_with_its_own_tools(controller, store):
    unit_ = controller(EARLIER, factory=True)
    new = bootenv.encode(bootenv.netboot(EARLIER))
    said = []
    bootenv.write(new, say=said.append)
    assert bytes(unit_.flash) == new and '/usr/bin/flash_erase' in said[1]
    order = [c for c in unit_.commands if c in ('upload', '/tmp/xs-flash_erase', '/usr/bin/flash_erase', 'nandwrite', 'md5sum', 'sha256sum')]
    assert order == ['upload', 'md5sum', '/usr/bin/flash_erase', 'nandwrite']


def test_a_write_never_drops_what_a_wipe_cannot_bring_back(controller, store):
    unit_ = controller(EARLIER)
    without = {name: value for name, value in bootenv.netboot(EARLIER).items() if name != 'ubifs_formatted'}
    with pytest.raises(bootenv.Refused, match='ubifs_formatted.*formats its settings'):
        bootenv.write(bootenv.encode(without), say=lambda line: None)
    assert bootenv.decode(bytes(unit_.flash)) == EARLIER
    other = bootenv.netboot(EARLIER) | {'serial_num': 'ANOTHER'}
    with pytest.raises(bootenv.Refused, match='serial_num'):
        bootenv.write(bootenv.encode(other), say=lambda line: None)
    bootenv.write(bootenv.encode(bootenv.netboot(EARLIER)), say=lambda line: None)      # keeps them all
    assert bootenv.decode(bytes(unit_.flash))['ubifs_formatted'] == 'true'


def test_a_lost_environment_can_be_written_back(controller, store):
    unit_ = controller(EARLIER)
    unit_.flash[:4] = b'\0\0\0\0'                 # the checksum no longer matches: lost
    said = []
    bootenv.write(bootenv.encode(EARLIER), say=said.append)
    assert bootenv.decode(bytes(unit_.flash)) == EARLIER and any('does not decode' in line for line in said)
