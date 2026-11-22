# SPDX-License-Identifier: GPL-3.0-only
"""xs: the one command of xzii-services.

    xs image add NAME FILE [--origin TEXT] [--check 'WHAT PASSED']...
    xs image check NAME 'WHAT PASSED'
    xs image rename OLD NEW
    xs image remove NAME
    xs list [--json]
    xs select NAME [--unchecked]
    xs serve [--address ADDRESS] [--port PORT]

    xs load NAME                         run an image from the catalog on the controller now, by kexec
    xs unit status                       what the controller is running
    xs unit ssh [-- COMMAND...]          a shell, or one command, on the controller
    xs bootenv show                      the boot loader's settings on the controller, and what they are
    xs bootenv plan trial|netboot|stock  what a write would change, and why each setting is there
    xs bootenv write trial|netboot|stock write them: saves what is there, erases, writes, reads back
    xs bootenv write --file BLOCK        write a saved block back: the way out

    xs lease run RESOURCE --for WHAT [--wait SECONDS] [--note KEY=VALUE]... -- COMMAND...
    xs lease hold RESOURCE --for WHAT --minutes N [--wait SECONDS]
    xs lease release RESOURCE
    xs lease status [RESOURCE] [--json]

Another program calls the installed script, `.venv/bin/xs` of this checkout, with no `uv run` in front:
`uv run` stays as a parent of what it starts, and `lease run` must be the command it becomes.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from xzii_services import catalog, lease, unit
from xzii_services.delivery import bootenv, bootloader, kexec, program, slot
from xzii_services.delivery.tftp import server
from xzii_services.image import bootloader as loader_image
from xzii_services.image import package, payload, uimage
from xzii_services.util import journal
from xzii_services.util.redact import redact
from xzii_services.util.store import store


def lease_run(args):
    notes = {}
    for item in args.note:
        key, separator, value = item.partition('=')
        if not separator or not key:
            raise SystemExit('--note takes KEY=VALUE')
        notes[key] = value
    if not args.command:
        raise SystemExit('lease run: a command follows --')
    lease.run(args.resource, args.purpose, args.command, wait=args.wait, notes=notes, until=args.until, sole=args.sole)


def lease_hold(args):
    note = lease.hold(args.resource, args.purpose, args.minutes, wait=args.wait, sole=args.sole)
    print(f'{args.resource} held: {lease.describe(note)}')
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
    held = {args.resource: lease.state(args.resource)} if args.resource else lease.status()
    if args.json:
        print(json.dumps(held, indent=2, sort_keys=True))
    else:
        for name, value in held.items():
            notes = value['holders'] if isinstance(value, dict) and 'holders' in value else [value] if value else []
            print(f'{name}: ' + (lease.described(notes) if notes else 'free'))
            for waiter in (value.get('waiting', []) if isinstance(value, dict) and 'holders' in value else lease.waiters(name)):
                print(f'  waiting: {lease.describe(waiter)}')
    return 0


def image_add(args):
    path = Path(args.file)
    if path.is_dir() or path.suffix == '.json':
        _, path = payload.read(path)
    entry = catalog.add(args.name, path, origin=args.origin, checks=args.check)
    print(f'{args.name}: {entry["bytes"]} bytes, sha256 {entry["sha256"][:12]}, {len(entry["checks"])} check(s) recorded')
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
        print(json.dumps(held, indent=2, sort_keys=True))
        return 0
    if not held['images']:
        print('no images')
    for name, entry in sorted(held['images'].items()):
        mark = '*' if name in held['selected'].values() else ' '
        checks = f'{len(entry["checks"])} check(s)' if entry['checks'] else 'UNCHECKED'
        print(f'{mark} {name}  {entry["bytes"]} bytes  {entry["sha256"][:12]}  {entry["added"][:16]}  {checks}  {entry["origin"] or ""}'.rstrip())
    for boot, loader in catalog.LOADERS.items():
        print(f'{boot}: {held["selected"].get(boot) or "nothing"} ({loader} asks for it)')
    return 0


def select(args):
    if args.clear:
        before = catalog.clear(args.name)
        print(f'{args.name}: nothing (was {before or "nothing"}); {catalog.LOADERS[args.name]} finds no file at its next boot')
        return 0
    boot, before = catalog.select(args.name, unchecked=args.unchecked)
    print(f'{boot}: {args.name} (was {before or "nothing"}); {catalog.LOADERS[boot]} fetches it at its next boot')
    return 0


def export_tftp(args):
    manifest = catalog.export(args.directory)
    for boot, entry in manifest['names'].items():
        print(f'{boot}: {entry["image"]} ({entry["format"]}, {entry["bytes"]} bytes)')
    return 0


def serve(args):
    def record(entry):
        # the client's address is never written
        shown = {key: value for key, value in entry.items() if key not in ('client', 'at')}
        journal.record('tftp transfer', **shown)
        print(json.dumps(shown, sort_keys=True), flush=True)

    print(f'serving {" and ".join(catalog.LOADERS)} on port {args.port}', flush=True)
    # When this checkout's code changes, the server starts again as the same process (so macOS's Local
    # Network permission still applies), once nothing is being sent and only if the new code imports.
    source = Path(server.__file__).resolve().parents[2]
    changed = server.changes(source)

    def idle(active):
        if not changed(active):
            return False
        if subprocess.run([sys.executable, '-c', 'import xzii_services.cli'], capture_output=True).returncode:
            print('the changed code does not import; still serving with the code this server started with', flush=True)
            return False
        return True

    server.serve(server.selection(), args.address, args.port, record, idle=idle)
    journal.record('serve restart', reason='its code changed')
    print('the code changed: starting again', flush=True)
    os.execv(sys.executable, [sys.executable, *sys.argv])


def load(args):
    """A kexec trial: nothing persistent changes and a power cycle undoes it, so no recorded check is
    needed (that gate is `select`'s, for what boots at power-on). A spec is packaged first, into the store."""
    entry = catalog.read()['images'].get(args.name)
    if entry is not None:
        wrong = catalog.problem(args.name, entry)
        if wrong:
            raise catalog.Refused(wrong)
        image, _ = payload.read(catalog.image_path(args.name))
    else:
        path = Path(args.name)
        if not path.exists():
            raise catalog.Refused(f'{args.name} is neither a catalog name nor a payload path')
        if path.suffix == '.toml':
            _, planned = package.load_spec(path)
            path = store() / 'trials' / planned['image_id']
            package.package(args.name, path)
        image, _ = payload.read(path)
    if args.plan:
        result = kexec.plan(image.data, stop_deck=args.stop_deck)
        print(redact(json.dumps(result, indent=2)))
        return 0 if result['ready'] else 1
    with lease.taken('unit', f'load {image.image_id} by kexec'):
        kexec.load(image.data, stop_deck=args.stop_deck)
    return 0


def deck(args):
    with lease.taken('unit', 'deck program: ' + ('the image\'s own' if args.back else args.file)):
        if args.back:
            program.back()
        elif args.file:
            program.run(Path(args.file).read_bytes())
        else:
            raise program.Refused('name the program to run, or --back for the image\'s own')
    return 0


def kernel_slot(args):
    if args.verb == 'plan':
        result = slot.plan(args.package, letter=args.slot)
    else:
        with lease.taken('unit', f'kernel slot {args.slot}: {args.verb} {args.package}'):
            result = slot.write(args.package, args.verb, args.slot)
    print(redact(json.dumps(result, indent=2)))
    return 0


def image_inspect(args):
    candidate = Path(args.file)
    if candidate.is_dir():
        candidate /= 'manifest.json'
    if candidate.read_bytes().lstrip().startswith(b'{') and json.loads(candidate.read_text()).get('kind') == 'nand-boot':
        _, record = loader_image.read(candidate)
        print(json.dumps(record, indent=2))
        return 0
    image, _ = payload.read(args.file)
    print(json.dumps(image.record(), indent=2))
    return 0


def loader_action(args):
    if args.verb == 'capture':
        result = bootloader.capture(args.out)
    elif args.verb == 'plan':
        result = bootloader.plan(args.package)
    elif args.verb in ('install', 'restore'):
        with lease.taken('unit', f'bootloader {args.verb} {args.package}'):
            result = bootloader.write(args.package, args.verb)
    else:
        with lease.taken('unit', f'bootloader {args.verb}'):
            result = getattr(bootloader, args.verb)(args.package, mode=args.mode)
    print(json.dumps(result, indent=2))
    return 0


def package_image(args):
    if args.plan:
        _, result = package.load_spec(args.spec)
    else:
        if not args.out:
            raise ValueError('package requires --out DIRECTORY')
        result = package.package(args.spec, args.out, mkimage=args.mkimage, dtc=args.dtc, fdtput=args.fdtput, epoch=args.epoch)
    print(json.dumps(result, indent=2))
    return 0


def unit_status(args):
    line = unit.text('cat /proc/cmdline').split()
    words = {word.partition('=')[0]: word.partition('=')[2] for word in line}
    print(f'kernel {unit.text("uname -r")}, image {words.get("xzii.image", "not one of ours")}, started by {words.get("xzii.source", "?")}')
    print('its address: ' + ('fixed, from the boot loader\'s settings' if 'xzii.utility.address' in words else 'its own, by DHCP'))
    return 0


def unit_ssh(args):
    line = unit.ssh() + args.command
    os.execvp(line[0], line)


TARGETS = {'trial': bootenv.trial, 'netboot': bootenv.netboot, 'stock': bootenv.stock}


def bootenv_show(args):
    values = bootenv.decode(bootenv.read())
    kind = bootenv.state(values)
    print(f'{len(values)} variables; this is: ' + {
        'netboot': 'netboot (every power-on: the image from the network, by DHCP)',
        'trial': 'trial (the next power-on tries the network once, then the factory boot is back)',
        'trial spent': 'trial spent (a trial ran; the factory boot is back: write netboot to keep the network boot)',
        'stock': 'stock (the factory\'s boot from NAND)',
        'other': 'other (earlier settings of ours, or changed by hand)'}[kind])
    for name, value in values.items():
        if args.all or name == 'bootcmd' or bootenv.ours(name):
            print(f'  {name}={redact(value)}')
    missing = [name for name in bootenv.KEPT if name not in values]
    print('  kept from the factory: ' + ('all of ' if not missing else '') + ', '.join(n for n in bootenv.KEPT if n in values)
          + (f'; MISSING: {", ".join(missing)}' if missing else '') + f'; ubifs_formatted={values.get("ubifs_formatted", "absent")}')
    return 0


def bootenv_plan(args):
    values = bootenv.decode(bootenv.read())
    target = TARGETS[args.target](values)
    reasons = {name: why for name, _, why in bootenv.NETBOOT}
    if args.target == 'trial':
        reasons |= {name: why for name, _, why in bootenv.TRIAL}
    lines = bootenv.changes(values, target)
    if not lines:
        print(f'the controller already holds the {args.target} settings: nothing to change')
    for sign, name, value in lines:
        print(f'{sign} {name}' + ('' if sign == '-' else f'={redact(value)}'))
        if sign != '-' and name in reasons:
            print(f'      {reasons[name]}')
    return 0


def bootenv_write(args):
    with lease.taken('unit', f'write the boot loader\'s settings ({args.file or args.target})'):
        if args.file:
            block = open(args.file, 'rb').read()
        else:
            block = bootenv.encode(TARGETS[args.target](bootenv.decode(bootenv.read())))
        kept = bootenv.write(block)
    print(f'the way back: xs bootenv write --file {kept}')
    return 0


def parser():
    top = argparse.ArgumentParser(prog='xs', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    groups = top.add_subparsers(dest='group', required=True)

    images = groups.add_parser('image', help='the images in the catalog').add_subparsers(dest='verb', required=True)
    add = images.add_parser('add', help='take a packaged image (what the boot loader fetches) into the store')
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

    inspected = images.add_parser('inspect', help='validate a FIT, legacy image or package manifest')
    inspected.add_argument('file')
    inspected.set_defaults(action=image_inspect)

    packed = groups.add_parser('package', help='package Linux from one hash-pinned TOML spec')
    packed.add_argument('spec')
    packed.add_argument('--out')
    packed.add_argument('--plan', action='store_true', help='validate inputs and print the resolved spec without packaging')
    packed.add_argument('--mkimage', default='mkimage')
    packed.add_argument('--dtc', default='dtc')
    packed.add_argument('--fdtput', default='fdtput')
    packed.add_argument('--epoch', type=int, default=0, help='reproducible image timestamp')
    packed.set_defaults(action=package_image)

    listed = groups.add_parser('list', help='every image and which is selected')
    listed.add_argument('--json', action='store_true')
    listed.set_defaults(action=list_images)

    chosen = groups.add_parser('select', help='the image the controller boots at its next power-on')
    chosen.add_argument('name', help='an image; with --clear, a boot name (xdj/boot.img or xdj/boot.itb)')
    chosen.add_argument('--unchecked', action='store_true', help='select an image with no check recorded; the journal shows it')
    chosen.add_argument('--clear', action='store_true', help='serve nothing under that boot name: its loader finds no file')
    chosen.set_defaults(action=select)

    loaded = groups.add_parser('load', help='run an image on the controller now, by kexec; nothing is written to its NAND')
    loaded.add_argument('name', help='catalog name, boot file, package directory, manifest.json, or a package spec (packaged first)')
    loaded.add_argument('--stop-deck', action='store_true', help='freeze/stop the application and unmount detached USB media; requires no block devices')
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
    for name, description in (('plan', 'read-only: where the boot partition is in the package\'s steps, from the recovery image'),
                              ('install', 'write the package\'s loader copy and FCBs: one erase block per step, raw and ECC read-back'),
                              ('restore', 'the same writer on a package that puts a captured copy back'),
                              ('arm', 'verify the package is written and stage its restart script in RAM'),
                              ('restart', 'verify the package is written and execute a named warm restart')):
        sub = loaders.add_parser(name, help=description)
        sub.add_argument('package')
        if name in ('arm', 'restart'):
            sub.add_argument('--mode', choices=('normal', 'secondary'), default='secondary')
        sub.set_defaults(action=loader_action)

    kernels = groups.add_parser('kernel', help="a kernel slot on the controller's NAND, from an xz-uboot nand-slot package").add_subparsers(dest='verb', required=True)
    for name, description in (('plan', 'read-only: what is left to write, from the recovery image'),
                              ('install', 'write a FIT package into the slot'), ('restore', 'write the stock copy back into the slot')):
        sub = kernels.add_parser(name, help=description)
        sub.add_argument('slot', choices=['a', 'b'], help='the slot the package must be for; stock loader A boots slot A at power-on')
        sub.add_argument('package')
        sub.set_defaults(action=kernel_slot)

    envs = groups.add_parser('bootenv', help="the boot loader's settings").add_subparsers(dest='verb', required=True)
    shown = envs.add_parser('show', help='what the controller holds')
    shown.add_argument('--all', action='store_true', help='every variable, not only ours')
    shown.set_defaults(action=bootenv_show)
    planned = envs.add_parser('plan', help='what a write would change, and why')
    planned.add_argument('target', choices=sorted(TARGETS))
    planned.set_defaults(action=bootenv_plan)
    written = envs.add_parser('write', help='save what is there, erase, write, read back')
    written.add_argument('target', nargs='?', choices=sorted(TARGETS))
    written.add_argument('--file', help='a saved block to write back')
    written.set_defaults(action=bootenv_write)

    exported = groups.add_parser('export-tftp', help='each boot name\'s selected image into a new directory, with a manifest')
    exported.add_argument('directory')
    exported.set_defaults(action=export_tftp)

    served = groups.add_parser('serve', help='the TFTP server: the selected image under the name the controller asks for')
    served.add_argument('--address', default='0.0.0.0', help='every address by default, which is how an ordinary process takes port 69 on macOS')
    served.add_argument('--port', type=int, default=69)
    served.set_defaults(action=serve)

    verbs = groups.add_parser('lease', help='one holder at a time for an exclusive resource').add_subparsers(dest='verb', required=True)

    run = verbs.add_parser('run', help='take the lease and become COMMAND; exit status 75 when it is held')
    run.add_argument('resource')
    run.add_argument('--for', dest='purpose', required=True, help='what the resource is wanted for')
    run.add_argument('--wait', type=float, default=0, metavar='SECONDS', help='ask for this long before giving up')
    run.add_argument('--note', action='append', default=[], metavar='KEY=VALUE', help='shown with the holder, e.g. its run directory')
    run.add_argument('--until', type=float, help=argparse.SUPPRESS)
    run.add_argument('--sole', action='store_true', help='every slot of a resource with slots, or none (the emulator for a timing case)')
    run.set_defaults(action=lease_run)

    hold = verbs.add_parser('hold', help='hold the lease across commands, for at most N minutes')
    hold.add_argument('resource')
    hold.add_argument('--for', dest='purpose', required=True)
    hold.add_argument('--minutes', type=float, required=True)
    hold.add_argument('--wait', type=float, default=0, metavar='SECONDS')
    hold.add_argument('--sole', action='store_true', help='every slot of a resource with slots, or none')
    hold.set_defaults(action=lease_hold)

    release = verbs.add_parser('release', help='end a hold')
    release.add_argument('resource')
    release.set_defaults(action=lease_release)

    status = verbs.add_parser('status', help='who holds what')
    status.add_argument('resource', nargs='?')
    status.add_argument('--json', action='store_true')
    status.set_defaults(action=lease_status)
    return top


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
    except (catalog.Refused, bootenv.Refused, kexec.Refused, program.Refused, uimage.NotAnImage, lease.Held) as refusal:
        print(f'REFUSED: {refusal}', file=sys.stderr)
        return 1
    except unit.Unreachable as problem:
        print(f'xs: {redact(str(problem))}', file=sys.stderr)
        return 1
    except (ValueError, OSError, subprocess.CalledProcessError) as problem:
        print(f'xs: {problem}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
