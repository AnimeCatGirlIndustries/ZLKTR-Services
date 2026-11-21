# SPDX-License-Identifier: GPL-3.0-only
import os
from pathlib import Path
import shlex
import subprocess
import time

import pytest


def wait_for(path):
    deadline = time.monotonic() + 5
    while not path.exists():
        if time.monotonic() > deadline:
            raise AssertionError(f'timed out waiting for {path}')
        time.sleep(0.01)


@pytest.mark.parametrize('first', ['application', 'capture'])
def test_ssh_waits_for_both_application_script_and_capture(tmp_path, first):
    """Exercise both completion orders; releasing just one must not enable SSH."""
    run = tmp_path / 'run'
    run.mkdir()
    (run / 'trace-ready').touch()
    trace = tmp_path / 'tracing'
    trace.mkdir()
    (trace / 'trace').write_text('early trace')
    cpu = trace / 'per_cpu/cpu0'
    cpu.mkdir(parents=True)
    (cpu / 'stats').write_text('overrun: 0')
    cmdline = tmp_path / 'cmdline'
    cmdline.write_text('xzii.source=tftp')
    commands = tmp_path / 'bin'
    commands.mkdir()

    def script(name, text):
        target = commands / name
        target.write_text('#!/bin/sh\nset -eu\n' + text)
        target.chmod(0o755)
        return target

    for name, label in [('apl_start', 'application'), ('sleep', 'capture')]:
        script(name, f'touch {shlex.quote(str(tmp_path / (label + ".waiting")))}\n'
                     f'while [ ! -e {shlex.quote(str(tmp_path / (label + ".release")))} ]; do /bin/sleep 0.01; done\n')
    script('dmesg', "printf 'kernel log\\n'\n")
    script('observe-ssh', f'test -f {shlex.quote(str(run / "startup-complete"))}\n'
                          f'test -f {shlex.quote(str(run / "frozen"))}\n'
                          f'touch {shlex.quote(str(run / "ssh-started"))}\n')
    source = (Path(__file__).resolve().parents[3] / 'stock/start.sh').read_text()
    for old, new in [('/run/observe', run), ('/sys/kernel/debug/tracing', trace),
                     ('/sys/kernel/debug/usb', tmp_path / 'absent-usb'),
                     ('/proc/cmdline', cmdline), ('/root/pdj/apl_start', commands / 'apl_start'),
                     ('/usr/sbin/observe-ssh', commands / 'observe-ssh')]:
        source = source.replace(old, str(new))
    launcher = tmp_path / 'start.sh'
    launcher.write_text(source)
    env = dict(os.environ, PATH=str(commands) + os.pathsep + os.environ['PATH'])
    process = subprocess.Popen(['sh', str(launcher)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for label in ('application', 'capture'):
            wait_for(tmp_path / (label + '.waiting'))
        assert not (run / 'ssh-started').exists()
        (tmp_path / (first + '.release')).touch()
        wait_for(run / ('startup-complete' if first == 'application' else 'frozen'))
        assert not (run / 'ssh-started').exists()
        second = 'capture' if first == 'application' else 'application'
        (tmp_path / (second + '.release')).touch()
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == 0, (stdout, stderr)
        assert (run / 'ssh-started').exists()
    finally:
        for label in ('application', 'capture'):
            (tmp_path / (label + '.release')).touch()
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)


@pytest.mark.parametrize('line, fed', [
    # the shim found the watchdog running: after loader B, and after a kexec from a kernel that had it open
    ('console=ttymxc0,115200 xzii.profile=stock rdinit=/init xzii.image=0123456789ab xzii.source=tftp xzii.watchdog=1', True),
    ('console=ttymxc0,115200 xzii.profile=stock rdinit=/init xzii.source=kexec fec_mac=02:11:22:33:44:55 xzii.watchdog=1', True),
    ('xzii.watchdog=1', True),
    # the shim found it off
    ('console=ttymxc0,115200 xzii.profile=stock rdinit=/init xzii.source=kexec fec_mac=02:11:22:33:44:55', False),
    # stock loader A: no shim. Its netboot line names a source too; the watchdog is off, and opening the device would start it
    ('console=ttymxc0,115200 consoleblank=0 ti_tsc=1 jtag=on isolcpus=3 rdinit=/init ip=none xzii.utility.mac=02:11:22:33:44:55 xzii.source=tftp', False),
    ('console=ttymxc0,115200 consoleblank=0 ti_tsc=1 jtag=on isolcpus=3 ip=none rootwait video=mxcfb0', False),
    ('console=ttymxc0,115200 xzii.watchdog=10', False),
    ('console=ttymxc0,115200 notxzii.watchdog=1', False),
])
def test_watchdog_is_fed_only_where_the_shim_found_it_running(tmp_path, line, fed):
    commands = tmp_path / 'bin'
    commands.mkdir()
    log = tmp_path / 'log'
    for name in ('mount', 'umount', 'mknod', 'watchdog'):
        target = commands / name
        target.write_text(f'#!/bin/sh\necho {name} "$@" >> {shlex.quote(str(log))}\n')
        target.chmod(0o755)
    cmdline = tmp_path / 'cmdline'
    cmdline.write_text(line + '\n')
    source = (Path(__file__).resolve().parents[3] / 'stock/watchdog.sh').read_text()
    for old, new in [('export PATH=/usr/sbin:/usr/bin:/sbin:/bin\n', ''), ('/proc/cmdline', str(cmdline)),
                     ('/dev/watchdog', str(tmp_path / 'watchdog-device'))]:
        assert old in source
        source = source.replace(old, new)
    env = dict(os.environ, PATH=str(commands) + os.pathsep + os.environ['PATH'])
    result = subprocess.run(['sh', '-c', source], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    device = tmp_path / 'watchdog-device'
    expected = ['mount -t proc proc /proc', 'umount /proc']
    if fed:
        expected += [f'mknod {device} c 10 130', f'watchdog -T 60 -t 10 {device}']
    assert log.read_text().splitlines() == expected
