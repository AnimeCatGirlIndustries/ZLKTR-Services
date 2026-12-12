# SPDX-License-Identifier: MIT
"""Where the store and the build store are, and who is asking.

The store is this machine's state: images, the catalog, leases, the journal, kernel builds. It is
`store/` in the checkout that holds this package (ignored by git), or the directory `XS_STORE` names.
The build store is where the projects publish what they build, by kind (`loader/`, `kernel/`, `root/`): the directory
`ZLKTR_BUILD_DIR` names, else `build/` beside this checkout (in the umbrella repository, its `build/`).
"""
import getpass
import os
from pathlib import Path
import time

REPOSITORY = Path(__file__).resolve().parents[3]
STORE_VARIABLE = 'XS_STORE'
BUILD_VARIABLE = 'ZLKTR_BUILD_DIR'
# A session's name, when it has put one in its environment; a person at a shell has none.
HOLDER_VARIABLE = 'ZLKTR_HOLDER'


def store():
    """The store's directory, made if it is not there."""
    path = Path(os.environ.get(STORE_VARIABLE) or REPOSITORY / 'store')
    path.mkdir(parents=True, exist_ok=True)
    return path


def build():
    """The build store's directory."""
    return Path(os.environ.get(BUILD_VARIABLE) or REPOSITORY.parent / 'build')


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
