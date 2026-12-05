# SPDX-License-Identifier: MIT
"""Run an image on the controller now: kexec from the Linux image it is running.

Nothing is written to the controller's NAND, and the boot loader is not involved: a power cycle
returns the controller to whatever its boot settings say.

The image started this way gets no IP address on its command line, so it takes one by DHCP, and is
then found by its name through the router.
"""
import re
import time

from xzii_services import unit
from xzii_services.delivery import quiesce, remote
from xzii_services.image import payload, words
from xzii_services.util import journal
from xzii_services.util.errors import Refused
from xzii_services.util.hashing import sha256
from xzii_services.util.render import shell

STAGE = '/tmp/xs-load'
SOURCE = f'{words.SOURCE}=kexec'
# The Ethernet address a new image is told: the one the running interface has, which the loader gave it.
# The modern kernels take it from their tree; the stock 3.0 shim turns this word into fec_mac=.
ADDRESS_WORD = 'xzii.utility.mac='
ADDRESS = re.compile(r'[0-9a-f]{2}(:[0-9a-f]{2}){5}')
START_SECONDS = 180



def command_line(tree_words, address):
    """The target owns its policy; nothing of the running line crosses. Delivery adds the unit's Ethernet
    address (unless the tree names one) and the source."""
    own = {words.key(word) for word in tree_words}
    told = [ADDRESS_WORD + address] if address and words.key(ADDRESS_WORD) not in own else []
    return ' '.join([word for word in tree_words if words.key(word) != words.SOURCE] + told + [SOURCE])


def address():
    """The running interface's Ethernet address, or None when it has none worth telling."""
    found = unit.text('cat /sys/class/net/eth0/address 2>/dev/null || true').lower()
    return found if ADDRESS.fullmatch(found) and found != '00:00:00:00:00:00' else None


def fits(item, device):
    """Whether a payload is for the device it would run on ('hardware' or 'emulator'). Our own images are
    built per device: the tree differs. A stock image has one form, the hardware one: its 3.0 kernel reads
    no tree and has only its board file, so the same bytes go to the emulator's machine."""
    return item.target == device or item.profile == 'stock'


def clean_runtime():
    """No application restart race or mounted storage may cross the kexec boundary."""
    blocked = [row[1] for row in quiesce.blocking()]
    problems = []
    source_supervisor = unit.text('readlink /proc/1/exe') == '/sbin/supervisor'
    recovery = 'recovery' in remote.words()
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
    target = remote.target()
    stop_plan = quiesce.plan() if stop_deck else None
    problems = list(stop_plan["blockers"]) if stop_plan else clean_runtime()
    if not fits(item, target):
        problems.append(f'payload targets {item.target}, running device is {target}')
    if unit.text('cat /sys/kernel/kexec_loaded 2>/dev/null || echo absent') != '0':
        problems.append('the running kernel has no kexec, or an image is already loaded')
    if unit.text('command -v kexec || echo absent') == 'absent':
        problems.append('the running image has no kexec tool')
    need = (sum(len(part) for part in item.parts.values()) + 1023) // 1024 + 64
    short = remote.scratch(need)
    if short:
        problems.append(short)
    return dict(payload=item.record(), command_line=command_line(item.bootargs.split(), address()),
                boot_before=before, scratch_kib=need, ready=not problems, blockers=problems, quiesce=stop_plan)


def load(image, say=print, *, stop_deck=False):
    """Validate, stage in RAM, verify bytes, kexec and verify the returned image and boot ID."""
    item = payload.inspect(image)
    review = plan(image, stop_deck=stop_deck)
    if not review['ready']:
        raise Refused('; '.join(review['blockers']))
    wanted, boot_before, line = item.image_id, review['boot_before'], review['command_line']
    say(f'1. the controller can load an image; this one is {wanted}')
    files = dict(kernel=item.parts['kernel'], tree=item.parts['dtb'], cmdline=line.encode()) | (
        dict(root=item.parts['initrd']) if 'initrd' in item.parts else {})
    remote.stage(STAGE, files)
    initrd = [f'--initrd={STAGE}/root'] if 'root' in files else []
    say('2. kernel, device tree and root are in the controller\'s RAM, checked by SHA-256')
    unit.run(shell('kexec', '-l', f'{STAGE}/kernel', f'--dtb={STAGE}/tree', *initrd) + f' --command-line="$(cat {shell(STAGE + "/cmdline")})"', timeout=60)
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
            if stop_deck:
                quiesce.resume(thaw=resume)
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
        if boot_id.strip() != boot_before and f'{words.IMAGE}={wanted}' in now.split() and SOURCE in now.split():
            seconds = round(time.monotonic() - started)
            say(f'5. {wanted} answers by name, {seconds} s after the start, at an address it took by DHCP')
            journal.record('loaded', image=wanted, seconds=seconds)
            return now
    journal.record('load FAILED', image=wanted)
    raise unit.Unreachable(f'no answer as {wanted} by name within {START_SECONDS} s. A power cycle returns the controller to its boot settings.')
