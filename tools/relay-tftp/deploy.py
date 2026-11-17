#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Compare a prepared publication with what the relay serves, and with --publish put it there and check it.

    uv run tools/relay-tftp/deploy.py --prepared DIR            # read the relay, print what would change
    uv run tools/relay-tftp/deploy.py --prepared DIR --publish  # stage, install, hash on the relay, one block of each over TFTP
    uv run tools/relay-tftp/deploy.py --prepared DIR --select   # make the published slot image the one the unit asks for

Without --publish nothing on the relay changes. The unit is never contacted.
Procedure, refusals and limits: docs/components/bench/spec/tftp-server.md, "Deploying".
"""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import socket
import struct
import subprocess
import sys
import time

from tools.bench import hosts, unit_ssh

# Where the service keeps things on the relay; the same values as dnsmasq.conf and install.sh.
RELAY_ROOT = '/srv/xdj-tftp'
SERVICE_FILES = {'dnsmasq.conf': '/etc/xdj-tftp.conf', 'xdj-tftp.init': '/etc/init.d/xdj-tftp'}
SERVICE = 'xdj-tftp'
# Reading the relay hashes every served file on the router itself: about ten seconds for each 35 MB
# image, so the limit allows for a root full of them (2026-11-16: 30 s failed a good publication).
SSH_SECONDS = 300
STAGE_SECONDS = 300
# Reads on the relay: every served file's hash, the service files' hashes, the service's process.
READ = f'''
set -eu
cd {RELAY_ROOT}
for f in xdj/*; do [ -f "$f" ] && sha256sum "$f"; done
sha256sum {' '.join(SERVICE_FILES.values())}
echo "pid $(ubus call service list '{{"name":"{SERVICE}"}}' | sed -n 's/.*"pid": \\([0-9]*\\).*/\\1/p' | head -n 1)"
'''


# The one name a unit with the standing selection asks for, and the record beside it of which
# publication it is (bench spec, TFTP server, "The unit's selection").
SELECTED = 'xdj/boot.img'
SELECTION = 'xdj/boot.json'


# A publication and a selection are checked ON the relay (every served file's hash, read there) and by the
# first block of each file over TFTP, which shows the service answers for the name. No whole file is fetched
# back through the relay: a 35 MB read-back was in progress at its restart of 2026-11-17
# (docs/components/bench/notes/relay-restarts-2026-11-17.md). The whole transfer is the unit's own, at boot.
TFTP_PORT = 69
TFTP_BLOCK = 512
TFTP_SECONDS = 10


def tftp_first_block(host, name, port=TFTP_PORT, seconds=TFTP_SECONDS):
    """The first data block the TFTP service at host sends for name (up to 512 bytes); the transfer is then
    refused, so nothing more is sent. Raises RuntimeError when the service does not answer or answers an error."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.settimeout(seconds)
        link.sendto(b'\0\1' + name.encode() + b'\0octet\0', (host, port))
        try:
            packet, sender = link.recvfrom(4 + TFTP_BLOCK)
        except OSError as error:
            raise RuntimeError(f'the TFTP service did not answer for {name}') from error
        code, block = struct.unpack('>HH', packet[:4])
        # tell the server this transfer is over, or it sends the block again until it gives up
        link.sendto(b'\0\5\0\0' + b'checked\0', sender)
        if code != 3 or block != 1:
            raise RuntimeError(f'the TFTP service refused {name}: {packet[4:].rstrip(bytes(1)).decode(errors="replace") or code}')
        return packet[4:]


def first_blocks_wrong(host, expected, read=tftp_first_block):
    """The names, of {name: the file's first block}, that the service does not serve with that first block."""
    wrong = []
    for name, start in sorted(expected.items()):
        try:
            if read(host, name) != start:
                wrong.append(f'{name}: another first block')
        except RuntimeError as error:
            wrong.append(str(error))
    return wrong


