# SPDX-License-Identifier: GPL-3.0-only
"""tools/bench/kexec_load.py: the parts that need no unit."""
import pytest

from tools.bench import kexec_load


def tree(bootargs):
    """A flattened tree holding only /chosen/bootargs."""
    import struct
    name, value = b'bootargs\0', bootargs.encode() + b'\0'
    pad = lambda data: data + b'\0' * (-len(data) % 4)
    body = (struct.pack('>I', 1) + pad(b'\0') + struct.pack('>I', 1) + pad(b'chosen\0')
            + struct.pack('>III', 3, len(value), 0) + pad(value) + struct.pack('>III', 2, 2, 9))
    header = struct.pack('>10I', 0xD00DFEED, 40 + len(body) + len(name), 40, 40 + len(body), 40, 17, 16, 0, len(name), len(body))
    return header + body + name


POLICY = 'isolcpus=3 nohz_full=3 irqaffinity=0-1'


def test_command_line_takes_the_tree_policy_and_replaces_the_identity():
    running = 'xzii.image=aaaaaaaaaaaa console=ttymxc0,115200 isolcpus=3 rdinit=/init xzii.utility.address=192.0.2.2/24 xzii.source=tftp'
    line = kexec_load.command_line(running, 'bbbbbbbbbbbb', tree(POLICY + ' ubi.mtd=settings'))
    assert line == (POLICY + ' console=ttymxc0,115200 rdinit=/init xzii.utility.address=192.0.2.2/24 '
                    'xzii.image=bbbbbbbbbbbb xzii.source=kexec')
    # a second load with a changed policy in its tree carries the new one, once
    again = kexec_load.command_line(line, 'cccccccccccc', tree('isolcpus=2-3 nohz_full=2-3 irqaffinity=0-1'))
    assert again.split()[:3] == ['isolcpus=2-3', 'nohz_full=2-3', 'irqaffinity=0-1'] and again.count('isolcpus=') == 1
    assert again.split()[-2:] == ['xzii.image=cccccccccccc', 'xzii.source=kexec']


def test_a_one_shot_trial_marker_does_not_outlive_a_load():
    line = kexec_load.command_line('console=ttymxc0 xzii.trial=aaaaaaaaaaaa xzii.source=tftp', 'bbbbbbbbbbbb', tree(POLICY))
    assert 'xzii.trial=' not in line


def test_the_bundle_and_the_load_start_the_same_policy():
    from images import cmdline
    built = tree(POLICY + ' ubi.mtd=settings')
    assert cmdline.utility_words(built) == POLICY.split()                       # what bundle.py writes ahead of the id
    assert kexec_load.command_line('', 'bbbbbbbbbbbb', built).split()[:3] == POLICY.split()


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


def test_one_identity_for_both_routes():
    """The id a bundle writes into its tree is the id a kexec load of the same three files passes."""
    from images import identity
    from images.utility import bundle
    assert kexec_load.image_id is identity.image_id is bundle.image_id
    base = identity.image_id(b'k', b't', b'r')
    assert len(base) == 12 and len({base, identity.image_id(b'x', b't', b'r'), identity.image_id(b'k', b'x', b'r'),
                                    identity.image_id(b'k', b't', b'x')}) == 4


def test_ours_accepts_every_route_and_refuses_stock():
    assert kexec_load.ours('console=ttymxc0 xzii.image=462039feddfa xzii.source=tftp')      # the standing TFTP boot
    assert kexec_load.ours('console=ttymxc0 xzii.image=462039feddfa xzii.source=kexec')
    assert kexec_load.ours('console=ttymxc0 xzii.trial=a6f45852eaff xzii.source=tftp')      # the one-shot trial's image
    assert not kexec_load.ours('console=ttymxc0,115200 ip=none rootwait video=mxcfb0')      # the stock system


def test_no_host_key_is_kept_from_a_probe_that_may_have_reached_the_old_kernel(tmp_path):
    target = kexec_load.Target(lambda known: ['ssh', '-o', f'UserKnownHostsFile={known}', 'root@192.0.2.2'], tmp_path)
    target.boot = 1
    target.known_hosts().write_text('192.0.2.2 ssh-ed25519 OLDKERNELKEY\n')
    target.forget_host()
    assert not target.known_hosts().exists()
    target.forget_host()   # nothing there: not an error
    assert f'UserKnownHostsFile={tmp_path / "known_hosts-1"}' in target.ssh()


def test_an_answer_from_the_old_kernel_is_not_taken_for_the_new_one():
    line = 'console=ttymxc0 xzii.image=aaaaaaaaaaaa xzii.source=kexec'
    assert kexec_load.started_by_this_load('new-boot\n' + line, 'aaaaaaaaaaaa', 'old-boot')
    # the same image loaded again: the old kernel names the same id, and is still not the answer
    assert not kexec_load.started_by_this_load('old-boot\n' + line, 'aaaaaaaaaaaa', 'old-boot')
    assert not kexec_load.started_by_this_load('new-boot\n' + line.replace('kexec', 'tftp'), 'aaaaaaaaaaaa', 'old-boot')
    assert not kexec_load.started_by_this_load('new-boot\n' + line, 'bbbbbbbbbbbb', 'old-boot')
    assert not kexec_load.started_by_this_load('', 'aaaaaaaaaaaa', 'old-boot')
