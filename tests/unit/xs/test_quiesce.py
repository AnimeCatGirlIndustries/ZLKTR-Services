# SPDX-License-Identifier: GPL-3.0-only
import pytest

from xzii_services.delivery import quiesce


def device(monkeypatch, *, block='', mount='/dev/sda1 /run/stick/sda1 vfat rw 0 0', group='0::/', fail_unmount=False):
    state = dict(frozen=False, mount=mount, commands=[])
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
            if fail_unmount:
                raise ValueError('mount busy')
            state['mount'] = ''
    monkeypatch.setattr(quiesce.unit, 'text', text)
    monkeypatch.setattr(quiesce.unit, 'run', run)
    return state


@pytest.mark.parametrize('changes', [dict(block='sda\nsda1'), dict(mount='ubi0:root /mnt ubifs rw 0 0'),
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
                                 f'echo 1 > {quiesce.GROUP}/cgroup.kill', 'umount /run/stick/sda1']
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
