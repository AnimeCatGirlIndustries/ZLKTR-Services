#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Compare a prepared publication with what the relay serves, and with --publish put it there and check it.

    uv run tools/relay-tftp/deploy.py --prepared DIR            # read the relay, print what would change
    uv run tools/relay-tftp/deploy.py --prepared DIR --publish  # stage, install, read back, transfer check

Without --publish nothing on the relay changes. The unit is never contacted.
Procedure, refusals and limits: docs/components/bench/spec/tftp-server.md, "Deploying".
"""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time

from tools.bench import hosts

ROOT = Path(__file__).resolve().parents[2]
# Where the service keeps things on the relay; the same values as dnsmasq.conf and install.sh.
RELAY_ROOT = '/srv/xdj-tftp'
SERVICE_FILES = {'dnsmasq.conf': '/etc/xdj-tftp.conf', 'xdj-tftp.init': '/etc/init.d/xdj-tftp'}
SERVICE = 'xdj-tftp'
SSH_SECONDS = 30
STAGE_SECONDS = 300
# Reads on the relay: every served file's hash, the service files' hashes, the service's process.
READ = f'''
set -eu
cd {RELAY_ROOT}
for f in xdj/*; do [ -f "$f" ] && sha256sum "$f"; done
sha256sum {' '.join(SERVICE_FILES.values())}
echo "pid $(ubus call service list '{{"name":"{SERVICE}"}}' | sed -n 's/.*"pid": \\([0-9]*\\).*/\\1/p' | head -n 1)"
'''


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def relay_state(ssh):
    """({path: sha256} of what the relay holds, the service's pid or None)."""
    out = subprocess.run(ssh + ['sudo -n sh -s'], input=READ.encode(), capture_output=True, check=True, timeout=SSH_SECONDS).stdout.decode()
    held, pid = {}, None
    for line in out.splitlines():
        first, _, rest = line.partition(' ')
        if first == 'pid':
            pid = int(rest) if rest.strip() else None
        else:
            held[rest.strip()] = first
    return held, pid


def compare(prepared, held):
    """What publishing would do: files to add, files already there, and reasons it must not happen."""
    add, same, refuse = [], [], []
    for name, digest in sorted(prepared['served'].items()):
        if name not in held:
            add.append(name)
        elif held[name] == digest:
            same.append(name)
        else:
            refuse.append(f'{name} is on the relay with different contents')
    for local, remote in SERVICE_FILES.items():
        if remote not in held:
            refuse.append(f'{remote} is not on the relay: the service is not installed')
        elif held[remote] != prepared['service'][local]:
            refuse.append(f'{remote} differs from the prepared {local}: changing the service is a separate, reviewed step')
    return add, same, refuse


def load(directory):
    """The prepared directory's served files and service files by hash, after checking SHA256SUMS."""
    served = {}
    for line in (directory / 'SHA256SUMS').read_text().splitlines():
        digest, name = line.split(None, 1)
        if sha256((directory / 'root' / name).read_bytes()) != digest:
            raise SystemExit(f'{name} in {directory} does not match its SHA256SUMS line')
        served[name] = digest
    manifests = [name for name in served if name.startswith('xdj/manifest-')]
    if len(manifests) != 1:
        raise SystemExit(f'{directory} must hold exactly one manifest')
    service = {name: sha256((directory / name).read_bytes()) for name in SERVICE_FILES}
    return {'served': served, 'service': service, 'manifest': directory / 'root' / manifests[0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepared', type=Path, required=True, help='a directory made by prepare.py')
    parser.add_argument('--publish', action='store_true', help='change the relay; without it only read and report')
    parser.add_argument('--out', type=Path, help='with --publish: a new directory for the record and the transfer check')
    args = parser.parse_args()
    if args.publish and (not args.out or args.out.exists()):
        parser.error('--publish needs --out, a new directory')
    prepared = load(args.prepared)
    bench = hosts.load()
    ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', bench['BENCH_RELAY_SSH']]
    held, pid = relay_state(ssh)
    add, same, refuse = compare(prepared, held)
    for name in add:
        print(f'add   {name}')
    for name in same:
        print(f'same  {name}')
    for reason in refuse:
        print(f'REFUSED: {reason}', file=sys.stderr)
    print(f'service {SERVICE}: ' + (f'running, pid {pid}' if pid else 'not running'))
    if refuse or not pid:
        return 1
    if not args.publish:
        print('nothing changed on the relay (no --publish)')
        return 0
    args.out.mkdir(parents=True)
    stage = f'/tmp/xdj-tftp-stage-{time.strftime("%Y%m%d-%H%M%S")}'
    record = {'prepared': str(args.prepared), 'manifest': prepared['manifest'].name, 'added': add, 'already_there': same,
              'stage': stage, 'pid_before': pid, 'passed': False}
    try:
        tar = subprocess.Popen(['tar', '-C', str(args.prepared), '-cf', '-', '.'], stdout=subprocess.PIPE)
        subprocess.run(ssh + [f'umask 077; mkdir {shlex.quote(stage)} && tar -xf - -C {shlex.quote(stage)}'],
                       stdin=tar.stdout, check=True, timeout=STAGE_SECONDS)
        if tar.wait() != 0:
            raise RuntimeError('tar of the prepared directory failed')
        subprocess.run(ssh + [f'sudo -n sh {shlex.quote(stage)}/install.sh {shlex.quote(stage)}'], check=True, timeout=STAGE_SECONDS)
        held, record['pid_after'] = relay_state(ssh)
        wrong = [name for name, digest in prepared['served'].items() if held.get(name) != digest]
        if wrong:
            raise RuntimeError(f'after installing, the relay does not hold: {", ".join(wrong)}')
        check = subprocess.run([sys.executable, str(ROOT / 'tests/e2e/relay_tftp/check.py'), '--manifest', str(prepared['manifest']),
                                '--out', str(args.out / 'check')])
        record['transfer_check'] = json.loads((args.out / 'check' / 'result.json').read_text())
        record['passed'] = check.returncode == 0
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        record['error'] = str(error)
        print(f'FAIL {error}', file=sys.stderr)
    finally:
        (args.out / 'deploy.json').write_text(json.dumps(record, indent=2) + '\n')
    print(('published and checked: ' if record['passed'] else 'NOT complete: ') + f'record in {args.out}/deploy.json; '
          f'the staging directory {stage} is left in the relay\'s RAM')
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
