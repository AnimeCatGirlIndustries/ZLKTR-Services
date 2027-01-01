# SPDX-License-Identifier: MIT
"""Where the store and the build store are, and who is asking.

The store is this machine's state: images, the catalog, the journal, the saves of every NAND write, and the lock of the
command that is changing the controller. There is one a machine: every xs on it must use the same one. The build store is where the
projects publish what they build, by kind (`loader/`, `kernel/`, `root/`, `emulator/`). Neither depends on where a
checkout is. Records a run writes name a path
inside either by its place there (`relative`), not by where the directory is.

A machine names each once, in git's configuration (`zlktr.store`, `zlktr.build`, absolute directories), and xs reads
it there when the environment names none (`XS_STORE`, `ZLKTR_BUILD_DIR`): in the workspace that holds this checkout
as a submodule, else in the checkout itself. So a shell needs nothing but xs. The environment, where it names one,
is the caller's choice for that command. Named by neither, each is refused, and so is one that is not there.
"""
import functools
import os
from pathlib import Path
import subprocess
import time

from zlktr_services.util import keep
from zlktr_services.util.errors import Refused

STORE_VARIABLE = 'XS_STORE'
BUILD_VARIABLE = 'ZLKTR_BUILD_DIR'
# the machine's setting each variable overrides, as git's configuration names it
SETTINGS = {STORE_VARIABLE: 'zlktr.store', BUILD_VARIABLE: 'zlktr.build'}
# where this checkout lies: its configuration, or its workspace's, is the one read
HERE = Path(__file__).resolve().parent
# A session's name, when it has put one in its environment; a person at a shell has none.
HOLDER_VARIABLE = 'ZLKTR_HOLDER'


def _git(at, *args, none=None):
    """git's answer at `at`, or None when it has none; a git that cannot be asked is said, not taken for no answer.
    `none`: the only exit statuses that mean it has none; any other failure is git's refusal, and is said."""
    try:
        result = subprocess.run(['git', '-C', str(at), *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as failed:
        raise Refused(f"git could not be asked for this machine's settings: {failed}") from failed
    # a repository git will not read for its owner looks, to every later question, like no repository
    if result.returncode and ('dubious ownership' in result.stderr or none is not None and result.returncode not in none):
        raise Refused(f"git refused to read this machine's settings: {result.stderr.strip() or result.returncode}")
    return result.stdout.strip() if result.returncode == 0 else None


def _workspace():
    """Where the settings are read: the workspace that holds this checkout as a submodule; for a linked worktree of
    that submodule, the same workspace, through the submodule's main worktree; else the checkout itself."""
    # a submodule's repository records its main worktree against its own directory (core.worktree)
    common = _git(HERE, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    main = common and _git(HERE, 'config', '--file', str(Path(common) / 'config'), '--get', 'core.worktree')
    main = main and (Path(common) / main).resolve()
    for at in filter(None, (HERE, main)):
        above = _git(at, 'rev-parse', '--show-superproject-working-tree')
        if above:
            return above
    return HERE


@functools.cache
def setting(key):
    """This machine's setting `key` in git's configuration, or nothing; read once a process."""
    return _git(_workspace(), 'config', '--get', key, none=(1,)) or ''


def found(variable):
    """What names `variable`'s directory, and its words for a message: the environment, else this machine's
    setting; (None, None) when neither does. A name that is not absolute is refused: it would be a directory for
    each place a command is run from."""
    # the setting is asked only when the environment names nothing: a job that names both needs no git
    for value, source in ((lambda: os.environ.get(variable), f'{variable} in the environment'),
                          (lambda: setting(SETTINGS[variable]), SETTINGS[variable])):
        value = value()
        if value:
            if not Path(value).is_absolute():
                raise Refused(f'{source} must name an absolute directory: {value}')
            return Path(value), source
    return None, None


def named(variable, what):
    path, source = found(variable)
    if path is None:
        raise Refused(f'{variable} is not set and this machine names none: it names {what}; '
                      f"git config {SETTINGS[variable]} /absolute/directory in the workspace's checkout")
    return path, source


def store():
    """The store's directory. It is never made here: a name that is not a directory is a stale or mistyped one, and
    making it would start a second store in silence."""
    path, source = named(STORE_VARIABLE, "this machine's xs store (catalog, journal, saves)")
    if not path.is_dir():
        raise Refused(f'{source} names {path}, which is not a directory: correct or unset it, '
                      'or make the directory on a new host')
    return path


def build():
    """The build store's directory. It is never made here either: the umbrella's tools refuse a name that is not
    a directory, and the one rule reads the same in each place. The umbrella's tools/prepare-machine makes it, on a
    new host."""
    path, source = named(BUILD_VARIABLE, 'the build store the projects publish to')
    if not path.is_dir():
        raise Refused(f'{source} names {path}, which is not a directory: name the machine\'s build directory, '
                      'or run the umbrella\'s tools/prepare-machine on a new host to make it')
    return path


def environment():
    """The two variables as this process resolved them, for a command it starts: a program that reads only its
    environment then has the same directories."""
    return {variable: str(path) for variable in SETTINGS for path, _ in (found(variable),) if path}


def relative(path):
    """How a record names `path`: by its place in the store (store:...) or the build store (build:...), else by its
    name alone; never by where those directories are. Finding those directories can refuse, as `found` does."""
    path = Path(path).resolve()
    for label, variable in (('store', STORE_VARIABLE), ('build', BUILD_VARIABLE)):
        root = found(variable)[0]
        if root and path.is_relative_to(root.resolve()):
            return f'{label}:{path.relative_to(root.resolve())}'
    return path.name


def place():
    """(component, worktree) of the directory a command was started in: the name of the repository's directory, `umbrella`
    for the umbrella's own, and the name of the nearest umbrella worktree around it. None for what it is not in. A home
    directory that is a repository is passed over: its name is the user's."""
    try:
        here = Path.cwd()
    except FileNotFoundError:
        return None, None
    try:
        home = Path.home().resolve()
    except RuntimeError:            # a container's user may have none
        home = None
    roots = [root for root in (here, *here.parents) if (root / '.git').exists() and root != home]
    umbrella = next((root for root in roots if (root / '.gitmodules').is_file() and (root / 'zlktr-services').is_dir()), None)
    if not roots:
        return None, None
    return 'umbrella' if roots[0] == umbrella else roots[0].name, umbrella.name if umbrella else None


def who():
    """The session an action is recorded under: its name, or where an unnamed one works. Never the user's login name,
    which every session on the host shares."""
    component, worktree = place()
    where = worktree or component
    return os.environ.get(HOLDER_VARIABLE) or ('an unnamed session' + (f' in {where}' if where else ''))


def run_directory(kind):
    """A new directory in the store for one run of `kind`, named by its start; a second run in the same second gets
    the next free name."""
    stamp, n = time.strftime('%Y%m%d-%H%M%S'), 0
    while True:
        path = store() / kind / (stamp + (f'-{n}' if n else ''))
        try:
            path.mkdir(parents=True)
            keep.names(path.parent)
            keep.names(store())
            return path
        except FileExistsError:
            n += 1
