# SPDX-License-Identifier: MIT
import os
from pathlib import Path
import subprocess

import pytest


@pytest.fixture(scope='module')
def commands(tmp_path_factory):
    commands = tmp_path_factory.mktemp('watchdog-bin')
    for name in ('mount', 'umount', 'mknod', 'watchdog'):
        target = commands / name
        target.write_text(f'#!/bin/sh\necho {name} "$@" >> "$TEST_LOG"\n')
        target.chmod(0o755)
    return commands


@pytest.mark.parametrize('line, fed', [
    # the shim found the watchdog running: after the modern loader, and after a kexec from a kernel that had it open
    ('console=ttymxc0,115200 zlktr.profile=stock rdinit=/init zlktr.image=0123456789ab zlktr.source=tftp zlktr.watchdog=1', True),
    ('console=ttymxc0,115200 zlktr.profile=stock rdinit=/init zlktr.source=kexec fec_mac=02:11:22:33:44:55 zlktr.watchdog=1', True),
    ('zlktr.watchdog=1', True),
    # the shim found it off
    ('console=ttymxc0,115200 zlktr.profile=stock rdinit=/init zlktr.source=kexec fec_mac=02:11:22:33:44:55', False),
    # no word from the shim: the watchdog is off, and opening the device would start it
    ('console=ttymxc0,115200 consoleblank=0 ti_tsc=1 jtag=on isolcpus=3 ip=none rootwait video=mxcfb0', False),
    ('console=ttymxc0,115200 zlktr.watchdog=10', False),
    ('console=ttymxc0,115200 notzlktr.watchdog=1', False),
])
def test_watchdog_is_fed_only_where_the_shim_found_it_running(tmp_path, commands, line, fed):
    log = tmp_path / 'log'
    cmdline = tmp_path / 'cmdline'
    cmdline.write_text(line + '\n')
    source = (Path(__file__).resolve().parents[3] / 'stock/watchdog.sh').read_text()
    for old, new in [('export PATH=/usr/sbin:/usr/bin:/sbin:/bin\n', ''), ('/proc/cmdline', str(cmdline)),
                     ('/dev/watchdog', str(tmp_path / 'watchdog-device'))]:
        assert old in source
        source = source.replace(old, new)
    env = dict(os.environ, TEST_LOG=str(log), PATH=str(commands) + os.pathsep + os.environ['PATH'])
    result = subprocess.run(['sh', '-c', source], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    device = tmp_path / 'watchdog-device'
    expected = ['mount -t proc proc /proc', 'umount /proc']
    if fed:
        expected += [f'mknod {device} c 10 130', f'watchdog -T 60 -t 10 {device}']
    assert log.read_text().splitlines() == expected
