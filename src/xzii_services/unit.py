# SPDX-License-Identifier: GPL-3.0-only
"""Reaching the controller: by its name on the network, over SSH.

The controller takes its address by DHCP, and the router gives that address the name below. The name
is asked of the router itself (the default gateway), because this computer's own resolver may be a
VPN's and not know local names. No address is configured anywhere.

`XS_UNIT_SSH`, when set, is the whole ssh command line to use instead, as a JSON list: for a
controller that is not yet on the network in the ordinary way.

The image makes a new SSH host key at every boot, so the key is not checked: there is nothing to check
it against. That ends when images carry one fixed key.
"""
import json
import os
import subprocess

NAME = 'xdj-xz'
SSH_VARIABLE = 'XS_UNIT_SSH'
OPTIONS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'ControlMaster=no', '-o', 'ControlPath=none', '-o', 'LogLevel=ERROR',
           '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null']


class Unreachable(Exception):
    """The controller could not be found or did not do what was asked; the text says which."""


def gateway():
    """The router: this computer's default gateway."""
    out = subprocess.run(['route', '-n', 'get', 'default'], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.strip().startswith('gateway:'):
            return line.split()[1]
    raise Unreachable('this computer has no default gateway to ask for the controller\'s name')


def address():
    """The address the router has for the controller's name."""
    router = gateway()
    for name in (NAME + '.lan', NAME):
        found = subprocess.run(['dig', '+short', '+time=3', '+tries=1', '@' + router, name, 'A'], capture_output=True, text=True).stdout.split()
        if found:
            return found[0]
    raise Unreachable(f'the router has no address for {NAME}: the controller has not asked it for one')


def ssh(named=False):
    """The ssh command line for the controller, without a command. `named`: by its name, whatever XS_UNIT_SSH says."""
    if os.environ.get(SSH_VARIABLE) and not named:
        return json.loads(os.environ[SSH_VARIABLE])
    return ['ssh'] + OPTIONS + ['root@' + address()]


def run(command, data=None, timeout=30, check=True, named=False):
    """Run a command on the controller; its standard output as bytes. A failure raises unless check is False."""
    try:
        result = subprocess.run(ssh(named) + [command], input=data, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as late:
        raise Unreachable(f'the controller did not answer within {timeout} s') from late
    if check and result.returncode:
        raise Unreachable(f'on the controller, `{command}` failed: {result.stderr.decode(errors="replace").strip()}')
    return result.stdout


def text(command, **options):
    return run(command, **options).decode(errors='replace').strip()
