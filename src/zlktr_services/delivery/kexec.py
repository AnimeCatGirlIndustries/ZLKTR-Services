# SPDX-License-Identifier: MIT
"""Run an image on the controller now: kexec from the Linux image it is running.

Nothing is written to the controller's NAND, and the boot loader is not involved: a power cycle
returns the controller to whatever its boot settings say.

The hand-over is the restart of the supervisor, PID 1 of every image: once the image is loaded it is asked to restart
(SIGTERM), stops the program and every service, syncs, lets go the storage it knows, and, finding a kernel loaded,
restarts into it by kexec. What it knows is the USB sticks under /run/stick and, but for the recovery image, the flash
root's `config` and `data` where it mounts them. Any other storage mounted would cross into the new kernel: refused,
but for UBI volumes mounted read-only. What a program still holds the supervisor makes read-only where it can, and has
synced; the mount table does not show it, so it is not refused.

The image started this way gets no IP address on its command line, so it takes one by DHCP, and is
then found by its name through the router.

A load says first what it replaces and whose load that was, and has an outcome in the journal however it ends, but
for a kill nothing can catch.
"""
import contextlib
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time

from zlktr_services import unit
from zlktr_services.delivery import bootenv, remote
from zlktr_services.image import fdt, payload, words
from zlktr_services.util import journal
from zlktr_services.util.errors import Refused
from zlktr_services.util.hashing import sha256
from zlktr_services.util.redact import redact
from zlktr_services.util.render import shell

STAGE = '/tmp/xs-load'
SOURCE = f'{words.SOURCE}=kexec'
# The unit's Ethernet address has one home: the tree's local-mac-address on the node the ethernet0 alias names.
# Loader B writes it there from the environment's ethaddr at every start; a load writes it into the tree it hands
# the new kernel, where every kernel reads it.
ALIAS, PROPERTY = 'ethernet0', 'local-mac-address'
START_SECONDS = 180
# What the journal has of a load: its start, then one outcome
LOADS = ('load', 'loaded', 'load FAILED', 'load ended early')
SUPERVISOR = '/sbin/supervisor'
# Storage is what a device holds: a block or MTD device node, or a UBI volume (ubiN:NAME, ubiN_M). Everything else in
# the mount table is the kernel's own (proc, sysfs, tmpfs, pstore, tracefs and the like), with nothing to release.
STORAGE = re.compile(r'/dev/\S+|ubi\d+(:\S+|_\d+)')
# What the supervisor's restart unmounts (zlktr-xz, src/supervisor/plan.zig): everything under the sticks' directory,
# and the flash root's volumes, which its recovery plan does not have
STICKS, VOLUMES = '/run/stick/', ('/var/lib/config', '/var/lib/data')


def command_line(tree_words):
    """The target owns its policy; nothing of the running line crosses. Delivery adds only the source."""
    return ' '.join([word for word in tree_words if words.key(word) != words.SOURCE] + [SOURCE])


def usable(found):
    """Whether six bytes are a unit's address: not all zero, not a group address."""
    return found is not None and len(found) == 6 and any(found) and not found[0] & 1


def in_tree():
    """The address property's bytes in the running kernel's tree, at the node its ethernet0 alias names; None when
    there is no such node or property. Read as bytes: the tree's files are binary."""
    node = unit.run(f'cat /proc/device-tree/aliases/{ALIAS} 2>/dev/null || true').rstrip(b'\0').decode(errors='replace')
    if not node.startswith('/'):
        return None
    return unit.run(shell('cat', f'/proc/device-tree{node}/{PROPERTY}') + ' 2>/dev/null || true') or None


def address():
    """The unit's Ethernet address (six bytes): from the running kernel's tree, as the loader or the last load wrote
    it, else from the environment's ethaddr, as the loader reads it; None when neither has one."""
    found = in_tree()
    if usable(found):
        return found
    try:
        text = bootenv.decode(bootenv.read()).get('ethaddr', '')
        found = bytes.fromhex(text.replace(':', '')) if len(text) == 17 else None
    except (Refused, unit.Unreachable, ValueError):
        return None
    return found if usable(found) else None


def with_address(tree, found):
    """The image's tree with the unit's address in it, at the node its ethernet0 alias names (fdtput, as packaging
    uses); the tree as it is when it has no such alias or there is no address."""
    parsed = fdt.Tree(tree)
    node = parsed.strings('/aliases', ALIAS) if found and ('/aliases', ALIAS) in parsed.props else None
    if not node or not node[0].startswith('/'):
        return tree
    tool = shutil.which('fdtput')
    if not tool:
        raise Refused('a load writes the Ethernet address into the tree with fdtput, which is not on this computer\'s PATH')
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / 'tree.dtb'
        path.write_bytes(tree)
        subprocess.run([tool, '-t', 'bx', str(path), node[0], PROPERTY, *(f'{b:02x}' for b in found)], check=True, capture_output=True)
        return path.read_bytes()


