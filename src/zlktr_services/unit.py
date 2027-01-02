# SPDX-License-Identifier: MIT
"""Reaching the controller: by its name on the network, over SSH.

The controller takes its address by DHCP, and the router gives that address the name below. The name
is asked of the router itself (the default gateway), because this computer's own resolver may be a
VPN's and not know local names. No address is configured anywhere.

`XS_UNIT_SSH`, when set, is the whole ssh command line to use instead, as a JSON list: for a
controller that is not yet on the network in the ordinary way.

An image whose root is in RAM makes a new SSH host key at every boot, and the installed system keeps its
own, so the key is not checked: there is nothing to check it against. That ends when images carry one fixed key.

One run of `xs` makes one SSH connection and sends every command through it (OpenSSH's ControlMaster,
its socket in /tmp/xs-ssh-<uid>), and asks the router for the address once a minute at most: a command costs a
round trip, not a new connection and a name lookup. `fresh` is for a controller that has just started
another kernel, when the shared connection is gone with the old one.
"""
import json
import os
from pathlib import Path
import subprocess
import time

from zlktr_services.util.redact import redact

NAME = 'xdj-xz'
SSH_VARIABLE = 'XS_UNIT_SSH'
OPTIONS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'LogLevel=ERROR',
           '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null']
# a dead shared connection is noticed within seconds, not left hanging
SHARED = ['-o', 'ControlMaster=auto', '-o', 'ControlPersist=60', '-o', 'ServerAliveInterval=2', '-o', 'ServerAliveCountMax=3']
SEPARATE = ['-o', 'ControlMaster=no', '-o', 'ControlPath=none']
ADDRESS_SECONDS = 60
_known = {}


class Unreachable(Exception):
    """The controller could not be found or did not do what was asked; the text says which."""


def gateway():
    """The router: this computer's default gateway."""
    out = subprocess.run(['route', '-n', 'get', 'default'], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.strip().startswith('gateway:'):
            return line.split()[1]
    raise Unreachable('this computer has no default gateway to ask for the controller\'s name')


def address(fresh=False):
    """The address the router has for the controller's name; asked again after a minute, or when `fresh`."""
    if not fresh and _known.get('at', -ADDRESS_SECONDS) > time.monotonic() - ADDRESS_SECONDS:
        return _known['address']
    _known['address'], _known['at'] = _ask(), time.monotonic()
    return _known['address']


def _ask():
    router = gateway()
    for name in (NAME + '.lan', NAME):
        found = subprocess.run(['dig', '+short', '+time=3', '+tries=1', '@' + router, name, 'A'], capture_output=True, text=True).stdout.split()
        if found:
            return found[0]
    raise Unreachable(f'the router has no address for {NAME}: the controller has not asked it for one')


def control():
    """Where the shared connection's socket lives: a private directory with a short path, since a Unix socket's
    path is limited to 104 bytes. A directory that is not this user's alone gets no shared connection."""
    directory = Path(f'/tmp/xs-ssh-{os.getuid()}')
    directory.mkdir(mode=0o700, exist_ok=True)
    mode = directory.lstat()
    if mode.st_uid != os.getuid() or mode.st_mode & 0o077 or directory.is_symlink():
        return SEPARATE
    return ['-o', f'ControlPath={directory}/%C']


def ssh(named=False, fresh=False):
    """The ssh command line for the controller, without a command. `named`: by its name, whatever XS_UNIT_SSH
    says. `fresh`: a new connection to a newly looked-up address, not the shared one."""
    if os.environ.get(SSH_VARIABLE) and not named:
        return json.loads(os.environ[SSH_VARIABLE])
    shared = control()
    return ['ssh'] + OPTIONS + (SEPARATE if fresh or shared is SEPARATE else SHARED + shared) + ['root@' + address(fresh)]


def close():
    """End the shared connection, if there is one: before the controller leaves the kernel it runs to."""
    if os.environ.get(SSH_VARIABLE) or 'address' not in _known:
        return
    shared = control()
    if shared is not SEPARATE:
        subprocess.run(['ssh', *shared, '-O', 'exit', 'root@' + _known['address']], capture_output=True, timeout=10)


def run(command, data=None, timeout=30, check=True, named=False, fresh=False):
    """Run a command on the controller; its standard output as bytes. A failure raises unless check is False."""
    try:
        result = subprocess.run(ssh(named, fresh) + [command], input=data, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as late:
        raise Unreachable(f'the controller did not answer within {timeout} s') from late
    if check and result.returncode:
        raise Unreachable(f'on the controller, `{command}` failed: {redact(result.stderr.decode(errors="replace").strip())}')
    return result.stdout


def text(command, **options):
    return run(command, **options).decode(errors='replace').strip()
