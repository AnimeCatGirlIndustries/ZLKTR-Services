#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Start a built kernel, device tree and root image from the running utility with kexec.

    uv run tools/bench/kexec_load.py --out DIR           # check the inputs and the unit; change nothing
    uv run tools/bench/kexec_load.py --out DIR --load    # put them in the unit's RAM, start them, verify

Nothing is written to the unit's NAND or boot environment and the relay is only a jump host.
Procedure, identification and limits: docs/components/bench/spec/utility-image.md, "The next kernel by kexec".
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from images.cmdline import merged
from images.identity import WORD, image_id
from tools.bench import hosts
from tools.build import stamps

ROOT = Path(__file__).resolve().parents[2]
# Where the files go on the unit: its RAM scratch (images/utility/init.sh).
STAGE = '/tmp/xzii-kexec'
# The words this tool owns on the kernel command line; a U-Boot trial's marker does not outlive a kexec.
OWNED = (WORD, 'xzii.source=', 'xzii.trial=')
SOURCE = 'xzii.source=kexec'
ROLES = ('kernel', 'tree', 'root')
SSH_OPTIONS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'ControlMaster=no', '-o', 'ControlPath=none',
               '-o', 'StrictHostKeyChecking=accept-new', '-o', 'LogLevel=ERROR']