def mounts():
    """The mounts, as /proc/mounts has them."""
    text = unit.text('cat /proc/mounts')
    rows = [line.split() for line in text.splitlines()]
    if not rows or any(len(row) != 6 for row in rows):
        raise Refused('cannot read the mounted filesystems')
    return rows


def storage(rows):
    """Those of `rows`, mounts, with a device under them."""
    return [row for row in rows if STORAGE.fullmatch(row[0])]


def read_only_volume(row):
    """Whether a mount is a UBI volume's, read-only: nothing of it is left to write."""
    return row[2] == 'ubifs' and 'ro' in row[3].split(',')


def crossing():
    """Why the supervisor's restart may not start a loaded kernel now: no supervisor, or storage it does not let go."""
    if unit.text('readlink /proc/1/exe') != SUPERVISOR:
        return [f'the first program is not {SUPERVISOR}, whose restart starts a loaded kernel']
    rows = mounts()
    places = [row[1] for row in rows]
    # It unmounts each volume once, so one under another mount stays; and a stick by its place as /proc/mounts writes
    # it, so one written with an escape (a space is \040) stays
    let_go = [] if 'recovery' in remote.words() else [place for place in VOLUMES if places.count(place) == 1]
    let_go += [place for place in places if place.startswith(STICKS) and '\\' not in place]
    left = [row[1] for row in storage(rows) if not read_only_volume(row) and row[1] not in let_go]
    return [f'mounted storage that the supervisor does not let go: {", ".join(left)}: unmount it first'] if left else []


def clean_runtime():
    """Why the NAND may not be written now: mounted storage, but for UBI volumes read-only beside the root, or the deck."""
    held = [row[1] for row in storage(mounts()) if row[1] == '/' or not read_only_volume(row)]
    problems = [f'mounted storage must be released first: {", ".join(held)}'] if held else []
    if unit.text('pidof deck || true'):
        problems.append('the deck program is running')
    return problems


def plan(image):
    """Read-only admission and controller preflight. No staging and no kexec load."""
    item = payload.inspect(image)
    before = unit.text('cat /proc/sys/kernel/random/boot_id')
    target = remote.target()
    problems = crossing()
    if item.target != target:
        problems.append(f'payload targets {item.target}, running device is {target}')
    if unit.text('cat /sys/kernel/kexec_loaded 2>/dev/null || echo absent') != '0':
        problems.append('the running kernel has no kexec, or an image is already loaded')
    if unit.text('command -v kexec || echo absent') == 'absent':
        problems.append('the running image has no kexec tool')
    need = (sum(len(part) for part in item.parts.values()) + 1023) // 1024 + 64
    short = remote.scratch(need)
    if short:
        problems.append(short)
    return dict(payload=item.record(), command_line=command_line(item.bootargs.split()), ethernet_address=address() is not None,
                boot_before=before, scratch_kib=need,
                ready=not problems, blockers=problems)


def loaded_by(image, device):
    """(the entry of the load that started `image` on this kind of controller, or None; the newest load's entry, or None).
    Only a load whose hand-over failed started nothing: one that got no answer may have been answered late."""
    newest, failed = None, False
    for entry in journal.newest(LOADS):
        if entry.get('device') != device:
            continue
        newest = newest or entry
        if entry.get('image') != image:
            continue
        if entry['verb'] == 'load FAILED' and not entry.get('handed_over'):
            failed = True
        elif entry['verb'] == 'load' and failed:
            failed = False          # the same load's beginning
        else:
            return entry, newest
    return None, newest


def running(device=None):
    """One line about what the controller runs: the image's id, how it was started and, for a load, which session made it
    and when, as far as the journal says. `device` is what the controller is (`remote.target`), asked when not given."""
    line = dict(word.partition('=')[::2] for word in remote.words())
    image, source = line.get(words.IMAGE, 'not one of ours'), line.get(words.SOURCE, '?')
    text = f'{image}, started by {source}'
    if source != 'kexec':
        return text
    try:
        load, newest = loaded_by(image, device or remote.target())
    except (Refused, unit.Unreachable, ValueError):      # a kernel that shows no tree, as the factory's
        return text
    if load:
        text = f'{image}, loaded by {load["who"]} at {load["at"]}'
    if newest is not load:
        text += f'; the last load, of {newest.get("image")}, was by {newest["who"]} at {newest["at"]} ({newest["verb"]})'
    return text


