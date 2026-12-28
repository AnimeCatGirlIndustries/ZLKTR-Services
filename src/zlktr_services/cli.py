# SPDX-License-Identifier: MIT
"""xs: the one command of zlktr-services.

    xs package SPEC --loader BUILD --out DIR    a FIT from a hash-pinned spec, for one loader build
    xs image add NAME FILE [--origin TEXT] [--check 'WHAT PASSED']...
    xs image check NAME 'WHAT PASSED'
    xs image rename OLD NEW
    xs image remove NAME
    xs image inspect FILE
    xs list [--json]
    xs select NAME | --clear
    xs serve [--address ADDRESS] [--port PORT]
    xs export-tftp DIRECTORY

    xs load NAME [--plan]                run an image on the controller now, by kexec
    xs deck FILE | --back                a development build of the deck program, run now
    xs unit status                       what the controller is running
    xs unit ssh [-- COMMAND...]          a shell, or one command, on the controller
    xs bootenv show [--all]              the environment on the controller: the unit's identity in it
    xs bootenv write --file BLOCK        write a saved block back: saves what is there, erases, writes, reads back

    xs bootloader capture|plan|install|restore|arm|restart ...   one loader copy, from the recovery image
    xs kernel plan|install|restore a|b PACKAGE                   one kernel slot, from the recovery image
    xs flashroot plan|install|update VOLUME | restore SAVED [--plan]   the root on the controller's own flash

    xs lease run RESOURCE --for WHAT [--wait SECONDS] [--sole|--timed] [--note KEY=VALUE]... -- COMMAND...
    xs lease hold RESOURCE --for WHAT --minutes N [--wait SECONDS] [--sole|--timed]
    xs lease release RESOURCE
    xs lease note RESOURCE KEY=VALUE...      under `lease run`: change the holder's notes; KEY= takes one out
    xs lease status [RESOURCE] [--json]      a line for each place; with RESOURCE, exit 75 when none is free
    xs lease load [--json]                   the host's 1-minute load, the limit a timed run starts under, its longest wait

Another program calls the installed script, `.venv/bin/xs` of this checkout, with no `uv run` in front:
`uv run` stays as a parent of what it starts, and `lease run` must be the command it becomes.
"""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading

from zlktr_services import catalog, lease, unit
from zlktr_services.delivery import bootenv, bootloader, flashroot, kexec, program, remote, slot
from zlktr_services.delivery.bootserver import listen as boot_listen
from zlktr_services.delivery.tftp import server
from zlktr_services.image import bootloader as loader_image
from zlktr_services.image import loader, package, payload
from zlktr_services.util import journal, render, store
from zlktr_services.util.errors import Refused
from zlktr_services.util.redact import redact


def lease_run(args):
    notes = {}
    for item in args.note:
        key, separator, value = item.partition('=')
        if not separator or not key:
            raise SystemExit('--note takes KEY=VALUE')
        notes[key] = value
    if not args.command:
        raise SystemExit('lease run: a command follows --')
    lease.run(args.resource, args.purpose, args.command, wait=args.wait, notes=notes, until=args.until, sole=args.sole,
              timed=args.timed)


def lease_hold(args):
    note = lease.hold(args.resource, args.purpose, args.minutes, wait=args.wait, sole=args.sole, timed=args.timed)
    print(f'{args.resource} held: {lease.describe(note)}')
    return 0


def lease_note(args):
    changes = {}
    for item in args.change:
        key, separator, value = item.partition('=')
        if not separator or not key:
            raise ValueError('lease note takes KEY=VALUE, or KEY= to take a key out')
        changes[key] = value or None
    notes = lease.annotate(args.resource, changes)
    print(f'{args.resource}: ' + (', '.join(f'{key} {value}' for key, value in sorted(notes.items())) or 'no notes'))
    return 0


def lease_release(args):
    try:
        note = lease.release(args.resource)
    except PermissionError as refusal:
        print(f'REFUSED: {refusal}', file=sys.stderr)
        return 1
    print(f'{args.resource} was free' if note is None else f'{args.resource} released')
    return 0


