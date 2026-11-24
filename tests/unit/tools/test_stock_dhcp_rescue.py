# SPDX-License-Identifier: GPL-3.0-only
"""The capture root's DHCP rescue (stock/dhcp_rescue.sh), run with stand-ins for ifconfig, route, udhcpc and sleep."""
import os
from pathlib import Path
import shlex
import subprocess

import pytest

SOURCE = Path(__file__).resolve().parents[3] / 'stock/dhcp_rescue.sh'


def ifconfig_block(name, address=None, mask='255.255.0.0'):
    text = f'{name}      Link encap:Ethernet  HWaddr 02:00:00:00:00:01\n'
    if address:
        text += f'          inet addr:{address}  Bcast:255.255.255.255  Mask:{mask}\n'
    return text + '          UP BROADCAST RUNNING MULTICAST  MTU:1500  Metric:1\n\n'


LOOPBACK = 'lo        Link encap:Local Loopback\n          inet addr:127.0.0.1  Mask:255.0.0.0\n\n'


def run(tmp_path, outputs, args=(), routes='', env=None):
    """The step with `ifconfig` printing each of `outputs` in turn (the last one again after), every other
    command recorded. Returns (calls, console, log, exit status)."""
    commands = tmp_path / 'bin'
    commands.mkdir(exist_ok=True)
    calls = tmp_path / 'calls'
    states = tmp_path / 'states'
    states.mkdir(exist_ok=True)
    for n, text in enumerate(outputs):
        (states / f'{n}').write_text(text)
    counter = tmp_path / 'counter'
    counter.write_text('0')
    last = len(outputs) - 1
    q = shlex.quote
    scripts = {
        'ifconfig': f'''if [ $# -gt 0 ]; then echo ifconfig "$@" >> {q(str(calls))}; exit 0; fi
n=$(cat {q(str(counter))}); [ "$n" -gt {last} ] && n={last}
cat {q(str(states))}/$n; echo $((n + 1)) > {q(str(counter))}''',
        'route': f'''if [ "$1" = -n ]; then printf %s {q(routes)}; exit 0; fi
echo route "$@" >> {q(str(calls))}''',
        'udhcpc': f'echo udhcpc "$@" >> {q(str(calls))}',
        'sleep': f'echo sleep "$@" >> {q(str(calls))}',
    }
    for name, body in scripts.items():
        target = commands / name
        target.write_text('#!/bin/sh\n' + body + '\n')
        target.chmod(0o755)
    uptime = tmp_path / 'uptime'
    uptime.write_text('12.34 40.00\n')
    console, log = tmp_path / 'console', tmp_path / 'log'
    source = SOURCE.read_text()
    for old, new in [('export PATH=/usr/sbin:/usr/bin:/sbin:/bin\n', ''), ('LOG=/run/capture-dhcp.log', f'LOG={log}'),
                     ('CONSOLE=/dev/console', f'CONSOLE={console}'), ('/proc/uptime', str(uptime))]:
        assert old in source
        source = source.replace(old, new)
    script = tmp_path / 'rescue.sh'
    script.write_text(source)
    environment = dict(os.environ, PATH=str(commands) + os.pathsep + os.environ['PATH']) | (env or {})
    result = subprocess.run(['sh', str(script), *args], env=environment, capture_output=True, text=True)
    return _read(calls).splitlines(), _read(console), _read(log), result.returncode


def _read(path):
    return path.read_text() if path.exists() else ''


UDHCPC = 'udhcpc -f -i eth0 -s /usr/sbin/capture-dhcp-rescue -x hostname:xdj-xz -t 1 -T 3 -A 7'


def test_the_stock_program_got_its_lease(tmp_path):
    calls, console, log, status = run(tmp_path, [ifconfig_block('eth0', '192.168.1.50', '255.255.255.0') + LOOPBACK])
    assert status == 0 and calls == []
    assert console == 'capture: dhcp rescue not needed\n'
    assert log == '12.34 not needed: the stock program has its address\n'


def test_link_local_only_asks_dhcp_itself(tmp_path):
    calls, console, log, status = run(tmp_path, [LOOPBACK + ifconfig_block('eth0', '169.254.0.1')])
    assert status == 0 and calls == [UDHCPC]
    assert console == 'capture: the factory took 169.254.0.1, asking DHCP myself\n'
    assert log.startswith('12.34 the stock program took 169.254.0.1; udhcpc on eth0')


def test_it_waits_for_the_stock_program_to_finish(tmp_path):
    calls, console, _, _ = run(tmp_path, [ifconfig_block('eth0'), ifconfig_block('eth0') + LOOPBACK,
                                          ifconfig_block('eth0', '169.254.7.9')])
    assert calls == ['sleep 2', 'sleep 2', UDHCPC]
    assert console == 'capture: the factory took 169.254.7.9, asking DHCP myself\n'


@pytest.mark.parametrize('state, needed', [
    (ifconfig_block('eth0', '169.254.0.1') + ifconfig_block('eth0:0', '10.0.0.7', '255.255.255.0'), False),
    (ifconfig_block('eth0') + ifconfig_block('eth0:0', '169.254.0.1'), True),
    # another interface's address is not eth0's
    (ifconfig_block('usb0', '10.1.2.3', '255.255.255.0') + ifconfig_block('eth0', '169.254.0.1'), True),
    (ifconfig_block('eth0', '169.254.0.1') + ifconfig_block('eth01', '10.1.2.3', '255.255.255.0'), True),
])
def test_only_eth0_and_its_aliases_count(tmp_path, state, needed):
    calls, console, _, _ = run(tmp_path, [state])
    assert (calls == [UDHCPC]) == needed
    assert ('asking DHCP myself' in console) == needed


LEASE = {'ip': '10.0.2.15', 'subnet': '255.255.255.0', 'router': '10.0.2.2 10.0.2.3'}


@pytest.mark.parametrize('event', ['bound', 'renew'])
def test_a_lease_goes_beside_the_stock_address_with_a_route_if_none(tmp_path, event):
    calls, console, log, status = run(tmp_path, [''], args=[event], env=LEASE,
                                      routes='Kernel IP routing table\nDestination Gateway Genmask\n169.254.0.0 0.0.0.0 255.255.0.0\n')
    assert status == 0 and console == ''
    assert calls == ['ifconfig eth0:1 10.0.2.15 netmask 255.255.255.0 up', 'route add default gw 10.0.2.2']
    assert f'udhcpc {event}: 10.0.2.15 netmask 255.255.255.0 on eth0:1' in log


def test_an_existing_default_route_is_kept(tmp_path):
    calls, _, _, _ = run(tmp_path, [''], args=['bound'], env=LEASE,
                         routes='Kernel IP routing table\nDestination Gateway Genmask\n0.0.0.0 0.0.0.0 0.0.0.0\n')
    assert calls == ['ifconfig eth0:1 10.0.2.15 netmask 255.255.255.0 up']


@pytest.mark.parametrize('event', ['deconfig', 'leasefail', 'nak'])
def test_other_events_remove_nothing(tmp_path, event):
    calls, console, log, status = run(tmp_path, [''], args=[event])
    assert status == 0 and calls == [] and console == ''
    assert log == f'12.34 udhcpc {event}\n'


def test_the_source_never_takes_the_stock_address_down():
    text = SOURCE.read_text()
    for word in ('down', 'flush', 'del ', 'ip addr'):
        assert word not in text.replace('# nothing removed', ''), word
