# SPDX-License-Identifier: MIT
"""The command line a kexec load starts an image with, and the connection it uses."""
from types import SimpleNamespace

import pytest

from xzii_services.delivery import kexec


def test_nothing_of_the_running_line_crosses_and_the_address_is_told():
    own = ['console=ttymxc0,115200', 'recovery', 'rdinit=/init', 'xzii.image=new']
    assert kexec.command_line(own, '02:00:00:00:00:01').split() == own + ['xzii.utility.mac=02:00:00:00:00:01', 'xzii.source=kexec']
    assert kexec.command_line(own, None).split() == own + ['xzii.source=kexec']
    named = own + ['xzii.utility.mac=02:00:00:00:00:09', 'xzii.source=tftp']
    assert kexec.command_line(named, '02:00:00:00:00:01').split() == own + ['xzii.utility.mac=02:00:00:00:00:09', 'xzii.source=kexec']


@pytest.mark.parametrize('read, told', [('02:AA:bb:00:00:01', '02:aa:bb:00:00:01'), ('', None), ('00:00:00:00:00:00', None),
                                        ('not an address', None)])
def test_the_address_is_the_running_interfaces(monkeypatch, read, told):
    from xzii_services import unit
    monkeypatch.setattr(unit, 'text', lambda command, **options: read)
    assert kexec.address() == told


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


@pytest.mark.parametrize('target, profile, device, admitted', [
    ('hardware', 'utility', 'hardware', True), ('emulator', 'utility', 'emulator', True),
    ('hardware', 'utility', 'emulator', False), ('emulator', 'recovery', 'hardware', False),
    ('hardware', 'stock', 'hardware', True), ('hardware', 'stock', 'emulator', True)])    # stock: the one hardware form
def test_an_image_runs_on_the_device_it_was_built_for_and_a_stock_image_on_either(target, profile, device, admitted):
    assert kexec.fits(SimpleNamespace(target=target, profile=profile), device) == admitted
