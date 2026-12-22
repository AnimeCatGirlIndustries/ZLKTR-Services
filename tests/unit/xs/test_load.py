# SPDX-License-Identifier: MIT
"""The command line a kexec load starts an image with, and the connection it uses."""
from types import SimpleNamespace

import pytest

from zlktr_services.delivery import kexec


def test_nothing_of_the_running_line_crosses_and_only_the_source_is_added():
    own = ['console=ttymxc0,115200', 'recovery', 'rdinit=/init', 'zlktr.image=new']
    assert kexec.command_line(own).split() == own + ['zlktr.source=kexec']
    assert kexec.command_line(own + ['zlktr.source=tftp']).split() == own + ['zlktr.source=kexec']


NODE = '/soc/bus@2100000/ethernet@2188000'


@pytest.mark.parametrize('held, ethaddr, told', [
    (bytes.fromhex('02aabb000001'), '02:00:00:00:00:09', bytes.fromhex('02aabb000001')),   # the running tree's
    (bytes(6), '02:00:00:00:00:09', bytes.fromhex('020000000009')),                      # none there: the environment's
    (b'', '02:00:00:00:00:09', bytes.fromhex('020000000009')),
    (b'', '', None),
    (bytes.fromhex('010000000001'), '01:00:00:00:00:01', None),                          # a group address is no unit's
])
def test_the_address_is_the_running_trees_else_the_environments(monkeypatch, held, ethaddr, told):
    from zlktr_services import unit
    from zlktr_services.delivery import bootenv
    answers = {'cat /proc/device-tree/aliases/ethernet0 2>/dev/null || true': NODE.encode() + b'\0',
               f'cat /proc/device-tree{NODE}/local-mac-address 2>/dev/null || true': held}
    monkeypatch.setattr(unit, 'run', lambda command, **options: answers[command])
    monkeypatch.setattr(bootenv, 'read', lambda: bootenv.encode({'ethaddr': ethaddr} if ethaddr else {'serial_num': 'X'}))
    assert kexec.address() == told


def test_the_address_goes_into_the_tree_at_the_alias_node(tmp_path):
    import subprocess

    from zlktr_services.image import fdt
    source = tmp_path / 't.dts'
    source.write_text('/dts-v1/;\n/ { aliases { ethernet0 = "/soc/ethernet@2188000"; }; soc { ethernet@2188000 { }; }; };\n')
    subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb', '-o', str(tmp_path / 't.dtb'), str(source)], check=True, capture_output=True)
    tree = (tmp_path / 't.dtb').read_bytes()
    given = kexec.with_address(tree, bytes.fromhex('02aabb000001'))
    assert fdt.Tree(given).get('/soc/ethernet@2188000', 'local-mac-address') == bytes.fromhex('02aabb000001')
    assert kexec.with_address(tree, None) == tree


def test_one_shared_connection_per_run_and_a_fresh_one_after_kexec(monkeypatch):
    from zlktr_services import unit
    monkeypatch.delenv(unit.SSH_VARIABLE, raising=False)
    asked = []
    monkeypatch.setattr(unit, '_ask', lambda: asked.append(1) or '192.0.2.2')
    monkeypatch.setattr(unit, '_known', {})
    shared = unit.ssh()
    assert 'ControlMaster=auto' in shared and any(o.startswith('ControlPath=/tmp/xs-ssh-') for o in shared)
    unit.ssh()
    assert len(asked) == 1                      # the address is asked once, then reused
    fresh = unit.ssh(fresh=True)
    assert 'ControlMaster=no' in fresh and 'ControlPath=none' in fresh and len(asked) == 2


@pytest.mark.parametrize('target, profile, device, admitted', [
    ('hardware', 'utility', 'hardware', True), ('emulator', 'utility', 'emulator', True),
    ('hardware', 'utility', 'emulator', False), ('emulator', 'recovery', 'hardware', False),
    ('hardware', 'stock', 'hardware', True), ('hardware', 'stock', 'emulator', True)])    # stock: the one hardware form
def test_an_image_runs_on_the_device_it_was_built_for_and_a_stock_image_on_either(target, profile, device, admitted):
    assert kexec.fits(SimpleNamespace(target=target, profile=profile), device) == admitted


def test_only_what_a_device_holds_is_storage(monkeypatch):
    from zlktr_services import unit
    table = '\n'.join([
        'rootfs / rootfs rw 0 0', 'proc /proc proc rw 0 0', 'sysfs /sys sysfs rw 0 0', 'tmpfs /tmp tmpfs rw 0 0',
        'pstore /sys/fs/pstore pstore rw 0 0', 'tracefs /sys/kernel/tracing tracefs rw 0 0',
        'debugfs /sys/kernel/debug debugfs rw 0 0', 'configfs /sys/kernel/config configfs rw 0 0',
        'cgroup2 /sys/fs/cgroup cgroup2 rw 0 0', 'devpts /dev/pts devpts rw 0 0', 'none /run tmpfs rw 0 0',
        'ubi0:config /var/lib/config ubifs ro 0 0',                  # read-only UBI: may cross
        'ubi0:data /var/lib/data ubifs rw 0 0', '/dev/sda1 /run/stick/sda1 vfat rw 0 0',
        '/dev/mtdblock3 /mnt jffs2 rw 0 0', '/dev/ubi0_2 /mnt/data ubifs rw 0 0'])
    monkeypatch.setattr(unit, 'text', lambda command, **options: table)
    assert [row[1] for row in kexec.blocking()] == ['/var/lib/data', '/run/stick/sda1', '/mnt', '/mnt/data']