def lease_status(args):
    """Each place of each resource on a line of its own. With one resource named, the status says whether a
    run now would be given a place: 0, or the status a refused run has."""
    names = [args.resource] if args.resource else lease.resources()
    free = True
    if args.json:
        held = {name: lease.state(name) for name in names}
        print(render.document(held), end='')
        if args.resource:
            # from the document just printed, so the two cannot disagree
            value = held[args.resource]
            slotted = isinstance(value, dict) and 'holders' in value
            taken = len(value['holders']) if slotted else int(value is not None)
            queue = value['waiting'] if slotted else lease.waiters(args.resource)
            free = taken < len(lease.places(args.resource)) and not queue
    else:
        for name in names:
            lines, free = lease.report(name)
            print('\n'.join(lines))
    return 0 if free or not args.resource else lease.HELD


def lease_load(args):
    """The host's load as a timed run reads it, and the limit it starts under: for a runner's result, so no
    runner restates the limit. Takes no lease and reads no store."""
    count = lease.processors()
    reading = {'load': lease.load(), 'limit': lease.limit(count), 'processors': count, 'wait': lease.TIMED_WAIT_SECONDS}
    if not math.isfinite(reading['load']):
        raise ValueError(f"the host's load reads as {reading['load']}: not a number to compare")
    if args.json:
        print(render.document(reading), end='')
    else:
        print(f"load {reading['load']:.2f}, a timed run starts under {reading['limit']:.2f} ({reading['processors']} processors) "
              f"and waits {reading['wait']:g} s at most for it")
    return 0


def image_add(args):
    entry = catalog.add(args.name, args.file, origin=args.origin, checks=args.check)
    print(f'{args.name}: {entry["target"]} {entry["profile"]} {entry["image_id"]}, {entry["bytes"]} bytes, '
          f'sha256 {entry["sha256"][:12]}, {len(entry["checks"])} check(s) recorded')
    return 0


def image_check(args):
    catalog.check(args.name, args.what)
    print(f'{args.name}: recorded as having passed: {args.what}')
    return 0


def image_rename(args):
    catalog.rename(args.old, args.new)
    print(f'{args.old} is now {args.new}')
    return 0


def image_remove(args):
    catalog.remove(args.name)
    print(f'{args.name} removed')
    return 0


def list_images(args):
    held = catalog.read()
    if args.json:
        print(render.document(held), end='')
        return 0
    if not held['images']:
        print('no images')
    for name, entry in sorted(held['images'].items()):
        mark = '*' if name in held['selected'].values() else ' '
        checks = f'{len(entry["checks"])} check(s)' if entry['checks'] else 'UNCHECKED'
        # an image an older xs added records no inspection; its bytes are inspected when it is given out
        kind = f'{entry["target"]} {entry["profile"]}' if 'target' in entry else 'not recorded'
        print(f'{mark} {name}  {kind}  {entry["bytes"]} bytes  {entry["sha256"][:12]}  '
              f'{entry["added"][:16]}  {checks}  {entry["origin"] or ""}'.rstrip())
    print(f'{catalog.BOOT}: {held["selected"].get(catalog.BOOT) or "nothing"} (the boot loader asks for it)')
    return 0


def select(args):
    if args.clear:
        if args.name not in (None, catalog.BOOT):
            raise Refused(f'--clear takes no image: it clears {catalog.BOOT}')
        before = catalog.clear()
        print(f'{catalog.BOOT}: nothing (was {before or "nothing"}); the boot loader finds no file at its next boot')
        return 0
    if args.name is None:
        raise Refused('select needs an image')
    boot, before = catalog.select(args.name)
    print(f'{boot}: {args.name} (was {before or "nothing"}); the boot loader fetches it at its next boot')
    return 0


def export_tftp(args):
    manifest = catalog.export(args.directory)
    for boot, entry in manifest['names'].items():
        print(f'{boot}: {entry["image"]} ({entry["bytes"]} bytes)')
    return 0


def starts(argv):
    """Whether this checkout's code, as it is now, imports and takes these arguments."""
    check = 'import sys; from zlktr_services import cli; cli.parser().parse_args(sys.argv[1:])'
    try:
        done = subprocess.run([sys.executable, '-c', check, *argv], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):        # the environment is being made again: no interpreter yet
        return False
    return done.returncode == 0 and Path(sys.argv[0]).is_file()


