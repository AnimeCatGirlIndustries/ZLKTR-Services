#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Hash-check the real relay TFTP service and, optionally, boot the fetched utility in QEMU.

Without --controller nothing connects to the unit. With it, the unit fetches each kernel
image into a fresh temporary RAM directory. No reboot, environment write or flash operation. Procedure and qualification boundary:
docs/components/bench/spec/tftp-server.md.
"""
import argparse
import hashlib
import ipaddress
import json
from pathlib import Path, PurePosixPath
import shlex
import subprocess
import sys
import time

from emulator import launch
from tools.bench import hosts

ROOT = Path(__file__).resolve().parents[3]
# A transfer's limit follows its size: the slowest rate seen to the bench host is about 29 kB a second
# (2026-11-15, its wireless leg; 512-byte blocks), so the floor is half that, and never under 90 seconds.
SLOWEST_BYTES_A_SECOND = 15_000
TRANSFER_SECONDS = 90


def transfer_seconds(size):
    """How long a transfer of this many bytes may take before it counts as failed."""
    return max(TRANSFER_SECONDS, size // SLOWEST_BYTES_A_SECOND + 30)
# the roles a unit would load: with --controller each one the manifest holds is fetched into its RAM
CONTROLLER_ROLES = ('stock-kernel', 'utility-kernel', 'slot-image')
UTILITY_ROLES = ('utility-kernel', 'emulator-tree', 'utility-root')
REMOTE = r'''
set -eu
test "$(awk '$2 == "/dev/shm" { print $3 }' /proc/mounts)" = tmpfs
scratch=$(mktemp -d /dev/shm/xdj-tftp.XXXXXX)
trap 'rm -f "$scratch/image"; rmdir "$scratch"' EXIT
trap 'exit 1' HUP INT TERM
tftp -g -r "$1" -l "$scratch/image" "$2"
cat "$scratch/image"
'''


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True, help='trusted local prepared manifest')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--controller', action='store_true',
                        help='also fetch the kernel images on the unit, into RAM, over SSH (BENCH_UNIT_SSH)')
    parser.add_argument('--boot-utility', action='store_true', help='needs a publication that holds the utility set')
    parser.add_argument('--qemu', type=Path, default=launch.QEMU)
    parser.add_argument('--identity', type=Path)
    args = parser.parse_args()
    bench = hosts.load()
    args.server = ipaddress.IPv4Address(bench['BENCH_RELAY_ADDRESS'])
    unit = bench['BENCH_UNIT_SSH']
    if args.out.exists():
        parser.error('--out must be new')
    manifest = json.loads(args.manifest.read_text())
    files = manifest['files']
    for entry in files.values():
        path = PurePosixPath(entry['file'])
        if path.parts != ('xdj', path.name) or not path.name or any(c.isspace() for c in str(path)):
            parser.error('manifest filenames must be xdj/<basename>')
    if args.boot_utility and not all(role in files for role in UTILITY_ROLES):
        parser.error('--boot-utility needs a publication that holds the utility set')
    args.out.mkdir(parents=True)
    checks = []
    fetched = {}
    result = {'server': str(args.server), 'controller': unit if args.controller else 'not contacted',
              'manifest_sha256': sha256(args.manifest.read_bytes()), 'checks': checks,
              'passed': False,
              'boundary': 'Real TFTP transfers to this host and stock Linux RAM. '
                          'Optional QEMU run starts fetched Linux directly with emulator DT and virtio. '
                          'No U-Boot TFTP, physical reboot, NAND write, physical FEC-driver or 3D-rendering qualification.'}
    ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', unit]

    def record(role, route, data, seconds):
        expected = files[role]
        row = {'role': role, 'route': route, 'file': expected['file'], 'bytes': len(data),
               'sha256': sha256(data), 'seconds': round(seconds, 3)}
        row['passed'] = row['bytes'] == expected['bytes'] and row['sha256'] == expected['sha256']
        checks.append(row)
        print(('PASS' if row['passed'] else 'FAIL') + f' {route}: {role}, {len(data)} bytes, {seconds:.2f}s', flush=True)
        if not row['passed']:
            raise RuntimeError(f'{route}: {role} differs from the prepared manifest')

    try:
        if args.controller:
            before = subprocess.run(ssh + ['fw_printenv bootcmd kernel_bank rootfs'],
                                    check=True, capture_output=True, timeout=15).stdout
        for role, entry in files.items():
            target = args.out / PurePosixPath(entry['file']).name
            start = time.monotonic()
            subprocess.run(['curl', '--fail', '--silent', '--show-error', '--noproxy', '*',
                            '--proto', '=tftp', '--max-time', str(transfer_seconds(entry['bytes'])), '--output', str(target),
                            f'tftp://{args.server}/{entry["file"]}'], check=True, timeout=transfer_seconds(entry['bytes']) + 5)
            record(role, 'relay-to-host', target.read_bytes(), time.monotonic() - start)
            fetched[role] = target.resolve()
        # The controller has no sha256sum: return the bytes over SSH and hash them here.
        # The transfers are separate, so RAM use stays below the largest image's size.
        for role in [r for r in CONTROLLER_ROLES if r in files] if args.controller else []:
            start = time.monotonic()
            command = shlex.join(['sh', '-s', '--', files[role]['file'], str(args.server)])
            got = subprocess.run(ssh + [command], input=REMOTE.encode(), capture_output=True,
                                 check=True, timeout=TRANSFER_SECONDS)
            record(role, 'relay-to-controller-ram', got.stdout, time.monotonic() - start)
        if args.controller:
            after = subprocess.run(ssh + ['fw_printenv bootcmd kernel_bank rootfs'],
                                   check=True, capture_output=True, timeout=15).stdout
            result['controller_boot_selection'] = {'before': before.decode(), 'after': after.decode()}
            if before != after:
                raise RuntimeError('controller boot selection changed during the transfer check')
        if args.boot_utility:
            command = [sys.executable, str(ROOT / 'tests/e2e/utility_image/check.py'),
                       '--out', str(args.out / 'utility'), '--qemu', str(args.qemu.resolve()),
                       '--kernel', str(fetched['utility-kernel']), '--dtb', str(fetched['emulator-tree']),
                       '--initrd', str(fetched['utility-root'])]
            if args.identity:
                command += ['--identity', str(args.identity.resolve())]
            subprocess.run(command, check=True, timeout=180)
            result['utility'] = json.loads((args.out / 'utility/result.json').read_text())
            if not result['utility']['passed']:
                raise RuntimeError('utility check failed')
        result['passed'] = True
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        result['error'] = str(error)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            result['stderr'] = error.stderr.decode(errors='replace')
        print(f'FAIL {error}', file=sys.stderr)
    finally:
        (args.out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
