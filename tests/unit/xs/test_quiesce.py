# SPDX-License-Identifier: MIT
import pytest

from xzii_services.delivery import quiesce


def device(monkeypatch, *, block='', mount='/dev/sda1 /run/stick/sda1 vfat rw 0 0', group='0::/', fail_unmount=False, busy=()):
    state = dict(frozen=False, mount=mount, commands=[])
    quiesce._released.clear()
    def text(command, **kwargs):
        return {
            'ls /sys/class/block': block,
            'readlink /proc/1/exe': '/sbin/supervisor',
            f'test -w {quiesce.GROUP}/cgroup.freeze -a -w {quiesce.GROUP}/cgroup.kill && echo available || true': 'available',
            'cat /proc/1/cgroup': group,
            'cat /proc/self/cgroup': '0::/',
            'cat /proc/mounts': 'rootfs / rootfs rw 0 0\n' + state['mount'],
            f'cat {quiesce.GROUP}/cgroup.freeze 2>/dev/null || true': '1' if state['frozen'] else '0',
            f'cat {quiesce.GROUP}/cgroup.events 2>/dev/null || true': 'frozen 1' if state['frozen'] else 'frozen 0',
            'pidof deck || true': '42',
            'cat /proc/42/cgroup 2>/dev/null || true': '0::/rt',
        }[command]
    def run(command, **kwargs):
        state['commands'].append(command)
        if command == f'echo 1 > {quiesce.GROUP}/cgroup.freeze':
            state['frozen'] = True
        elif command == f'echo 0 > {quiesce.GROUP}/cgroup.freeze':
            state['frozen'] = False
        elif command.startswith('umount '):
            target = command.split()[1]
            if fail_unmount or target in busy:
                raise ValueError('mount busy')
            state['mount'] = '\n'.join(row for row in state['mount'].splitlines() if row.split()[1] != target)
        elif command.startswith('mount -o remount,ro '):
            target = command.split()[-1]
            state['mount'] = '\n'.join(row.replace(' rw', ' ro', 1) if row.split()[1] == target else row
                                        for row in state['mount'].splitlines())
        elif command.startswith('mount -t '):
            state['mount'] = '\n'.join(filter(None, [state['mount'], ' '.join(command.split()[5:7] + [command.split()[2], command.split()[4], '0', '0'])]))
    monkeypatch.setattr(quiesce.unit, 'text', text)
    monkeypatch.setattr(quiesce.unit, 'run', run)
    return state


@pytest.mark.parametrize('changes', [dict(block='sda\nsda1'), dict(mount='ubi0:system / ubifs ro 0 0'),
                                     dict(mount='mtd:x /mnt jffs2 rw 0 0'),
                                     dict(group='0::/rt'), dict(group='0::/rt/child'), dict(group='')])
def test_unsafe_sources_are_refused_before_changes(monkeypatch, changes):
    state = device(monkeypatch, **changes)
    assert not quiesce.plan()['ready']
    with pytest.raises(ValueError):
        quiesce.stop()
    assert state['commands'] == []


def test_detached_mount_closes_only_after_application_is_held(monkeypatch):
    state = device(monkeypatch)
    assert quiesce.plan()['ready'] and not state['commands']
    assert quiesce.stop()
    assert state['commands'] == [f'echo 1 > {quiesce.GROUP}/cgroup.freeze',
                                 f'echo 1 > {quiesce.GROUP}/cgroup.kill', 'umount /run/stick/sda1', 'sync']
    assert state['frozen'] and not state['mount']


def test_failed_unmount_restores_restart_policy(monkeypatch):
    state = device(monkeypatch, fail_unmount=True)
    with pytest.raises(ValueError, match='mount busy'):
        quiesce.stop()
    assert not state['frozen'] and state['mount']
    assert state['commands'][-1] == f'echo 0 > {quiesce.GROUP}/cgroup.freeze'


def test_killed_tasks_and_supervisor_replacement_may_settle_asynchronously(monkeypatch):
    state = device(monkeypatch, mount='')
    answers = iter((False, False, True))
    monkeypatch.setattr(quiesce, 'deck_held', lambda: next(answers))
    monkeypatch.setattr(quiesce.time, 'sleep', lambda seconds: None)
    assert quiesce.stop() and state['frozen']


def test_unheld_task_times_out_and_restores_group(monkeypatch):
    state = device(monkeypatch, mount='')
    clock = iter((0, 0, 6))
    monkeypatch.setattr(quiesce.time, 'monotonic', lambda: next(clock))
    monkeypatch.setattr(quiesce, 'deck_held', lambda: False)
    with pytest.raises(ValueError, match='did not settle'):
        quiesce.stop()
    assert not state['frozen']


VOLUMES = 'ubi0:config /var/lib/config ubifs rw,relatime 0 0\nubi0:data /var/lib/data ubifs rw,relatime 0 0'


def test_the_flash_roots_volumes_are_released_last_mounted_first_then_synced(monkeypatch):
    state = device(monkeypatch, mount=VOLUMES)
    review = quiesce.plan()
    assert review['ready'] and [row[1] for row in review['volumes']] == ['/var/lib/config', '/var/lib/data']
    assert quiesce.stop()
    assert state['commands'][2:] == ['umount /var/lib/data', 'umount /var/lib/config', 'sync']
    assert not state['mount'] and not quiesce.blocking()


def test_a_busy_volume_is_remounted_read_only_and_may_cross(monkeypatch):
    state = device(monkeypatch, mount=VOLUMES, busy={'/var/lib/config'})
    assert quiesce.stop()
    assert 'mount -o remount,ro /var/lib/config' in state['commands']
    assert state['mount'] == 'ubi0:config /var/lib/config ubifs ro,relatime 0 0' and not quiesce.blocking()


def test_a_failed_load_mounts_the_volumes_again_and_thaws(monkeypatch):
    state = device(monkeypatch, mount=VOLUMES, busy={'/var/lib/config'})
    assert quiesce.stop()
    quiesce.resume(thaw=True)
    assert 'mount -o remount,rw /var/lib/config' in state['commands']
    assert 'mount -t ubifs -o rw,relatime ubi0:data /var/lib/data' in state['commands']
    assert '/var/lib/data' in state['mount'] and not state['frozen'] and not quiesce._released
