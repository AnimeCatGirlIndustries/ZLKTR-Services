# SPDX-License-Identifier: MIT
"""Stop the application cgroup for kexec after removable media is disconnected.

The supervisor, SSH and watchdog remain outside this group. Freeze holds children
once the supervisor places them here; cgroup.kill releases old descriptors. Then what is mounted is
released: detached USB sticks are unmounted, and so are the flash root's UBI volumes the supervisor
mounts (config and data on an image that attaches the flash), the last mounted first, as the
supervisor's own stop does; a volume that cannot be unmounted is remounted read-only, and everything
is synced. A failed load mounts them again as they were. This is not an application save.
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


def ubi_volume(row):
    """Whether a mount is a UBI volume (UBIFS on ubiN:NAME or /dev/ubiN_M) mounted anywhere but the root."""
    source, target, kind = row[:3]
    return kind == 'ubifs' and source.startswith(('ubi', '/dev/ubi')) and target != '/'


def blocking(rows=None):
    """The mounts that must not cross a kexec: every one but RAM filesystems and UBI volumes mounted read-only."""
    rows = mounts() if rows is None else rows
    return [row for row in rows if not (ubi_volume(row) and 'ro' in row[3].split(','))]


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
    detached, volumes = [], []
    for row in mounts():
        source, target, kind = row[:3]
        if source.startswith('/dev/sd') and target.startswith('/run/stick/') and kind in ('vfat', 'exfat', 'hfsplus'):
            detached.append(target)
        elif ubi_volume(row):
            volumes.append(row)
        else:
            problems.append(f'mounted storage must be released before recovery: {target}')
    return dict(ready=not problems, blockers=problems, detached_mounts=detached, volumes=volumes)


# What stop() released, for resume() to mount again: (row as /proc/mounts had it, 'unmounted' or 'read-only')
_released = []


def release(volumes):
    """Unmount each UBI volume, the last mounted first; one that is busy is remounted read-only. Then sync."""
    for row in reversed(volumes):
        target = row[1]
        try:
            unit.run(shell('umount', target), timeout=30)
            _released.append((row, 'unmounted'))
        except Exception:
            unit.run(shell('mount', '-o', 'remount,ro', target), timeout=30)
            _released.append((row, 'read-only'))
    unit.run('sync', timeout=60)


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
        release(review['volumes'])
        if blocking() or unit.text('ls /sys/class/block'):
            raise Refused('storage state changed during quiescence')
        return changed
    except Exception:
        resume(thaw=changed)
        raise


def resume(thaw=True):
    """On a failed load: mount the flash root's volumes again as they were, then (`thaw`: when this load froze it)
    let the existing supervisor resume its normal restart policy."""
    while _released:
        (source, target, kind, options, *_), how = _released.pop()
        if how == 'unmounted':
            unit.run(shell('mount', '-t', kind, '-o', options, source, target), timeout=30)
        else:
            unit.run(shell('mount', '-o', 'remount,rw', target), timeout=30)
    if thaw:
        unit.run('echo 0 > ' + shell(f'{GROUP}/cgroup.freeze'))
