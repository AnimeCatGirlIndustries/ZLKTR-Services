# SPDX-License-Identifier: GPL-3.0-only
"""The command line a kexec load starts an image with, and the connection it uses."""
from xzii_services.delivery import kexec

RUNNING = ('isolcpus=3 xzii.image=old console=ttymxc0,115200 fec_mac=02:00:00:00:00:01 mtdparts=gpmi-nand:3M(boot) jtag=on isolcpus=3 '
           'rdinit=/init ip=none xzii.other=1 xzii.utility.mac=02:00:00:00:00:01 xzii.source=tftp xzii.trial=abc')


def test_only_identity_is_carried_into_the_targets_own_boot_policy():
    own = ['console=ttymxc0,115200', 'recovery', 'rdinit=/init', 'xzii.image=new']
    line = kexec.command_line(own, RUNNING).split()
    assert line == own + ['xzii.utility.mac=02:00:00:00:00:01', 'xzii.source=kexec']


def test_one_shared_connection_per_run_and_a_fresh_one_after_kexec(monkeypatch):
    from xzii_services import unit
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