COMMAND_SECONDS = 30
TRANSFER_SECONDS = 180
START_SECONDS = 120
MAC = re.compile(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def command_line(running, image, tree):
    """The command line a load starts with: the new tree's own words (its scheduling policy), then
    what the running line carries that the tree does not set, then this load's identity."""
    kept = [word for word in running.split() if not word.startswith(OWNED)]
    return ' '.join(merged(tree, kept) + [WORD + image, SOURCE])


def ours(running):
    """Whether a command line is one of our images': it names an image id, or an earlier trial's marker."""
    return any(word.startswith((WORD, 'xzii.trial=')) for word in running.split())


def started_by_this_load(answer, image, boot_before):
    """Whether an answer (the boot id, then the command line) is from the kernel this load started: another
    boot than the one that was asked, naming this image and kexec. The same image loaded again has the same id."""
    boot_id, _, line = answer.partition('\n')
    words = line.split()
    return bool(boot_id.strip()) and boot_id.strip() != boot_before and WORD + image in words and SOURCE in words


def redact(text):
    """Records and reports carry no Ethernet address (bench spec, Bench hosts)."""
    return MAC.sub('<mac>', text)


def built(record, build, path, data):
    """Refuse an input the build manifest does not name with these bytes, or whose build is not current."""
    try:
        name = path.resolve().relative_to(build.resolve()).as_posix()
    except ValueError:
        raise SystemExit(f'{path} is not under {build}: inputs come from the build the manifest records')
    entries = [e for e in record['artifacts'] if e['path'] == name]
    if not entries or entries[0]['sha256'] != sha256(data):
        raise SystemExit(f'{name} is not what the build manifest names: run make manifest after building')
    if entries[0].get('state') != stamps.CURRENT:
        raise SystemExit(f'{name} is {entries[0].get("state")} in the build manifest: rebuild it through make')


class Target:
    """A utility image reached over SSH. Its host key is new at every boot, so each boot gets its own file."""

    def __init__(self, destination, out):
        self.destination, self.out, self.boot = list(destination), out, 0

    def known_hosts(self):
        return self.out / f'known_hosts-{self.boot}'

    def forget_host(self):
        self.known_hosts().unlink(missing_ok=True)

    def ssh(self):
        return ['ssh'] + SSH_OPTIONS + ['-o', f'UserKnownHostsFile={self.known_hosts()}'] + self.destination

    def run(self, command, data=None, timeout=COMMAND_SECONDS, check=True):
        try:
            result = subprocess.run(self.ssh() + [command], input=data, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            if check:
                raise
            # a probe of a machine that is not up yet: no answer is an answer
            return subprocess.CompletedProcess(command, 255, b'', b'')
        if check and result.returncode:
            raise RuntimeError(f'on the unit, `{command}` failed: {result.stderr.decode(errors="replace").strip()}')
        return result.stdout.decode(errors='replace').strip() if check else result


def unit_target(bench, out):
    return Target(['-J', bench['BENCH_RELAY_SSH'], 'root@' + bench['BENCH_TFTP_CLIENT']], out)


def read_inputs(paths, manifest):
    """{role: {'path', 'data', 'bytes', 'sha256'}} after checking each against the build manifest."""
    if not manifest.is_file():
        raise SystemExit(f'{manifest} is missing: run make manifest after building')
    record_bytes = manifest.read_bytes()
    record = json.loads(record_bytes)
    files = {}
    for role in ROLES:
        data = paths[role].read_bytes()
        built(record, manifest.parent, paths[role], data)
        files[role] = {'path': paths[role], 'data': data, 'bytes': len(data), 'sha256': sha256(data)}
    return files, {'source': record['source'], 'manifest_sha256': sha256(record_bytes)}


def survey(target):
    """What the running image is and whether it can start another: read only."""
    state = {'uname': target.run('uname -a'), 'cmdline': target.run('cat /proc/cmdline'),
             'boot_id': target.run('cat /proc/sys/kernel/random/boot_id'),
             'kexec_loaded': target.run('cat /sys/kernel/kexec_loaded 2>/dev/null || echo absent'),
             'kexec_tool': target.run('command -v kexec || echo absent'),
             'scratch': target.run("awk '$2 == \"/tmp\" {print $3}' /proc/mounts"),
             'scratch_free_kb': int(target.run("df -k /tmp | awk 'NR == 2 {print $4}'"))}
    state['refusals'] = [reason for wrong, reason in (
        (state['kexec_loaded'] == 'absent', 'the running kernel has no kexec (CONFIG_KEXEC)'),
        (state['kexec_tool'] == 'absent', 'the running root has no kexec tool'),
        (state['scratch'] != 'tmpfs', '/tmp is not RAM'),
        (not ours(state['cmdline']),
         'the running image is not one of ours (no xzii marker on its command line)'),
    ) if wrong]
    return state


def load(target, files, record, log=print):
    """Stage, check, load and start; returns once the new kernel answers with this load's identity."""
    image = record['image']
    line = command_line(record['before']['cmdline'], image, files['tree']['data'])
    need_kb = sum(f['bytes'] for f in files.values()) // 1024 + 64
    if record['before']['scratch_free_kb'] < need_kb:
        raise RuntimeError(f'the unit has {record["before"]["scratch_free_kb"]} kB of scratch, {need_kb} needed')
    started = time.monotonic()
    target.run(f'rm -rf {STAGE} && mkdir -m 700 {STAGE}')
    for role in ROLES:
        target.run(f'cat > {STAGE}/{role}', files[role]['data'], timeout=TRANSFER_SECONDS)
        held = target.run(f'sha256sum {STAGE}/{role}').split()[0]
        if held != files[role]['sha256']:
            raise RuntimeError(f'{role} arrived with other bytes; nothing was loaded')
    record['seconds'] = {'transfer': round(time.monotonic() - started, 1)}
    target.run(f'cat > {STAGE}/cmdline', line.encode())
    target.run(f'kexec -l {STAGE}/kernel --dtb={STAGE}/tree --initrd={STAGE}/root '
               f'--command-line="$(cat {STAGE}/cmdline)"')
    if target.run('cat /sys/kernel/kexec_loaded') != '1':
        raise RuntimeError('kexec reported no loaded image; nothing was started')
    log(f'loaded {image}; starting it')
    started = time.monotonic()
    # detached, so the SSH command returns before the kernel goes away
    target.run("nohup sh -c 'sleep 1; kexec -e' >/dev/null 2>&1 &")
    record['started'] = True
    target.boot += 1
    deadline = started + START_SECONDS
    while time.monotonic() < deadline:
        time.sleep(1)
        # The old kernel answers for a moment after the start is asked for. A probe that reaches it
        # would pin its host key, and the new kernel's would then be refused for good: so no key is
        # kept until an answer carries this load's identity.
        target.forget_host()
        answer = target.run('cat /proc/sys/kernel/random/boot_id /proc/cmdline', timeout=8, check=False)
        if answer.returncode == 0 and started_by_this_load(answer.stdout.decode(errors='replace'), image, record['before']['boot_id']):
            record['seconds']['start'] = round(time.monotonic() - started, 1)
            record['after'] = {'uname': target.run('uname -a'), 'cmdline': redact(target.run('cat /proc/cmdline'))}
            return
    raise RuntimeError(f'no kernel answered as {image} within {START_SECONDS} s: the unit may be stopped; '
                       'a power cycle returns it to its saved boot selection')


def run(target, files, build, out, do_load, log=print):
    """The whole procedure against any target; writes load.json under out. True when it did what was asked."""
    record = {'image': image_id(*(files[role]['data'] for role in ROLES)), 'build': build, 'started': False, 'passed': False,
              'files': {role: {'path': str(f['path']), 'bytes': f['bytes'], 'sha256': f['sha256']} for role, f in files.items()}}
    try:
        record['before'] = survey(target)
        for reason in record['before']['refusals']:
            log(f'REFUSED: {reason}')
        if not record['before']['refusals']:
            if do_load:
                load(target, files, record, log)
            record['passed'] = True
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        record['error'] = redact(str(error))
        log(f'FAIL {record["error"]}')
    finally:
        if 'before' in record:
            record['before']['uname'], record['before']['cmdline'] = redact(record['before']['uname']), redact(record['before']['cmdline'])
        (out / 'load.json').write_text(json.dumps(record, indent=2) + '\n')
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    build = ROOT / 'build'
    parser.add_argument('--kernel', type=Path, default=build / 'kernel/test/zImage')
    parser.add_argument('--tree', type=Path, default=build / 'kernel/test/imx6q-xdj-xz.dtb', help='the hardware device tree')
    parser.add_argument('--root', type=Path, default=build / 'rootfs/utility/initramfs.cpio.gz')
    parser.add_argument('--manifest', type=Path, default=build / 'manifest.json')
    parser.add_argument('--out', type=Path, required=True, help='a new directory for the record')
    parser.add_argument('--load', action='store_true', help='stage, load and start; without it only read and report')
    args = parser.parse_args()
    if args.out.exists():
        parser.error('--out must be new')
    files, source = read_inputs({'kernel': args.kernel, 'tree': args.tree, 'root': args.root}, args.manifest)
    args.out.mkdir(parents=True, mode=0o700)
    record = run(unit_target(hosts.load(), args.out), files, source, args.out, args.load)
    if record['passed'] and args.load:
        print(f'running {record["image"]} (commit {source["source"]["commit"][:12]}): transfer '
              f'{record["seconds"]["transfer"]} s, start {record["seconds"]["start"]} s; record in {args.out}/load.json')
    elif record['passed']:
        print(f'ready to load {record["image"]}; the unit was only read (no --load)')
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
