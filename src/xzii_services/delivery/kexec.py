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
from xzii_services.image import uimage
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
    """The command line the image starts with.

    The image's own words first (what its builder put in its device tree). Then, from the running
    line, the words the boot loader gave that the image does not set itself (console, partitions,
    the board's switches) and the Ethernet address. None of our other words: no IP address, so the
    image asks DHCP. Last, that it was started by kexec.
    """
    own = {key(word) for word in tree_words}
    carried = [word for word in running.split() if key(word) not in own and (not word.startswith('xzii.') or word.startswith(KEPT))]
    return ' '.join(list(tree_words) + carried + [SOURCE])


def image_id(tree_words):
    for word in tree_words:
        if word.startswith(IMAGE_WORD):
            return word[len(IMAGE_WORD):]
    raise Refused('the image\'s device tree carries no xzii.image word: it would not be recognisable once started')


# linux/mtd/mtd-abi.h: the flag a partition has when the kernel allows writes to it
MTD_WRITEABLE = 0x400


def partition_writes():
    """{partition name: whether the running kernel allows writes to it}, read on the controller."""
    out = unit.text('for d in /sys/class/mtd/mtd*; do case "$d" in *ro) continue;; esac; '
                    'echo "$(cat $d/name) $(cat $d/flags)"; done')
    return {name: bool(int(flags, 16) & MTD_WRITEABLE) for name, flags in (line.split() for line in out.splitlines())}


def load(image, writable=(), say=print):
    """Start a boot image on the controller and wait until it answers as that image. Returns what it answered.

    `writable`: the NAND partitions, by label, that the started kernel is to allow writes to; every other
    partition stays read-only. The image's own device tree is changed for this load only, and the
    controller is checked afterwards to allow writes to exactly those.

    Steps, each said as it happens: check the controller can do it; send the three parts and compare
    their SHA-256 there; load them; start; find the controller by name and check it is this image.
    """
    kernel, tree, root = uimage.parts(image)
    if writable:
        tree = uimage.writable(tree, writable)
    words = uimage.bootargs(tree)
    wanted = image_id(words)
    running = unit.text('cat /proc/cmdline')
    boot_before = unit.text('cat /proc/sys/kernel/random/boot_id')
    if unit.text('cat /sys/kernel/kexec_loaded 2>/dev/null || echo absent') != '0':
        raise Refused('the running kernel has no kexec, or an image is already loaded')
    if unit.text('command -v kexec || echo absent') == 'absent':
        raise Refused('the running image has no kexec tool')
    if unit.text("awk '$2 == \"/tmp\" {print $3}' /proc/mounts") != 'tmpfs':
        raise Refused('/tmp on the controller is not RAM')
    need = (len(kernel) + len(tree) + len(root)) // 1024 + 64
    if int(unit.text("df -k /tmp | awk 'NR == 2 {print $4}'")) < need:
        raise Refused(f'the controller\'s RAM scratch has less than the {need} kB the image needs')
    line = command_line(words, running)
    say(f'1. the controller can load an image; this one is {wanted}' + (f', with {", ".join(writable)} writable' if writable else ''))
    unit.run(f'rm -rf {STAGE} && mkdir -m 700 {STAGE}')
    for name, data in (('kernel', kernel), ('tree', tree), ('root', root), ('cmdline', line.encode())):
        unit.run(f'cat > {STAGE}/{name}', data, timeout=180)
        if unit.text(f'sha256sum {STAGE}/{name}').split()[0] != sha256(data):
            raise unit.Unreachable(f'{name} arrived on the controller with other bytes; nothing was loaded')
    say('2. kernel, device tree and root are in the controller\'s RAM, checked by SHA-256')
    unit.run(f'kexec -l {STAGE}/kernel --dtb={STAGE}/tree --initrd={STAGE}/root --command-line="$(cat {STAGE}/cmdline)"', timeout=60)
    if unit.text('cat /sys/kernel/kexec_loaded') != '1':
        raise Refused('kexec did not take the image; nothing was started')
    say('3. loaded')
    journal.record('load', image=wanted, sha256=sha256(image), writable=list(writable))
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
            writes = partition_writes()
            allowed = sorted(name for name, yes in writes.items() if yes)
            journal.record('loaded', image=wanted, seconds=seconds, writable=allowed)
            if allowed != sorted(writable):
                raise Refused(f'the started kernel allows writes to {allowed or "no partition"}, not to {sorted(writable) or "none"}')
            say(f'6. the controller allows writes to {", ".join(allowed) if allowed else "no NAND partition"}; every other partition is read-only')
            return now
    journal.record('load FAILED', image=wanted)
    raise unit.Unreachable(f'no answer as {wanted} by name within {START_SECONDS} s. A power cycle returns the controller to its boot settings.')