def serve(args):
    def record(entry):
        # the client's address is never written
        shown = {key: value for key, value in entry.items() if key not in ('client', 'at')}
        journal.record('tftp transfer', **shown)
        print(json.dumps(shown, sort_keys=True), flush=True)

    # Before anything is bound: a server with no store refuses every request and can record none of
    # them, so a start without one is refused here, where whoever starts it reads why.
    where = store.store()
    try:
        chosen = catalog.selected()
        now = chosen[0] if chosen else 'nothing selected'
    except Refused as refusal:
        now = f'the selected image is refused ({refusal})'
    print(f'serving {catalog.BOOT} on port {args.port}: {now}, from the store {where}', flush=True)
    # When this checkout's code changes, the server starts again as the same process (so macOS's Local
    # Network permission still applies), once nothing is being sent and only if the new code imports and takes
    # this server's arguments.
    source = Path(server.__file__).resolve().parents[2]
    told = []
    changed = server.changes(source, (Path(sys.argv[0]), Path(sys.executable)))

    def idle(active):
        if not changed(active):
            return False
        if not starts(sys.argv[1:]):
            if not told:
                told.append(True)
                print('the changed code does not start with these arguments; still serving with the code this server started with', flush=True)
            return False
        return True

    # beside the files: the answer that tells a loader of ours where this host is (bootserver/answer.py)
    def answered(entry):
        journal.record('boot server answer', **entry)
        print(json.dumps(entry, sort_keys=True), flush=True)

    def answering():
        # The answer runs as long as the server: if it ever ends, the server says so and stops, since
        # one that served files and answered no loader would look well and boot nothing.
        try:
            boot_listen.serve(answered, threading.Event())
            reason = 'it returned'
        except BaseException as failure:  # noqa: BLE001
            reason = f'{type(failure).__name__}: {failure}'
        print(f'boot server: the answer to loaders has ended ({reason}): the server stops', flush=True)
        try:
            journal.record('boot server ended', reason=reason, passed=False)
        finally:
            os._exit(70)

    threading.Thread(target=answering, daemon=True).start()
    server.serve(server.selection(), args.address, args.port, record, idle=idle)
    journal.record('serve restart', reason='its code changed')
    print('the code changed: starting again', flush=True)
    os.execv(sys.executable, [sys.executable, *sys.argv])


def load(args):
    """A kexec trial: nothing persistent changes and a power cycle undoes it."""
    if args.name in catalog.read()['images']:
        image = catalog.fetch(args.name)
    else:
        path = Path(args.name)
        if not path.exists():
            raise Refused(f'{args.name} is neither a catalog name nor a payload path')
        image = payload.read(path)
    if args.plan:
        result = kexec.plan(image.data)
        print(redact(render.document(result)), end='')
        return 0 if result['ready'] else 1
    with lease.taken('unit', f'load {image.image_id} by kexec'):
        kexec.load(image.data)
    return 0


def deck(args):
    with lease.taken('unit', 'deck program: ' + ('the image\'s own' if args.back else args.file)):
        if args.back:
            program.back()
        elif args.file:
            program.run(Path(args.file).read_bytes())
        else:
            raise Refused('name the program to run, or --back for the image\'s own')
    return 0


def kernel_slot(args):
    if args.verb == 'plan':
        result = slot.plan(args.package, letter=args.slot)
    else:
        with lease.taken('unit', f'kernel slot {args.slot}: {args.verb} {args.package}'):
            result = slot.write(args.package, args.verb, args.slot)
    print(redact(render.document(result)), end='')
    return 0


def flash_root(args):
    if args.verb == 'plan':
        result = flashroot.plan(args.volume)
    elif args.verb == 'install':
        with lease.taken('unit', f'lay out the flash root from {Path(args.volume).name}'):
            result = flashroot.install(args.volume)
    elif args.verb == 'update':
        with lease.taken('unit', f'update the flash root\'s system volume to {Path(args.volume).name}'):
            result = flashroot.update(args.volume)
    else:
        if args.plan:
            result = flashroot.restore(args.saved, plan=True)
        else:
            with lease.taken('unit', f'restore the flash root from {Path(args.saved).name}'):
                result = {'restored': flashroot.restore(args.saved)}
    print(redact(render.document(result)), end='')
    return 0


def image_inspect(args):
    candidate = Path(args.file)
    if candidate.is_dir():
        candidate /= 'manifest.json'
    if candidate.read_bytes().lstrip().startswith(b'{') and json.loads(candidate.read_text()).get('kind') == 'nand-boot':
        _, record = loader_image.read(candidate)
        print(render.document(record), end='')
        return 0
    print(render.document(payload.read(args.file).record()), end='')
    return 0