class Ended(SystemExit):
    """A signal ended the command: its status is the one a shell gives for that signal."""


ENDING = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


@contextlib.contextmanager
def ending():
    """The first signal that ends a command raises in the block, KeyboardInterrupt or Ended, and the ones after it do
    nothing; one the command's caller ignores stays ignored."""
    before = {number: handler for number in ENDING if (handler := signal.getsignal(number)) not in (signal.SIG_IGN, None)}

    def end(number, _frame):
        for name in before:
            signal.signal(name, signal.SIG_IGN)
        raise KeyboardInterrupt if number == signal.SIGINT else Ended(128 + number)
    try:
        for number in before:
            signal.signal(number, end)
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


@contextlib.contextmanager
def undisturbed():
    """A signal that ends the command waits for the end of the block: an entry is written, and known to be, or neither."""
    before = signal.pthread_sigmask(signal.SIG_BLOCK, ENDING)
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)


def load(image, say=print):
    """Validate, stage in RAM, verify bytes, load, hand over, and verify the returned image and boot ID."""
    item = payload.inspect(image)
    device = remote.target()
    say(f'the controller runs {running(device)}')
    review = plan(image)
    if not review['ready']:
        raise Refused('; '.join(review['blockers']))
    wanted, boot_before, line = item.image_id, review['boot_before'], review['command_line']
    say(f'1. the controller can load an image; this one is {wanted}')
    files = dict(kernel=item.parts['kernel'], tree=with_address(item.parts['dtb'], address()), cmdline=line.encode()) | (
        dict(root=item.parts['initrd']) if 'initrd' in item.parts else {})
    remote.stage(STAGE, files)
    initrd = [f'--initrd={STAGE}/root'] if 'root' in files else []
    say('2. kernel, device tree and root are in the controller\'s RAM, checked by SHA-256')
    unit.run(shell('kexec', '-l', f'{STAGE}/kernel', f'--dtb={STAGE}/tree', *initrd) + f' --command-line="$(cat {shell(STAGE + "/cmdline")})"', timeout=60)
    if unit.text('cat /sys/kernel/kexec_loaded') != '1':
        raise Refused('kexec did not take the image; nothing was started')
    entry = dict(image=wanted, device=device)
    begun = asked = handed_over = done = False
    with ending():
        try:
            problems = crossing()           # again: the upload took a while
            if problems:
                raise Refused('; '.join(problems))
            with undisturbed():
                journal.record('load', sha256=sha256(image), **entry)
                begun = True
            # detached, so the command returns before the running kernel goes away
            say('3. loaded; the supervisor is asked to restart: it stops the program and the services, lets the storage go '
                'and restarts into the loaded kernel')
            started, asked = time.monotonic(), True
            unit.run("nohup sh -c 'sleep 1; kill -TERM 1' >/dev/null 2>&1 &")
            handed_over = True
            unit.close()        # the shared connection ends with this kernel
            say('4. started; waiting for it to ask the router for an address and answer by name')
            now = answer(wanted, boot_before, started)
            seconds = round(time.monotonic() - started)
            with undisturbed():
                journal.record('loaded', seconds=seconds, **entry)
                done = True
            say(f'5. {wanted} answers by name, {seconds} s after the start, at an address it took by DHCP')
            return now
        except BaseException as why:
            with undisturbed():
                if begun and not done:
                    # after the hand-over, only no answer is a failure: the controller may run an image whose command was ended
                    failed = isinstance(why, unit.Unreachable if handed_over else Exception)
                    journal.failed('load FAILED' if failed else 'load ended early', handed_over=handed_over,
                                   reason=redact(f'{type(why).__name__} {why}'.rstrip()), **entry)
                # never once the restart may be under way
                if not asked or (isinstance(why, Exception) and not handed_over):
                    remote.tidy('kexec -u')
            raise


def answer(wanted, boot_before, started):
    """The command line of the controller once it answers by name as `wanted`, with a new boot id."""
    while time.monotonic() - started < START_SECONDS:
        time.sleep(3)
        try:
            # by name, whatever way the controller was reached before
            text = unit.text('cat /proc/sys/kernel/random/boot_id /proc/cmdline', timeout=10, named=True, fresh=True)
        except unit.Unreachable:
            continue
        boot_id, _, now = text.partition('\n')
        if boot_id.strip() != boot_before and f'{words.IMAGE}={wanted}' in now.split() and SOURCE in now.split():
            return now
    raise unit.Unreachable(f'no answer as {wanted} by name within {START_SECONDS} s. A power cycle returns the controller to its boot settings.')
