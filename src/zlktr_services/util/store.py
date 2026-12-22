# SPDX-License-Identifier: MIT
"""Where the store and the build store are, and who is asking.

The store is this machine's state: images, the catalog, leases, the journal, the saves of every NAND write. It is the
directory `XS_STORE` names, one a machine: every xs on it must name the same one, or its leases are another set.
The build store is where the projects publish what they build, by kind (`loader/`, `kernel/`, `root/`, `emulator/`):
the directory `ZLKTR_BUILD_DIR` names. Neither depends on where a checkout is; unset, each is refused. Records a run
writes name a path inside either by its place there (`relative`), not by where the directory is.
"""
import getpass
import os
from pathlib import Path
import time

from zlktr_services.util.errors import Refused

STORE_VARIABLE = 'XS_STORE'
BUILD_VARIABLE = 'ZLKTR_BUILD_DIR'
# A session's name, when it has put one in its environment; a person at a shell has none.
HOLDER_VARIABLE = 'ZLKTR_HOLDER'


def named(variable, what):
    value = os.environ.get(variable)
    if not value:
        raise Refused(f'{variable} is not set: it names {what}')
    return Path(value)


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
        root = os.environ.get(variable)
        if root and path.is_relative_to(Path(root).resolve()):
            return f'{label}:{path.relative_to(Path(root).resolve())}'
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
