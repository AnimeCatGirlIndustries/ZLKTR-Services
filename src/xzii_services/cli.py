# SPDX-License-Identifier: GPL-3.0-only
"""xs: the one command of xzii-services.

    xs image add NAME FILE [--origin TEXT] [--check 'WHAT PASSED']...
    xs image check NAME 'WHAT PASSED'
    xs image rename OLD NEW
    xs image remove NAME
    xs list [--json]
    xs select NAME [--unchecked]
    xs serve [--address ADDRESS] [--port PORT]

    xs lease run RESOURCE --for WHAT [--wait SECONDS] [--note KEY=VALUE]... -- COMMAND...
    xs lease hold RESOURCE --for WHAT --minutes N [--wait SECONDS]
    xs lease release RESOURCE
    xs lease status [RESOURCE] [--json]

Another program calls the installed script, `.venv/bin/xs` of this checkout, with no `uv run` in front:
`uv run` stays as a parent of what it starts, and `lease run` must be the command it becomes.
"""
import argparse
import json
import sys

from xzii_services import catalog, lease
from xzii_services.delivery.tftp import server
from xzii_services.util import journal


def lease_run(args):
    notes = {}
    for item in args.note:
        key, separator, value = item.partition('=')
        if not separator or not key:
            raise SystemExit('--note takes KEY=VALUE')
        notes[key] = value
    if not args.command:
        raise SystemExit('lease run: a command follows --')
    lease.run(args.resource, args.purpose, args.command, wait=args.wait, notes=notes, until=args.until)


def lease_hold(args):
    note = lease.hold(args.resource, args.purpose, args.minutes, wait=args.wait)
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
    held = lease.status()
    if args.resource:
        held = {args.resource: lease.public(note) if (note := lease.holder(args.resource)) is not None else None}
    if args.json:
        print(json.dumps(held, indent=2, sort_keys=True))
    else:
        for name, note in held.items():
            print(f'{name}: ' + ('free' if note is None else lease.describe(note)))
    return 0


def image_add(args):
    entry = catalog.add(args.name, args.file, origin=args.origin, checks=args.check)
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
        mark = '*' if name == held['selected'] else ' '
        checks = f'{len(entry["checks"])} check(s)' if entry['checks'] else 'UNCHECKED'
        print(f'{mark} {name}  {entry["bytes"]} bytes  {entry["sha256"][:12]}  {entry["added"][:16]}  {checks}  {entry["origin"] or ""}'.rstrip())
    print(f'selected: {held["selected"] or "nothing"} (the controller asks for {server.BOOT_NAME})')
    return 0


def select(args):
    before = catalog.select(args.name, unchecked=args.unchecked)
    print(f'selected {args.name} (was {before or "nothing"}): the controller fetches it at its next power-on')
    return 0


def serve(args):
    def record(entry):
        # the client's address is never written
        shown = {key: value for key, value in entry.items() if key not in ('client', 'at')}
        journal.record('tftp transfer', **shown)
        print(json.dumps(shown, sort_keys=True), flush=True)

    print(f'serving the selected image as {server.BOOT_NAME} on port {args.port}', flush=True)
    server.serve(server.selection(), args.address, args.port, record)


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

    listed = groups.add_parser('list', help='every image and which is selected')
    listed.add_argument('--json', action='store_true')
    listed.set_defaults(action=list_images)

    chosen = groups.add_parser('select', help='the image the controller boots at its next power-on')
    chosen.add_argument('name')
    chosen.add_argument('--unchecked', action='store_true', help='select an image with no check recorded; the journal shows it')
    chosen.set_defaults(action=select)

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
    run.set_defaults(action=lease_run)

    hold = verbs.add_parser('hold', help='hold the lease across commands, for at most N minutes')
    hold.add_argument('resource')
    hold.add_argument('--for', dest='purpose', required=True)
    hold.add_argument('--minutes', type=float, required=True)
    hold.add_argument('--wait', type=float, default=0, metavar='SECONDS')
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
    except catalog.Refused as refusal:
        print(f'REFUSED: {refusal}', file=sys.stderr)
        return 1
    except ValueError as problem:
        print(f'xs: {problem}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
