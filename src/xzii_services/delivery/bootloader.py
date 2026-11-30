# SPDX-License-Identifier: GPL-3.0-only
"""One loader copy from a nand-boot package, from recovery; capture, plan, write/readback, arm.

Only the boot MTD is written, and of it only the package's copy and the FCB blocks, one erase block per
step in the package's order (image/bootloader.py checks that order). Each step's block must hold what the
step says before it is written and is read back raw after. Before the step that takes copy 1 out of the
ROM's sight, the other copy must read through ECC; before the first FCB changes, what is written of this
copy must read through ECC as the package says. An interrupted write resumes from the same package when
the partition is at one of its steps, with at most the next step's block partial. A fresh write needs the
environment as snapshotted; a resumed one only needs it unchanged while it runs. The environment and both
kernel slots are read before and after and must not change. Install and restore are the same operation on
different packages.
"""
import json
from pathlib import Path
import time

from xzii_services import unit
from xzii_services.delivery import kexec
from xzii_services.image import bootloader as image
from xzii_services.image.nand import BOOT_SIZE, COPY_SIZE, COPY_STARTS, ENV_SIZE, ERASE, PAGE, RAW_PAGE
from xzii_services.image.payload import digest
from xzii_services.util import journal
from xzii_services.util.errors import Refused, require
from xzii_services.util.store import store

STAGE = '/tmp/xs-loader'
WRITER = 'mtd-block-write'
WRITER_SECONDS = 120


# (MTD number, name, size) of what the installer touches, and of what a capture reads besides
INSTALLED = ((0, 'boot', BOOT_SIZE), (2, 'env', ENV_SIZE))
SLOT_SIZE = 0xa00000
CAPTURED = INSTALLED + ((3, 'kernel_a', SLOT_SIZE), (4, 'kernel_b', SLOT_SIZE))


def geometry(parts=INSTALLED):
    result = {}
    for number, name, size in parts:
        fields = 'name type size erasesize writesize oobsize bad_blocks flags'
        lines = unit.text(f'for f in {fields}; do cat /sys/class/mtd/mtd{number}/$f || exit; done').splitlines()
        require(len(lines) == len(fields.split()), 'MTD geometry is incomplete')
        values = dict(zip(fields.split(), lines, strict=True))
        require(values['name'] == name and values['type'] == 'nand', 'MTD device/name/type differs')
        for field, expected in dict(size=size, erasesize=ERASE, writesize=PAGE, oobsize=RAW_PAGE - PAGE, bad_blocks=0).items():
            require(int(values[field]) == expected, f'mtd{number} ({name}) {field} differs; a good region of the expected geometry is required')
        require(int(values['flags'], 16) & 0x400, 'MTD is not writable')
        result[name] = values
    return result