def loader_action(args):
    if args.verb == 'capture':
        result = bootloader.capture(args.out)
    elif args.verb == 'plan':
        result = bootloader.plan(args.package, writer=args.writer)
    elif args.verb in ('install', 'restore'):
        with lease.taken('unit', f'bootloader {args.verb} {args.package}'):
            result = bootloader.write(args.package, args.verb, writer=args.writer)
    else:
        with lease.taken('unit', f'bootloader {args.verb}'):
            result = getattr(bootloader, args.verb)(args.package, mode=args.mode)
    print(render.document(result), end='')
    return 0


def package_image(args):
    if args.plan:
        _, result = package.load_spec(args.spec, loader.read(args.loader))
    else:
        if not args.out:
            raise Refused('package requires --out DIRECTORY')
        result = package.package(args.spec, args.out, build=args.loader, fdtput=args.fdtput, epoch=args.epoch)
    print(render.document(result), end='')
    return 0


def unit_status(args):
    words = {word.partition('=')[0]: word.partition('=')[2] for word in remote.words()}
    print(f'kernel {unit.text("uname -r")}, image {words.get("zlktr.image", "not one of ours")}, started by {words.get("zlktr.source", "?")}')
    return 0


def unit_ssh(args):
    line = unit.ssh() + args.command
    os.execvp(line[0], line)


def bootenv_show(args):
    values = bootenv.decode(bootenv.read())
    print(f'{len(values)} variables')
    for name, value in values.items():
        if args.all or name in bootenv.KEPT:
            print(f'  {name}={redact(value)}')
    missing = [name for name in bootenv.KEPT if name not in values]
    print('  kept from the factory: ' + ('all of ' if not missing else '') + ', '.join(n for n in bootenv.KEPT if n in values)
          + (f'; MISSING: {", ".join(missing)}' if missing else '') + f'; ubifs_formatted={values.get("ubifs_formatted", "absent")}')
    return 0


def bootenv_write(args):
    with lease.taken('unit', f'write the environment ({args.file})'):
        kept = bootenv.write(open(args.file, 'rb').read())
    print(f'the way back: xs bootenv write --file {kept}')
    return 0


