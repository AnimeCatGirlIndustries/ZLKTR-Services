# SPDX-License-Identifier: MIT
"""Where the store and the build store are, and who is asking.

The store is this machine's state: images, the catalog, leases, the journal, the saves of every NAND write. It is the
directory `XS_STORE` names, one a machine: every xs on it must name the same one, or its leases are another set.
The build store is where the projects publish what they build, by kind (`loader/`, `kernel/`, `root/`, `emulator/`):
the directory `ZLKTR_BUILD_DIR` names. Neither depends on where a checkout is. Records a run writes name a path
inside either by its place there (`relative`), not by where the directory is.

A machine names each once, in git's configuration (`zlktr.store`, `zlktr.build`, absolute directories), and xs reads
it there when the environment names none: in the workspace that holds this checkout as a submodule, else in the
checkout itself. So a shell needs nothing but xs. The environment, where it names one, is the caller's choice for
that command. Named by neither, each is refused.
"""
import functools
import getpass
import os
from pathlib import Path
import subprocess
import time

from zlktr_services.util.errors import Refused

STORE_VARIABLE = 'XS_STORE'
BUILD_VARIABLE = 'ZLKTR_BUILD_DIR'
# the machine's setting each variable overrides, as git's configuration names it
SETTINGS = {STORE_VARIABLE: 'zlktr.store', BUILD_VARIABLE: 'zlktr.build'}
# where this checkout lies: its configuration, or its workspace's, is the one read
HERE = Path(__file__).resolve().parent
# A session's name, when it has put one in its environment; a person at a shell has none.
HOLDER_VARIABLE = 'ZLKTR_HOLDER'


def _git(at, *args):
    try:
        return subprocess.run(['git', '-C', str(at), *args], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ''


@functools.cache
def setting(key):
    """This machine's setting `key` in git's configuration, or nothing; read once a process."""
    return _git(_git(HERE, 'rev-parse', '--show-superproject-working-tree') or HERE, 'config', '--get', key)


def found(variable):
    """What names `variable`'s directory: the environment, else this machine's setting; None when neither does."""
    value = os.environ.get(variable)
    if value:
        return Path(value)
    value = setting(SETTINGS[variable])
    if value and not Path(value).is_absolute():
        raise Refused(f'{SETTINGS[variable]} must be an absolute directory: {value}')
    return Path(value) if value else None


def named(variable, what):
    path = found(variable)
    if path is None:
        raise Refused(f'{variable} is not set and this machine names none: it names {what}; '
                      f'git config {SETTINGS[variable]} /absolute/directory in the workspace')
    return path


def store():
    """The store's directory, made if it is not there."""
    path = named(STORE_VARIABLE, "this machine's xs store (leases, catalog, journal, saves)")
    path.mkdir(parents=True, exist_ok=True)
    return path


def build():
    """The build store's directory."""
    return named(BUILD_VARIABLE, 'the build store the projects publish to')


def relative(path):
    """How a record names `path`: by its place in the store (store:...) or the build store (build:...), else by its
    name alone; never by where those directories are."""
    path = Path(path).resolve()
    for label, variable in (('store', STORE_VARIABLE), ('build', BUILD_VARIABLE)):
        root = found(variable)
        if root and path.is_relative_to(root.resolve()):
            return f'{label}:{path.relative_to(root.resolve())}'
    return path.name


def who():
    """The name an action is recorded under: the session's, or the user's."""
    return os.environ.get(HOLDER_VARIABLE) or getpass.getuser()


def run_directory(kind):
    """A new directory in the store for one run of `kind`, named by its start; a second run in the same second gets
    the next free name."""
    stamp, n = time.strftime('%Y%m%d-%H%M%S'), 0
    while True:
        path = store() / kind / (stamp + (f'-{n}' if n else ''))
        try:
            path.mkdir(parents=True)
            return path
        except FileExistsError:
            n += 1
