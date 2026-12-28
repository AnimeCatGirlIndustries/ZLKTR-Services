# SPDX-License-Identifier: MIT
"""What every delivery asks of the controller before it changes anything: what it is, what it runs, its RAM
scratch, and files put there and checked whole before anything uses them."""
import contextlib
import hashlib

from zlktr_services import unit
from zlktr_services.util.errors import Refused, require
from zlktr_services.util.render import shell

EMULATOR_MODEL = '(QEMU xdj-xz)'
# A file on the controller is checked by sha256sum, or by md5sum where that is all it has (the factory's BusyBox)
CHECKS = {64: hashlib.sha256, 32: hashlib.md5}
# A transfer slower than this is taken as stuck
BYTES_PER_SECOND = 100_000


def words():
    """The running kernel's command line, as words."""
    return unit.text('cat /proc/cmdline').split()


def target():
    """What the controller is: `hardware`, or `emulator` for an emulated one."""
    model = unit.text('cat /proc/device-tree/model').strip('\0')
    require('XDJ-XZ' in model, f'the controller is not an XDJ-XZ: its tree says {model}')
    return 'emulator' if EMULATOR_MODEL in model else 'hardware'


def scratch(need_kib=0):
    """Why the controller's /tmp cannot take `need_kib` kB, or None: it must be RAM, with that much free."""
    if unit.text("awk '$2 == \"/tmp\" {print $3}' /proc/mounts") != 'tmpfs':
        return '/tmp on the controller is not RAM'
    free = int(unit.text("df -k /tmp | awk 'NR == 2 {print $4}'"))
    return f'/tmp on the controller has {free} kB free, {need_kib} kB are needed' if free < need_kib else None


def holds(path, data):
    """Whether the file at `path` on the controller holds exactly `data`."""
    found = unit.text(shell('sha256sum', path) + ' 2>/dev/null || ' + shell('md5sum', path)).split()
    check = CHECKS.get(len(found[0])) if found else None
    if check is None:
        raise Refused('the controller has neither sha256sum nor md5sum: what arrives there cannot be checked')
    return found[0] == check(data).hexdigest()


def tidy(*commands):
    """Run what clears up on the controller after a write, whatever came of the write. A controller that no longer
    answers is passed over: what is said is why the write failed."""
    for command in commands:
        with contextlib.suppress(unit.Unreachable):
            unit.run(command, check=False)


def stage(directory, files, *, clear=True, executable=()):
    """Put {name: bytes} in `directory` on the controller, each checked there, before anything uses one; the names in
    `executable` are made executable. `clear` empties the directory first. Returns {name: path}."""
    unit.run(shell('rm', '-rf', directory) + ' && ' + shell('mkdir', '-m', 700, directory) if clear else shell('mkdir', '-p', '-m', 700, directory))
    paths = {}
    for name, data in files.items():
        path = paths[name] = f'{directory}/{name}'
        unit.run('cat > ' + shell(path), data, timeout=60 + len(data) // BYTES_PER_SECOND)
        if not holds(path, data):
            raise unit.Unreachable(f'{name} arrived on the controller with other bytes; nothing was changed')
        if name in executable:
            unit.run(shell('chmod', 755, path))
    return paths
