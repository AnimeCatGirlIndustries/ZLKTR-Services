# SPDX-License-Identifier: GPL-3.0-only
"""Run an image on the controller now: kexec from the Linux image it is running.

Nothing is written to the controller's NAND, and the boot loader is not involved: a power cycle
returns the controller to whatever its boot settings say.

The image started this way gets no IP address on its command line, so it takes one by DHCP, and is
then found by its name through the router.
"""
import hashlib
import time

from xzii_services import unit
from xzii_services.image import payload
from xzii_services.util import journal

STAGE = '/tmp/xs-load'
IMAGE_WORD, SOURCE = 'xzii.image=', 'xzii.source=kexec'
# Of our own words on the running command line, the one a new image keeps: the Ethernet address to use.
KEPT = 'xzii.utility.mac='
START_SECONDS = 180


class Refused(Exception):
    """A load that is not made; the text says why."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def key(word):
    return word.partition('=')[0]


def command_line(tree_words, running):
    """The target owns its policy; only the unit identity can survive a handoff."""
    own = {key(word) for word in tree_words}
    carried = [word for word in running.split() if word.startswith(KEPT) and key(word) not in own]
    return ' '.join([word for word in tree_words if key(word) != 'xzii.source'] + carried + [SOURCE])


def image_id(tree_words):
    for word in tree_words:
        if word.startswith(IMAGE_WORD):
            return word[len(IMAGE_WORD):]
    raise Refused('the image\'s device tree carries no xzii.image word: it would not be recognisable once started')


RAM_FILESYSTEMS = {'rootfs', 'ramfs', 'tmpfs', 'devtmpfs', 'proc', 'sysfs', 'devpts', 'cgroup2', 'debugfs', 'tracefs', 'configfs'}


def clean_runtime():
    """No application restart race or mounted storage may cross the kexec boundary."""
    mounts = unit.text('cat /proc/mounts')
    blocked = [line.split()[1] for line in mounts.splitlines() if len(line.split()) >= 3 and line.split()[2] not in RAM_FILESYSTEMS]
    problems = []
    if not mounts:
        problems.append('cannot establish mounted filesystems')
    if blocked:
        problems.append('mounted storage must be cleanly released: ' + ', '.join(blocked))
    if unit.text('pidof deck || true'):
        problems.append('deck is running; its supervisor must cooperatively stop it before kexec')
    return problems


def plan(image):
    """Read-only admission and controller preflight. No staging, kexec load or lease mutation."""
    item = payload.inspect(image)
    running = unit.text('cat /proc/cmdline')
    before = unit.text('cat /proc/sys/kernel/random/boot_id')
    model = unit.text('cat /proc/device-tree/model').strip('\0')
    target = 'emulator' if '(QEMU xdj-xz)' in model else 'hardware'
    problems = clean_runtime()
    if item.target != target:
        problems.append(f'payload targets {item.target}, running device is {target}')
    if unit.text('cat /sys/kernel/kexec_loaded 2>/dev/null || echo absent') != '0':
        problems.append('the running kernel has no kexec, or an image is already loaded')
    if unit.text('command -v kexec || echo absent') == 'absent':
        problems.append('the running image has no kexec tool')
    if unit.text("awk '$2 == \"/tmp\" {print $3}' /proc/mounts") != 'tmpfs':
        problems.append('/tmp on the controller is not RAM')
    need = (sum(len(part) for part in item.parts.values()) + 1023) // 1024 + 64
    if int(unit.text("df -k /tmp | awk 'NR == 2 {print $4}'")) < need:
        problems.append(f'RAM scratch needs {need} kB')
    return dict(payload=item.record(), command_line=command_line(item.bootargs.split(), running),
                boot_before=before, scratch_kib=need, ready=not problems, blockers=problems)


def load(image, say=print):
    """Validate, stage in RAM, verify bytes, kexec and verify the returned image and boot ID."""
    item = payload.inspect(image)
    review = plan(image)
    if not review['ready']:
        raise Refused('; '.join(review['blockers']))
    kernel, tree, root = (item.parts[name] for name in ('kernel', 'dtb', 'initrd'))
    wanted, boot_before, line = item.image_id, review['boot_before'], review['command_line']
    say(f'1. the controller can load an image; this one is {wanted}')
    unit.run(f'rm -rf {STAGE} && mkdir -m 700 {STAGE}')
    for name, data in (('kernel', kernel), ('tree', tree), ('root', root), ('cmdline', line.encode())):
        unit.run(f'cat > {STAGE}/{name}', data, timeout=180)
        if unit.text(f'sha256sum {STAGE}/{name}').split()[0] != sha256(data):
            raise unit.Unreachable(f'{name} arrived on the controller with other bytes; nothing was loaded')
    say('2. kernel, device tree and root are in the controller\'s RAM, checked by SHA-256')
    unit.run(f'kexec -l {STAGE}/kernel --dtb={STAGE}/tree --initrd={STAGE}/root --command-line="$(cat {STAGE}/cmdline)"', timeout=60)
    if unit.text('cat /sys/kernel/kexec_loaded') != '1':
        raise Refused('kexec did not take the image; nothing was started')
    problems = clean_runtime()
    if problems:
        unit.run('kexec -u')
        raise Refused('; '.join(problems))
    say('3. loaded')
    journal.record('load', image=wanted, sha256=sha256(image))
    started = time.monotonic()
    # detached, so the command returns before the running kernel goes away
    unit.run("nohup sh -c 'sleep 1; kexec -e' >/dev/null 2>&1 &")
    say('4. started; waiting for it to ask the router for an address and answer by name')
    while time.monotonic() - started < START_SECONDS:
        time.sleep(3)
        try:
            # by name, whatever way the controller was reached before
            answer = unit.text('cat /proc/sys/kernel/random/boot_id /proc/cmdline', timeout=10, named=True)
        except unit.Unreachable:
            continue
        boot_id, _, now = answer.partition('\n')
        if boot_id.strip() != boot_before and IMAGE_WORD + wanted in now.split() and SOURCE in now.split():
            seconds = round(time.monotonic() - started)
            say(f'5. {wanted} answers by name, {seconds} s after the start, at an address it took by DHCP')
            journal.record('loaded', image=wanted, seconds=seconds)
            return now
    journal.record('load FAILED', image=wanted)
    raise unit.Unreachable(f'no answer as {wanted} by name within {START_SECONDS} s. A power cycle returns the controller to its boot settings.')