def unpublished(record_path, manifest_name):
    """Why a publication may not be selected yet, or None: its --publish record must name this manifest and have passed."""
    if record_path is None:
        return 'no --published record given'
    try:
        record = json.loads(Path(record_path).read_text())
    except (OSError, ValueError):
        return f'{record_path} does not read as a deploy record'
    if record.get('manifest') != manifest_name:
        return 'the --published record is of another publication'
    if record.get('passed') is not True:
        return 'the publication\'s check did not pass'
    return None


# What the relay must have free, beyond the stage itself, before a publication is staged in its RAM: the
# install then writes the same bytes to flash through the page cache. The relay has about 490 MB in all.
STAGE_MARGIN_BYTES = 96 * 1024 * 1024


def stage_refusal(available_kb, stages, stage_bytes):
    """Why a publication must not be staged on the relay now, or None. Never two stages; never a stage the
    relay's free memory does not cover with the margin (two 33 MB stages preceded its restart of 2026-11-16)."""
    if stages:
        return f'a stage is already in the relay\'s RAM ({", ".join(stages)}): remove it first'
    need = stage_bytes + STAGE_MARGIN_BYTES
    if available_kb * 1024 < need:
        return (f'the relay has {available_kb // 1024} MB of memory available and this publication needs '
                f'{need // (1024 * 1024)} MB (its {stage_bytes // (1024 * 1024)} MB stage and the margin)')
    return None


def relay_memory(ssh):
    """(MemAvailable in kB, the stage directories in the relay's /tmp)."""
    out = subprocess.run(ssh + ["awk '/^MemAvailable:/ {print $2}' /proc/meminfo; ls -d /tmp/xdj-tftp-stage-* 2>/dev/null; true"],
                         capture_output=True, check=True, timeout=SSH_SECONDS).stdout.decode().split()
    return int(out[0]), out[1:]


def select_script(slot, selection):
    """What runs on the relay to point the fixed name at a published slot image: a hard link and a
    record, each put in place by rename, so a reader gets the old file or the new one, never a part."""
    record = shlex.quote(json.dumps(selection, sort_keys=True))
    return f'''set -eu
cd {RELAY_ROOT}
test -f {shlex.quote(slot)}
ln -f {shlex.quote(slot)} {SELECTED}.new
mv -f {SELECTED}.new {SELECTED}
# selecting what is already selected: both names are one file, a rename of one onto the other does
# nothing and would leave the .new name served
rm -f {SELECTED}.new
umask 022
printf '%s\\n' {record} > {SELECTION}.new
chown dnsmasq:dnsmasq {SELECTION}.new
chmod 444 {SELECTION}.new
mv -f {SELECTION}.new {SELECTION}
# on flash before this returns: a relay that restarted after a selection kept the link and an EMPTY record (2026-11-17)
sync
'''


