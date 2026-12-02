# SPDX-License-Identifier: GPL-3.0-only
"""Stop the xzii application cgroup for kexec after removable media is disconnected.

The supervisor, SSH and watchdog remain outside this group. Freeze holds children
once the supervisor places them here; cgroup.kill releases old descriptors. Only detached USB
mounts may be unmounted here. This is not an application save or a NAND operation.
"""
import time

from xzii_services import unit
from xzii_services.util.errors import Refused
from xzii_services.util.render import shell

GROUP = '/sys/fs/cgroup/rt'
RAM_FILESYSTEMS = {'rootfs', 'ramfs', 'tmpfs', 'devtmpfs', 'proc', 'sysfs', 'devpts', 'cgroup2', 'debugfs', 'tracefs', 'configfs'}


def mounts():
    text = unit.text('cat /proc/mounts')
    if not text:
        raise Refused('cannot establish mounted filesystems')
    rows = [line.split() for line in text.splitlines()]
    if any(len(row) != 6 for row in rows):
        raise Refused('malformed mount table')
    return [row for row in rows if row[2] not in RAM_FILESYSTEMS]


def frozen():
    return unit.text(shell('cat', f'{GROUP}/cgroup.freeze') + ' 2>/dev/null || true') == '1' and 'frozen 1' in unit.text(shell('cat', f'{GROUP}/cgroup.events') + ' 2>/dev/null || true').splitlines()


def deck_held():
    """Any currently visible deck task must belong to the frozen application group."""
    if not frozen():
        return False
    for pid in unit.text('pidof deck || true').split():
        if not pid.isdecimal() or unit.text(shell('cat', f'/proc/{pid}/cgroup') + ' 2>/dev/null || true') != '0::/rt':
            return False
    return True


def plan():
    """Read-only prerequisites. All block devices must be gone; MTD mounts are never allowed."""
    problems = []
    if unit.text('ls /sys/class/block'):
        problems.append('disconnect all block storage before stopping the application for recovery')
    if unit.text('readlink /proc/1/exe') != '/sbin/supervisor':
        problems.append('this stop method requires the xzii supervisor')
    if unit.text(shell('test', '-w', f'{GROUP}/cgroup.freeze', '-a', '-w', f'{GROUP}/cgroup.kill') + ' && echo available || true') != 'available':
        problems.append('application cgroup freeze/kill controls are unavailable')
    for command in ('cat /proc/1/cgroup', 'cat /proc/self/cgroup'):
        group = unit.text(command)
        if not group.startswith('0::/') or group == '0::/rt' or group.startswith('0::/rt/'):
            problems.append('cannot establish that supervisor and SSH are outside the application cgroup')
    detached = []
    for source, target, kind, *_ in mounts():
        if source.startswith('/dev/sd') and target.startswith('/run/stick/') and kind in ('vfat', 'exfat', 'hfsplus'):
            detached.append(target)
        else:
            problems.append(f'mounted storage must be released before recovery: {target}')
    return dict(ready=not problems, blockers=problems, detached_mounts=detached)


def stop():
    """Freeze/kill the application, unmount detached media. Return whether this call froze it."""
    review = plan()
    if not review['ready']:
        raise Refused('; '.join(review['blockers']))
    changed = not frozen()
    try:
        unit.run('echo 1 > ' + shell(f'{GROUP}/cgroup.freeze'))
        deadline = time.monotonic() + 5
        while not frozen():
            if time.monotonic() >= deadline:
                raise Refused('application cgroup did not freeze')
            time.sleep(.1)
        unit.run('echo 1 > ' + shell(f'{GROUP}/cgroup.kill'))
        for path in review['detached_mounts']:
            unit.run(shell('umount', path), timeout=10)
        # cgroup.kill delivers SIGKILL but does not wait for task exit/reaping.
        # A supervisor replacement also briefly changes cgroup.events while it
        # joins the frozen group. Wait for the required state, never bypass it.
        deadline = time.monotonic() + 5
        while not deck_held():
            if time.monotonic() >= deadline:
                raise Refused('application did not settle in the frozen cgroup')
            time.sleep(.1)
        if mounts() or unit.text('ls /sys/class/block'):
            raise Refused('storage state changed during quiescence')
        return changed
    except Exception:
        if changed:
            resume()
        raise


def resume():
    """On a failed load, let the existing supervisor resume its normal restart policy."""
    unit.run('echo 0 > ' + shell(f'{GROUP}/cgroup.freeze'))