def raw(number, size, offset=0):
    # BusyBox -o means include OOB; mtd-utils -o means OMIT it. Name the applet
    # explicitly so installing mtd-utils cannot silently change capture layout.
    data = unit.run(f'busybox nanddump -n -o --bb=padbad -s {offset} -l {size} /dev/mtd{number}ro', timeout=120)
    require(len(data) == size // PAGE * RAW_PAGE, 'short raw NAND read')
    return data


def ecc_failures():
    return int(unit.text('cat /sys/class/mtd/mtd0/ecc_failures'))


def reads(offset, size, expected=None):
    """Whether `size` bytes of the boot partition at `offset` read through ECC with no uncorrectable page on
    the way, and as `expected` when given. A raw comparison alone would pass a copy whose BCH parity is
    wrong: the ROM, U-Boot and Linux all read a loader through ECC."""
    failures = ecc_failures()
    data = unit.run(f'busybox nanddump --bb=padbad -s {offset} -l {size} /dev/mtd0ro', timeout=120)
    return len(data) == size and ecc_failures() == failures and (expected is None or data == expected)


def ecc_digest(number, size):
    """SHA-256 of a whole partition read through ECC. A copy written by the factory has marginal cells whose
    raw bits can differ from one read to the next; through ECC they read the same."""
    return digest(unit.run(f'busybox nanddump --bb=padbad -l {size} /dev/mtd{number}ro', timeout=180))


def writer_done(seconds=WRITER_SECONDS):
    """Wait until no block writer runs on the controller: a timed-out ssh leaves it running there."""
    done = unit.text(f'i=0; while pidof {WRITER} >/dev/null; do [ $i -ge {seconds} ] && echo running && exit; '
                     f'i=$((i + 1)); sleep 1; done; echo done', timeout=seconds + 30)
    require(done == 'done', f'{WRITER} is still running on the controller; read nothing and retry nothing until it exits')


def capture(out):
    out = Path(out)
    require(not out.exists(), 'capture directory already exists')
    info = geometry(CAPTURED)
    reads = {}
    for number, name, size in CAPTURED:
        first = raw(number, size)
        require(first == raw(number, size), f'repeated reads of {name} differ')
        reads[name] = first
    out.mkdir(parents=True)
    for name, data in reads.items():
        (out / f'{name}.raw').write_bytes(data)
    record = dict(geometry=info, layout='mainline GPMI raw data then OOB per page', repeated_reads_equal=True,
                  **{f'{name}_sha256': digest(data) for name, data in reads.items()})
    (out / 'capture.json').write_text(json.dumps(record, indent=2) + '\n')
    return record


def position(current, files, steps):
    """(steps done, whether the next step's block is partial): where the partition is in the package's steps.
    It must equal the image after some number of steps, or differ from one only in the next step's block."""
    require(len(current) == image.RAW_BOOT, 'boot raw length differs')
    images = image.states(files, steps)
    for done in range(len(steps), -1, -1):
        if current == images[done]:
            return done, False
    for done, step in enumerate(steps):
        at = step['offset'] // PAGE * RAW_PAGE
        if current[:at] == images[done][:at] and current[at + image.RAW_BLOCK:] == images[done][at + image.RAW_BLOCK:]:
            return done, True
    raise Refused('the boot partition is at none of the package\'s steps: bytes differ outside the next step\'s block')


def protected():
    """{name: sha256} of what a loader write must not change: the environment and both kernel slots, read
    through ECC (a factory copy's marginal cells can change raw bits between reads)."""
    return {name: ecc_digest(number, size) for number, name, size in CAPTURED if name != 'boot'}


def plan(path, operation=None):
    """Read-only admission on the controller: where the partition is in the package's steps, what is left."""
    files, manifest = image.read(path, operation)
    copy, steps = manifest['copy'], manifest['steps']
    require('recovery' in unit.text('cat /proc/cmdline').split(), 'writing a loader requires the recovery profile')
    problems = kexec.clean_runtime()
    require(not problems, '; '.join(problems))
    model = unit.text('cat /proc/device-tree/model')
    target = 'emulator' if '(QEMU xdj-xz)' in model else 'hardware'
    require('XDJ-XZ' in model and target == manifest['target'], 'loader package targets another device type')
    info = geometry(CAPTURED)
    require(unit.text("awk '$2 == \"/tmp\" {print $3}' /proc/mounts") == 'tmpfs', 'scratch is not RAM')
    require(int(unit.text("df -k /tmp | awk 'NR == 2 {print $4}'")) >= 2048, 'insufficient scratch RAM')
    require(unit.text('/sbin/mtd-block-write --version') == 'mtd-block-write v1', 'bounded raw MTD writer is required')
    for name, command in (('writer', 'mtd-block-write'), ('reboot', 'recovery-reboot')):
        require(unit.text(f'sha256sum /sbin/{command}').split()[0] == manifest['tools_sha256'][name], f'{command} differs from qualified input')
    require('secondary' in unit.text('cat /sys/class/reboot-mode/syscon-reboot-mode/reboot_modes').split(), 'secondary reboot mode unavailable')
    writer_done()
    current, env = raw(0, BOOT_SIZE), raw(2, ENV_SIZE)
    done, partial = position(current, files, steps)
    remaining = steps[done:]
    if remaining and done == 0 and not partial:
        require(env == files['env'], 'environment differs from the bound snapshot')
    if not remaining:
        require(reads(COPY_STARTS[copy - 1], COPY_SIZE, files['ecc']),
                f'loader copy {copy} matches raw but does not read back through ECC as the package says: its parity is wrong')
    return dict(ready=True, copy=copy, operation=manifest['operation'], installed=not remaining, resumed=bool(remaining) and (done > 0 or partial),
                done=done, partial=partial, steps=remaining, geometry=info, before_sha256=digest(current), after_sha256=digest(files['after']),
                protected=protected(), boot_before=unit.text('cat /proc/sys/kernel/random/boot_id'), selector_changed=False)


def write(path, operation, say=print):
    """Write a nand-boot package's remaining steps. Returns the result, as saved in the store."""
    files, manifest = image.read(path, operation)
    copy, steps, start = manifest['copy'], manifest['steps'], COPY_STARTS[manifest['copy'] - 1]
    review = plan(path, operation)
    if review['installed']:
        say(f'Loader copy {copy} and all FCB copies already match; nothing written.')
        return review
    # one directory per run, even for a retry within the same second
    stamp, n = time.strftime('%Y%m%d-%H%M%S'), 0
    while True:
        saved = store() / 'bootloader' / (stamp + (f'-{n}' if n else ''))
        try:
            saved.mkdir(parents=True)
            break
        except FileExistsError:
            n += 1
    current, env_start = raw(0, BOOT_SIZE), raw(2, ENV_SIZE)
    require(digest(current) == review['before_sha256'], 'NAND changed after preflight')
    (saved / 'boot-before.raw').write_bytes(current)
    (saved / 'env-before.raw').write_bytes(env_start)
    (saved / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    unit.run(f'mkdir -p {STAGE} && chmod 700 {STAGE}')
    # Stage and hash every block before the first erase. No network dependency
    # is introduced between an erase and its program operation. An offset can
    # repeat (copy 1's FCBs: redirected, then returned), so a staged block is named by its step.
    first = review['done']
    for number, step in enumerate(steps[first:], first):
        name, data = f'{STAGE}/step-{number}.raw', image.content(step, files)
        unit.run(f'cat > {name}', data, timeout=60)
        require(unit.text(f'sha256sum {name}').split()[0] == digest(data), 'block upload hash differs')
    journal.record(f'loader {operation}', copy=copy, before=review['before_sha256'], after=review['after_sha256'], saved=str(saved))
    images = image.states(files, steps)
    completed, copy_checked, other_checked, failure, result = [], False, False, None, {}
    try:
        for number, step in enumerate(steps[first:], first):
            offset, kind = step['offset'], step['kind']
            geometry()
            current, env = raw(0, BOOT_SIZE), raw(2, ENV_SIZE)
            require(env == env_start, 'environment changed during the write')
            done, partial = position(current, files, steps)
            require(done == number and (not partial or (number == first and review['partial'])), f'the boot partition is not at step {number}')
            require(partial or digest(image.block(current, offset)) == step['before_sha256'], f'the block at {offset:#x} is not what step {number} starts from')
            require(unit.text('cat /proc/sys/kernel/random/boot_id') == review['boot_before'], 'controller restarted during the write')
            require(not kexec.clean_runtime(), 'storage/application state changed')
            if kind == 'fcb-redirect' and not other_checked:
                # From the first redirect until the FCBs return, the ROM starts the other copy: it has to read now.
                other = manifest['other_copy']
                require(reads(COPY_STARTS[other['copy'] - 1], other['pages'] * PAGE),
                        f"loader copy {other['copy']} does not read through ECC; copy {copy} is left as it is")
                other_checked = True
            if kind == 'fcb' and not copy_checked:
                # What the FCBs are about to describe: this copy, all of it.
                span = slice(start // PAGE * RAW_PAGE, (start + COPY_SIZE) // PAGE * RAW_PAGE)
                require(current[span] == files['after'][span], f'loader copy {copy} must be complete before the FCBs change')
                require(reads(start, COPY_SIZE, files['ecc']), f'loader copy {copy} does not read back through ECC as the package says; no FCB is changed')
                copy_checked = True
            # The recovery helper stops at the first error. General nandwrite
            # can relocate after a program failure even with --noskipbad.
            unit.run(f'/sbin/{WRITER} /dev/mtd0 {offset} {STAGE}/step-{number}.raw', timeout=WRITER_SECONDS)
            require(digest(raw(0, ERASE, offset)) == step['after_sha256'], f'raw readback differs at {offset:#x}')
            completed.append(number)
            say(f'Verified step {number}: {kind} at {offset:#08x}.')
        require(reads(start, COPY_SIZE, files['ecc']), f'loader copy {copy} does not read back through ECC as the package says')
    except BaseException as error:
        failure = error
        raise
    finally:
        # Read back what is there, but never let a failure of this read hide the one that stopped the write.
        try:
            writer_done()
            after, env = raw(0, BOOT_SIZE), raw(2, ENV_SIZE)
            (saved / 'boot-after.raw').write_bytes(after)
            result |= dict(completed=completed, after_sha256=digest(after), env_unchanged=env == env_start, complete=after == images[-1],
                           protected_unchanged=protected() == review['protected'])
        except Exception as late:
            if failure is None:
                raise
            result |= dict(completed=completed, readback_error=str(late))
        if failure is not None:
            result['error'] = str(failure)
        (saved / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    require(result['complete'] and result['protected_unchanged'], 'final NAND bytes differ: the boot partition, or a region that must not change')
    say(f'Loader copy {copy} and FCBs verified; the other copy, the remaining boot bytes, the environment and both kernel slots are byte-identical.')
    journal.record(f'loader {operation} written', copy=copy, after=result['after_sha256'], saved=str(saved))
    return dict(installed=True, copy=copy, saved=str(saved), selector_changed=False, **result)


def arm(path, *, mode='secondary'):
    """Stage a named restart in RAM. Linux applies its selector inside RESTART2."""
    review = plan(path)
    require(mode in ('normal', 'secondary'), 'unknown restart mode')
    require(review['installed'], 'the package\'s loader copy must be written and fully verified before arming')
    require(unit.text('test -x /sbin/recovery-reboot && echo available') == 'available', 'named restart tool absent')
    unit.run(f'mkdir -p {STAGE} && chmod 700 {STAGE}')
    script = f'#!/bin/sh\nset -eu\nexec /sbin/recovery-reboot {mode}\n'.encode()
    unit.run(f'cat > {STAGE}/restart', script)
    require(unit.text(f'sha256sum {STAGE}/restart').split()[0] == digest(script), 'restart script upload differs')
    unit.run(f'chmod 700 {STAGE}/restart')
    return dict(armed=True, mode=mode, script=f'{STAGE}/restart', selector_changed=False,
                selection='applied by the named warm restart, not by arming', after_sha256=review['after_sha256'])


def restart(path, *, mode='secondary'):
    """Revalidate the installed package, then execute the armed named warm restart."""
    result = arm(path, mode=mode)
    unit.run(f"nohup sh -c 'sleep 1; {STAGE}/restart' >/tmp/xs-loader/restart.log 2>&1 &")
    return result | dict(restart_requested=True, selector_changed=mode == 'secondary')
