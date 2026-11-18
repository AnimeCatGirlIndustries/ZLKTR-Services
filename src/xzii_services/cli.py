# SPDX-License-Identifier: GPL-3.0-only
"""xs: the one command of xzii-services.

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

from xzii_services import lease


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


def parser():
    top = argparse.ArgumentParser(prog='xs', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    groups = top.add_subparsers(dest='group', required=True)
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
    except ValueError as problem:
        print(f'xs: {problem}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
