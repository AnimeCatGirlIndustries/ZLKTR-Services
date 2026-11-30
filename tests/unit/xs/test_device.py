# SPDX-License-Identifier: GPL-3.0-only
"""The partitions by label: the running kernel's table, where each starts from its own tree, and an image's tree."""
from conftest import TABLE, mtd_answer, tree
import pytest

from xzii_services import unit
from xzii_services.delivery import device
from xzii_services.util.errors import Refused


def answer(table=TABLE, running_tree=None, **options):
    def run(command, **_):
        if command.startswith('cat /proc/mtd'):
            return mtd_answer(table, **options)
        if command.startswith('cat /sys/firmware/fdt'):
            return running_tree if running_tree is not None else tree(table)
        raise AssertionError(command)
    return run


def test_the_running_table_by_label(monkeypatch):
    monkeypatch.setattr(unit, 'run', answer(bad='2', flags='0x0'))
    env = device.partition('env')
    assert (env.number, env.size, env.erase, env.writable, env.bad, env.offset) == (2, 0x100000, 0x20000, False, 2, None)
    assert env.device == '/dev/mtd2'
    assert device.running(located=True)['ubi'].offset == 0x1900000


def test_the_factory_kernel_says_less(monkeypatch):
    monkeypatch.setattr(unit, 'run', answer(running_tree=b'', flags='-', bad='-'))
    env = device.running(located=True)['env']
    assert (env.writable, env.bad, env.offset) == (None, None, None)
    with pytest.raises(Refused, match='no tree to say where'):
        device.placed(dict(name='env', mtd=2, nand_offset=0x400000, size=0x100000))


def test_a_missing_label_names_what_there_is(monkeypatch):
    monkeypatch.setattr(unit, 'run', answer({'boot': TABLE['boot']}))
    with pytest.raises(Refused, match='no partition named ubi: the kernel it runs has boot'):
        device.partition('ubi')


def test_the_running_tree_and_proc_mtd_must_agree(monkeypatch):
    monkeypatch.setattr(unit, 'run', answer(running_tree=tree(TABLE | {'env': (2, 0x400000, 0x80000)})))
    with pytest.raises(Refused, match='disagree about the size of env'):
        device.running(located=True)


def test_an_image_tree_is_checked_for_the_labels_it_touches(monkeypatch):
    monkeypatch.setattr(unit, 'run', answer())
    device.check(tree(TABLE), ['kernel_b', 'ubi'])
    moved = tree(TABLE | {'bbt': (6, 0xfe00000, 0x200000)})
    device.check(moved, ['kernel_b', 'ubi'])                    # a partition it does not touch may differ
    with pytest.raises(Refused, match='bbt is 0x100000 bytes at 0xff00000 in the running kernel'):
        device.check(moved, ['bbt'])


def test_what_an_image_attaches():
    assert device.attaches(tree(TABLE, 'console=ttymxc0 ubi.mtd=ubi root=ubi0:system')) == {'ubi'}
    assert device.attaches(tree(TABLE, 'console=ttymxc0 recovery')) == set()
    assert device.attaches(tree(TABLE)) == set()
