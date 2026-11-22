# SPDX-License-Identifier: GPL-3.0-only
"""Run an image on the controller now: kexec from the Linux image it is running.

Nothing is written to the controller's NAND, and the boot loader is not involved: a power cycle
returns the controller to whatever its boot settings say.

The image started this way gets no IP address on its command line, so it takes one by DHCP, and is
then found by its name through the router.
"""
import hashlib
import re
import time

from xzii_services import unit
from xzii_services.delivery import quiesce
from xzii_services.image import payload
from xzii_services.util import journal

STAGE = '/tmp/xs-load'
IMAGE_WORD, SOURCE = 'xzii.image=', 'xzii.source=kexec'
# The Ethernet address a new image is told: the one the running interface has, which the loader gave it.
# The modern kernels take it from their tree; the stock 3.0 shim turns this word into fec_mac=.
ADDRESS_WORD = 'xzii.utility.mac='
ADDRESS = re.compile(r'[0-9a-f]{2}(:[0-9a-f]{2}){5}')
START_SECONDS = 180


class Refused(Exception):
    """A load that is not made; the text says why."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def key(word):
    return word.partition('=')[0]


def command_line(tree_words, address):
    """The target owns its policy; nothing of the running line crosses. Delivery adds the unit's Ethernet
    address (unless the tree names one) and the source."""
    own = {key(word) for word in tree_words}
    told = [ADDRESS_WORD + address] if address and key(ADDRESS_WORD) not in own else []
    return ' '.join([word for word in tree_words if key(word) != 'xzii.source'] + told + [SOURCE])


def address():
    """The running interface's Ethernet address, or None when it has none worth telling."""
    found = unit.text('cat /sys/class/net/eth0/address 2>/dev/null || true').lower()
    return found if ADDRESS.fullmatch(found) and found != '00:00:00:00:00:00' else None


def clean_runtime():
    """No application restart race or mounted storage may cross the kexec boundary."""
    blocked = [row[1] for row in quiesce.mounts()]
    problems = []
    source_supervisor = unit.text('readlink /proc/1/exe') == '/sbin/supervisor'
    recovery = 'recovery' in unit.text('cat /proc/cmdline').split()
    held = quiesce.deck_held() if source_supervisor and not recovery else False
    if source_supervisor and not recovery and not held:
        problems.append('source supervisor can restart the deck; use --stop-deck after disconnecting media')
    if blocked:
        problems.append('mounted storage must be cleanly released: ' + ', '.join(blocked))
    if unit.text('pidof deck || true') and not held:
        problems.append('deck is running; stop its application cgroup before kexec')
    return problems


def plan(image, *, stop_deck=False):
    """Read-only admission and controller preflight. No staging, kexec load or lease mutation."""
    item = payload.inspect(image)
    before = unit.text('cat /proc/sys/kernel/random/boot_id')
    model = unit.text('cat /proc/device-tree/model').strip('\0')
    target = 'emulator' if '(QEMU xdj-xz)' in model else 'hardware'
    stop_plan = quiesce.plan() if stop_deck else None
    problems = list(stop_plan["blockers"]) if stop_plan else clean_runtime()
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
    return dict(payload=item.record(), command_line=command_line(item.bootargs.split(), address()),
                boot_before=before, scratch_kib=need, ready=not problems, blockers=problems, quiesce=stop_plan)


def load(image, say=print, *, stop_deck=False):
    """Validate, stage in RAM, verify bytes, kexec and verify the returned image and boot ID."""
    item = payload.inspect(image)
    review = plan(image, stop_deck=stop_deck)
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
    resume = False
    try:
        if stop_deck:
            resume = quiesce.stop()
        problems = clean_runtime()
        if problems:
            raise Refused('; '.join(problems))
        say('3. loaded; application and storage are quiescent')
        journal.record('load', image=wanted, sha256=sha256(image), stopped_deck=stop_deck)
        started = time.monotonic()
        # detached, so the command returns before the running kernel goes away
        unit.run("nohup sh -c 'sleep 1; kexec -e' >/dev/null 2>&1 &")
        unit.close()        # the shared connection ends with this kernel
    except Exception:
        try:
            unit.run('kexec -u')
        finally:
            if resume:
                quiesce.resume()
        raise
    say('4. started; waiting for it to ask the router for an address and answer by name')
    while time.monotonic() - started < START_SECONDS:
        time.sleep(3)
        try:
            # by name, whatever way the controller was reached before
            answer = unit.text('cat /proc/sys/kernel/random/boot_id /proc/cmdline', timeout=10, named=True, fresh=True)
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
