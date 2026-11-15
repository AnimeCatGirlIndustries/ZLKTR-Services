# SPDX-License-Identifier: GPL-3.0-only
"""tools/bench/kexec_load.py: the parts that need no unit."""
import pytest

from tools.bench import kexec_load


def files(kernel='a', tree='b', root='c'):
    return {'kernel': {'sha256': kernel}, 'tree': {'sha256': tree}, 'root': {'sha256': root}}


def test_identity_names_all_three_files():
    base = kexec_load.identity(files())
    assert len(base) == 12 and base == kexec_load.identity(files())
    assert len({base, kexec_load.identity(files(kernel='x')), kexec_load.identity(files(tree='x')),
                kexec_load.identity(files(root='x'))}) == 4


def test_command_line_replaces_earlier_identity_and_keeps_the_rest():
    running = 'console=ttymxc0,115200 rdinit=/init xzii.utility.address=192.0.2.2/24 xzii.trial=aaaaaaaaaaaa xzii.source=tftp'
    line = kexec_load.command_line(running, 'bbbbbbbbbbbb')
    assert line == 'console=ttymxc0,115200 rdinit=/init xzii.utility.address=192.0.2.2/24 xzii.image=bbbbbbbbbbbb xzii.source=kexec'
    assert kexec_load.command_line(line, 'cccccccccccc').split()[-2:] == ['xzii.image=cccccccccccc', 'xzii.source=kexec']


def test_redact_removes_ethernet_addresses():
    assert kexec_load.redact('fec_mac=02:00:5E:10:00:01 x.mac=02:00:5e:10:00:01 ip=none') == 'fec_mac=<mac> x.mac=<mac> ip=none'


def test_built_refuses_unlisted_changed_and_stale(tmp_path):
    build = tmp_path / 'build'
    path = build / 'kernel/test/zImage'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'kernel')
    entry = {'path': 'kernel/test/zImage', 'sha256': kexec_load.sha256(b'kernel'), 'state': 'current'}
    kexec_load.built({'artifacts': [entry]}, build, path, b'kernel')
    for record, data in (({'artifacts': []}, b'kernel'), ({'artifacts': [entry]}, b'other'),
                         ({'artifacts': [entry | {'state': 'stale'}]}, b'kernel')):
        with pytest.raises(SystemExit):
            kexec_load.built(record, build, path, data)
    with pytest.raises(SystemExit):
        kexec_load.built({'artifacts': [entry]}, build, tmp_path / 'elsewhere', b'kernel')