def selection_of(prepared):
    """What boot.json says for a prepared publication: its manifest and its slot image."""
    manifest = json.loads(prepared['manifest'].read_text())
    slot = manifest['files'].get('slot-image')
    if not slot:
        raise SystemExit('the prepared publication holds no slot image to select')
    return {'manifest': 'xdj/' + prepared['manifest'].name, 'file': slot['file'], 'sha256': slot['sha256'], 'bytes': slot['bytes']}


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
    parser.add_argument('--select', action='store_true', help='change the relay: point the unit\'s fixed name at this '
                        'publication\'s slot image, which must already be published')
    parser.add_argument('--published', type=Path, help='with --select: the deploy.json of this publication\'s --publish, '
                        'which must have passed its check')
    parser.add_argument('--select-without-transfer-check', action='store_true', help='with --select: go on although the '
                        'publication\'s check is missing or failed; say why in the record of the session')
    parser.add_argument('--out', type=Path, help='with --publish or --select: a new directory for the record')
    args = parser.parse_args()
    if args.publish and args.select:
        parser.error('publish, then select: two steps, each agreed with the owner')
    if (args.publish or args.select) and (not args.out or args.out.exists()):
        parser.error('--publish and --select need --out, a new directory')
    prepared = load(args.prepared)
    bench = hosts.load()
    ssh = unit_ssh.argv('relay', bench)
    held, pid = relay_state(ssh)
    add, same, refuse = compare(prepared, held)
    for name in add:
        print(f'add   {name}')
    for name in same:
        print(f'same  {name}')
    for reason in refuse:
        print(f'REFUSED: {reason}', file=sys.stderr)
    print(f'service {SERVICE}: ' + (f'running, pid {pid}' if pid else 'not running'))
    selected = held.get(SELECTED)
    print(f'selected {SELECTED}: ' + (next((name for name, digest in sorted(held.items())
                                             if digest == selected and name not in (SELECTED,)), 'no published file')
                                       if selected else 'nothing'))
    if refuse or not pid:
        return 1
    if args.select:
        selection = selection_of(prepared)
        problem = unpublished(args.published, prepared['manifest'].name)
        if problem and not args.select_without_transfer_check:
            print(f'REFUSED: {problem}; publish and pass its check first '
                  '(or --select-without-transfer-check)', file=sys.stderr)
            return 1
        if add or held.get(selection['file']) != selection['sha256']:
            print('REFUSED: the publication is not on the relay yet; publish it first', file=sys.stderr)
            return 1
        args.out.mkdir(parents=True)
        record = {'selected': selection, 'previous_sha256': selected, 'passed': False, 'transfer_check_overridden': bool(problem)}
        try:
            subprocess.run(ssh + ['sudo -n sh -s'], input=select_script(selection['file'], selection).encode(), check=True, timeout=SSH_SECONDS)
            held, _ = relay_state(ssh)
            if held.get(SELECTED) != selection['sha256']:
                raise RuntimeError(f'{SELECTED} does not read back as the selected image')
            start = (args.prepared / 'root' / selection['file']).read_bytes()[:TFTP_BLOCK]
            wrong = first_blocks_wrong(bench['BENCH_RELAY_ADDRESS'], {SELECTED: start})
            if wrong:
                raise RuntimeError('; '.join(wrong))
            record['passed'] = True
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            record['error'] = str(error)
            print(f'FAIL {error}', file=sys.stderr)
        finally:
            (args.out / 'select.json').write_text(json.dumps(record, indent=2) + '\n')
        print(('selected, hashed on the relay and answered over TFTP: ' if record['passed'] else 'NOT complete: ') + f'{SELECTED} -> {selection["file"]}; record in {args.out}/select.json')
        return 0 if record['passed'] else 1
    if not args.publish:
        print('nothing changed on the relay (no --publish)')
        return 0
    stage_bytes = sum(path.stat().st_size for path in args.prepared.rglob('*') if path.is_file())
    available, stages = relay_memory(ssh)
    problem = stage_refusal(available, stages, stage_bytes)
    print(f'relay memory available {available // 1024} MB; stage {stage_bytes // (1024 * 1024)} MB; stages there: {len(stages)}')
    if problem:
        print(f'REFUSED: {problem}', file=sys.stderr)
        return 1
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
        blocks = {name: (args.prepared / 'root' / name).read_bytes()[:TFTP_BLOCK] for name in prepared['served']}
        wrong = first_blocks_wrong(bench['BENCH_RELAY_ADDRESS'], blocks)
        record['tftp_first_block'] = {'names': sorted(blocks), 'wrong': wrong}
        if wrong:
            raise RuntimeError('; '.join(wrong))
        record['passed'] = True
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        record['error'] = str(error)
        print(f'FAIL {error}', file=sys.stderr)
    finally:
        (args.out / 'deploy.json').write_text(json.dumps(record, indent=2) + '\n')
    # the stage is a whole copy of the publication in the relay's RAM: it is taken away whatever happened,
    # or the next publication stages beside it (two 33 MB stages preceded the relay's restart of 2026-11-16)
    removed = subprocess.run(ssh + [f'rm -rf {shlex.quote(stage)}'], capture_output=True, timeout=SSH_SECONDS).returncode == 0
    print(('published and checked: ' if record['passed'] else 'NOT complete: ') + f'record in {args.out}/deploy.json; '
          f'the staging directory {stage} ' + ('was removed from' if removed else 'is LEFT in') + ' the relay\'s RAM')
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