def parser():
    top = argparse.ArgumentParser(prog='xs', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    groups = top.add_subparsers(dest='group', required=True)

    images = groups.add_parser('image', help='the images in the catalog').add_subparsers(dest='verb', required=True)
    add = images.add_parser('add', help='take a packaged image into the store: its boot file, its directory or its manifest')
    add.add_argument('name')
    add.add_argument('file')
    add.add_argument('--origin', help='where it came from: a commit, a build key')
    add.add_argument('--check', action='append', default=[], metavar='WHAT', help='what it has passed, in your words; may repeat')
    add.set_defaults(action=image_add)
    checked = images.add_parser('check', help='record that an image passed something')
    checked.add_argument('name')
    checked.add_argument('what')
    checked.set_defaults(action=image_check)
    renamed = images.add_parser('rename', help='give an image another name; a selection follows it')
    renamed.add_argument('old')
    renamed.add_argument('new')
    renamed.set_defaults(action=image_rename)
    removed = images.add_parser('remove', help='take an image out; not the selected one')
    removed.add_argument('name')
    removed.set_defaults(action=image_remove)

    inspected = images.add_parser('inspect', help='validate a FIT or package manifest')
    inspected.add_argument('file')
    inspected.set_defaults(action=image_inspect)

    packed = groups.add_parser('package', help='package Linux from one hash-pinned TOML spec')
    packed.add_argument('spec')
    packed.add_argument('--out')
    packed.add_argument('--plan', action='store_true', help='validate inputs and print the resolved spec without packaging')
    packed.add_argument('--loader', type=Path, required=True, help='the loader build to package for: its directory '
                        '(the build store\'s loader/ID, or a build directory for xz-uboot\'s suites)')
    packed.add_argument('--fdtput', default='fdtput')
    packed.add_argument('--epoch', type=int, default=0, help='reproducible image timestamp')
    packed.set_defaults(action=package_image)

    listed = groups.add_parser('list', help='every image and which is selected')
    listed.add_argument('--json', action='store_true')
    listed.set_defaults(action=list_images)

    chosen = groups.add_parser('select', help='the image the controller boots at its next power-on')
    chosen.add_argument('name', nargs='?', help='an image')
    chosen.add_argument('--clear', action='store_true', help='serve nothing under the boot name: the loader finds no file')
    chosen.set_defaults(action=select)

    loaded = groups.add_parser('load', help='run an image on the controller now, by kexec; nothing is written to its NAND')
    loaded.add_argument('name', help='catalog name, boot file, package directory, or manifest.json')
    loaded.add_argument('--plan', action='store_true', help='read-only controller preflight; no upload or kexec')
    loaded.set_defaults(action=load)

    decked = groups.add_parser('deck', help='run a development build of the deck program on the controller now: no kexec')
    decked.add_argument('file', nargs='?', help='the program, built for the controller')
    decked.add_argument('--back', action='store_true', help="the image's own program again")
    decked.set_defaults(action=deck)

    units = groups.add_parser('unit', help='the controller').add_subparsers(dest='verb', required=True)
    units.add_parser('status', help='what it is running').set_defaults(action=unit_status)
    units.add_parser('ssh', help='a shell or one command on it (after --)').set_defaults(action=unit_ssh)

    loaders = groups.add_parser('bootloader', help='capture the NAND\'s boot regions, write one loader copy from an xz-uboot nand-boot package, prepare a named warm restart').add_subparsers(dest='verb', required=True)
    captured = loaders.add_parser('capture', help='read boot, environment and both kernel slots twice into a new private directory')
    captured.add_argument('--out', required=True)
    captured.set_defaults(action=loader_action)
    for name, description in (('plan', 'read-only: where the boot partition is in the package\'s steps, from the recovery image, or for copy 1 a release'),
                              ('install', 'write the package\'s loader copy and FCBs: one erase block per step, raw and ECC read-back'),
                              ('restore', 'the same writer on a package that puts a captured copy back'),
                              ('arm', 'verify the package is written and stage its restart script in RAM'),
                              ('restart', 'verify the package is written and execute a named warm restart')):
        sub = loaders.add_parser(name, help=description)
        sub.add_argument('package')
        if name in ('arm', 'restart'):
            sub.add_argument('--mode', choices=('normal', 'secondary'), default='secondary')
        else:
            sub.add_argument('--writer', help='the recovery build\'s block writer on this host: for copy 1 from a running release, which has none')
        sub.set_defaults(action=loader_action)

    flash = groups.add_parser('flashroot', help="the root on the controller's own flash, from the recovery image").add_subparsers(dest='verb', required=True)
    for name, description in (('plan', 'read-only: the partition against the layout, its bad blocks, the tools, the image, and install or update'),
                              ('install', 'a chip not laid out: save the partition, then ubiformat, the volumes and the system image, read back'),
                              ('update', 'a laid-out chip: save the system volume, write the image into it alone, read back; config and data kept')):
        sub = flash.add_parser(name, help=description)
        sub.add_argument('volume', help='a system-volume store entry (zlktr-xz\'s: its directory, with the layout in its manifest)')
        sub.set_defaults(action=flash_root)
    back = flash.add_parser('restore', help='the way back from a recorded save (an install\'s, the whole partition; an update\'s, the system '
                            'volume) or from a whole-NAND snapshot (the partition\'s span of it)')
    back.add_argument('saved', help='a save an install, update or restore recorded (its directory under store/flashroot/, or its file), '
                      'or a snapshot\'s directory (with snapshot.json)')
    back.add_argument('--plan', action='store_true', help='everything up to the first write, and what it would write; takes no lease')
    back.set_defaults(action=flash_root)
    kernels = groups.add_parser('kernel', help="a kernel slot on the controller's NAND, from an xz-uboot nand-slot package").add_subparsers(dest='verb', required=True)
    for name, description in (('plan', 'read-only: what is left to write, from the recovery image'),
                              ('install', 'write a FIT package into the slot'), ('restore', 'write the stock copy back into the slot')):
        sub = kernels.add_parser(name, help=description)
        sub.add_argument('slot', choices=['a', 'b'], help='the slot the package must be for')
        sub.add_argument('package')
        sub.set_defaults(action=kernel_slot)

    envs = groups.add_parser('bootenv', help="the environment partition: the unit's identity").add_subparsers(dest='verb', required=True)
    shown = envs.add_parser('show', help='what the controller holds')
    shown.add_argument('--all', action='store_true', help='every variable, not only the identity and the kept ones')
    shown.set_defaults(action=bootenv_show)
    written = envs.add_parser('write', help='a saved block back: save what is there, erase, write, read back')
    written.add_argument('--file', required=True, help='a saved block to write back')
    written.set_defaults(action=bootenv_write)

    exported = groups.add_parser('export-tftp', help='each boot name\'s selected image into a new directory, with a manifest')
    exported.add_argument('directory')
    exported.set_defaults(action=export_tftp)

    served = groups.add_parser('serve', help='the TFTP server: the selected image under the name the controller asks for')
    served.add_argument('--address', default='0.0.0.0', help='every address by default, which is how an ordinary process takes port 69 on macOS')
    served.add_argument('--port', type=int, default=69)
    served.set_defaults(action=serve)

    verbs = groups.add_parser('lease', help='one holder at a time for an exclusive resource').add_subparsers(dest='verb', required=True)

    run = verbs.add_parser('run', help='take the lease and become COMMAND; exit status 75 when nothing was run: it is held, a disk has too little room, or for --timed the host is not quiet')
    run.add_argument('resource')
    run.add_argument('--for', dest='purpose', required=True, help='what the resource is wanted for')
    run.add_argument('--wait', type=float, default=0, metavar='SECONDS', help='ask for this long before giving up')
    run.add_argument('--note', action='append', default=[], metavar='KEY=VALUE', help='shown with the holder, e.g. its run directory')
    run.add_argument('--until', type=float, help=argparse.SUPPRESS)
    run.add_argument('--sole', action='store_true', help='every slot of a resource with slots, or none')
    run.add_argument('--timed', action='store_true', help='the emulator for a run that asserts a time: alone, and only once the host is quiet')
    run.set_defaults(action=lease_run)

    hold = verbs.add_parser('hold', help='hold the lease across commands, for at most N minutes')
    hold.add_argument('resource')
    hold.add_argument('--for', dest='purpose', required=True)
    hold.add_argument('--minutes', type=float, required=True)
    hold.add_argument('--wait', type=float, default=0, metavar='SECONDS')
    hold.add_argument('--sole', action='store_true', help='every slot of a resource with slots, or none')
    hold.add_argument('--timed', action='store_true', help='as for run')
    hold.set_defaults(action=lease_hold)

    note = verbs.add_parser('note', help="change the notes of the lease this command runs under: what status shows with its holder")
    note.add_argument('resource')
    note.add_argument('change', nargs='+', metavar='KEY=VALUE', help='KEY= takes the key out')
    note.set_defaults(action=lease_note)

    release = verbs.add_parser('release', help='end a hold')
    release.add_argument('resource')
    release.set_defaults(action=lease_release)

    status = verbs.add_parser('status', help='who holds what')
    status.add_argument('resource', nargs='?')
    status.add_argument('--json', action='store_true')
    status.set_defaults(action=lease_status)

    loaded = verbs.add_parser('load', help="the host's 1-minute load and the limit a timed run starts under")
    loaded.add_argument('--json', action='store_true')
    loaded.set_defaults(action=lease_load)
    return top


# What every verb exits with: 0 done; 1 refused (nothing changed, or stopped before changing anything, its text says
# why); 2 a usage error or an unexpected failure; 3 the controller did not answer; 75 nothing was run: a lease
# another holds, or from `lease run` a disk with too little room or, for a timed run, a host that is not quiet.
EXIT = {'refused': 1, 'failed': 2, 'unreachable': 3, 'held': lease.HELD}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # everything after the first `--` is another program's command line, not ours to parse
    command = []
    if '--' in argv:
        split = argv.index('--')
        argv, command = argv[:split], argv[split + 1:]
    args = parser().parse_args(argv)
    args.command = command
    try:
        return args.action(args)
    except Refused as refusal:
        print(f'REFUSED: {refusal}', file=sys.stderr)
        return EXIT['refused']
    except lease.Held as held:
        print(f'HELD: {held}', file=sys.stderr)
        return EXIT['held']
    except unit.Unreachable as problem:
        print(f'xs: {redact(str(problem))}', file=sys.stderr)
        return EXIT['unreachable']
    except (ValueError, OSError, subprocess.CalledProcessError) as problem:
        print(f'xs: {problem}', file=sys.stderr)
        return EXIT['failed']


if __name__ == '__main__':
    sys.exit(main())
