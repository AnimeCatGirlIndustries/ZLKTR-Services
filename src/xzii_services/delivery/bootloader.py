# SPDX-License-Identifier: GPL-3.0-only
"""Bounded loader-B installation from recovery; capture, plan, write/readback, arm.

Only the boot MTD is writable here. B is verified, raw and through ECC, before redundant FCB blocks
are updated one at a time. An interrupted update can resume from its saved package if every protected
byte of the boot partition still matches and at least two FCB copies remain intact. A fresh update
needs the environment as snapshotted; a resumed one only needs it unchanged while it runs.
"""
import json
from pathlib import Path
import time

from xzii_services import unit
from xzii_services.delivery import kexec
from xzii_services.image import bootloader as image
from xzii_services.image.fdt import require
from xzii_services.image.nand import BOOT_SIZE, COPY_SIZE, COPY_STARTS, ENV_SIZE, ERASE, FCB_PAGES, PAGE, RAW_PAGE
from xzii_services.image.payload import digest
from xzii_services.util import journal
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


def b_readable(blobs):
    """Whether loader B reads back through ECC as the firmware's data, with no uncorrectable page on the way.
    A raw comparison alone would pass firmware whose BCH parity is wrong: the ROM, U-Boot and Linux all
    read B through ECC."""
    start = COPY_STARTS[1] // PAGE * RAW_PAGE
    expected = image.data_pages(blobs['after'][start:start + COPY_SIZE // PAGE * RAW_PAGE])
    failures = ecc_failures()
    data = unit.run(f'busybox nanddump --bb=padbad -s {COPY_STARTS[1]} -l {COPY_SIZE} /dev/mtd0ro', timeout=120)
    return data == expected and ecc_failures() == failures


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


def intact_controls(current, blobs):
    return [p for p in FCB_PAGES if any(current[p * RAW_PAGE:(p * RAW_PAGE) + image.RAW_BLOCK]
                                      == blobs[name][p * RAW_PAGE:(p * RAW_PAGE) + image.RAW_BLOCK]
                                      for name in ('before', 'after'))]


def state(current, env, blobs, manifest):
    """The actions still to do. A fresh update needs the environment as snapshotted; a resumed one does not,
    since the controller may have run its boot loader in between."""
    if current == blobs['before']:
        require(env == blobs['env'], 'environment differs from the bound snapshot')
    require(len(current) == image.RAW_BOOT, 'boot raw length differs')
    allowed = {step['offset'] for step in manifest['actions']}
    for offset in range(0, BOOT_SIZE, ERASE):
        if offset in allowed:
            continue
        at = offset // PAGE * RAW_PAGE
        require(current[at:at + image.RAW_BLOCK] == blobs['before'][at:at + image.RAW_BLOCK], f'protected boot bytes differ at {offset:#x}')
    require(len(intact_controls(current, blobs)) >= 2, 'fewer than two intact FCB copies; automatic continuation refused')
    return [step for step in manifest['actions'] if digest(current[step['offset'] // PAGE * RAW_PAGE:step['offset'] // PAGE * RAW_PAGE + image.RAW_BLOCK]) != step['after_sha256']]


def plan(path):
    blobs, manifest = image.read(path)
    require('recovery' in unit.text('cat /proc/cmdline').split(), 'loader installation requires the recovery profile')
    problems = kexec.clean_runtime()
    require(not problems, '; '.join(problems))
    model = unit.text('cat /proc/device-tree/model')
    target = 'emulator' if '(QEMU xdj-xz)' in model else 'hardware'
    require('XDJ-XZ' in model and target == manifest['target'], 'loader package targets another device type')
    info = geometry()
    require(unit.text("awk '$2 == \"/tmp\" {print $3}' /proc/mounts") == 'tmpfs', 'scratch is not RAM')
    require(int(unit.text("df -k /tmp | awk 'NR == 2 {print $4}'")) >= 2048, 'insufficient scratch RAM')
    require(unit.text('/sbin/mtd-block-write --version') == 'mtd-block-write v1', 'bounded raw MTD writer is required')
    for name, command in (('writer', 'mtd-block-write'), ('reboot', 'recovery-reboot')):
        require(unit.text(f'sha256sum /sbin/{command}').split()[0] == manifest['tools_sha256'][name], f'{command} differs from qualified input')
    require('secondary' in unit.text('cat /sys/class/reboot-mode/syscon-reboot-mode/reboot_modes').split(), 'secondary reboot mode unavailable')
    writer_done()
    current, env = raw(0, BOOT_SIZE), raw(2, ENV_SIZE)
    remaining = state(current, env, blobs, manifest)
    if not remaining:
        require(b_readable(blobs), 'loader B matches raw but does not read back through ECC as the firmware: its parity is wrong')
    return dict(ready=True, installed=not remaining, resumed=current != blobs['before'] and bool(remaining),
                actions=remaining, geometry=info, before_sha256=digest(current), after_sha256=digest(blobs['after']),
                boot_before=unit.text('cat /proc/sys/kernel/random/boot_id'), selector_changed=False)


def install(path, say=print):
    blobs, manifest = image.read(path)
    review = plan(path)
    if review['installed']:
        say('Loader B and all FCB copies already match; nothing written.')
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
    # is introduced between an erase and its program operation.
    for step in review['actions']:
        at = step['offset'] // PAGE * RAW_PAGE
        name = f"{STAGE}/block-{step['offset']:x}.raw"
        data = blobs['after'][at:at + image.RAW_BLOCK]
        unit.run(f'cat > {name}', data, timeout=60)
        require(unit.text(f'sha256sum {name}').split()[0] == digest(data), 'block upload hash differs')
    journal.record('loader install', before=review['before_sha256'], after=review['after_sha256'], saved=str(saved))
    completed, b_checked, failure = [], False, None
    try:
        for step in review['actions']:
            geometry()
            current, env = raw(0, BOOT_SIZE), raw(2, ENV_SIZE)
            require(env == env_start, 'environment changed during installation')
            state(current, env, blobs, manifest)
            require(unit.text('cat /proc/sys/kernel/random/boot_id') == review['boot_before'], 'controller restarted during installation')
            require(not kexec.clean_runtime(), 'storage/application state changed')
            offset = step['offset']
            if step['metadata']:
                b = COPY_STARTS[1] // PAGE * RAW_PAGE
                require(current[b:] == blobs['after'][b:], 'B must be complete before FCB changes')
                if not b_checked:
                    require(b_readable(blobs), 'loader B does not read back through ECC as the firmware; no FCB is changed')
                    b_checked = True
                require(len([p for p in intact_controls(current, blobs) if p * PAGE != offset]) >= 1, 'would erase the last intact FCB')
            name = f'{STAGE}/block-{offset:x}.raw'
            # The recovery helper stops at the first error. General nandwrite
            # can relocate after a program failure even with --noskipbad.
            unit.run(f'/sbin/{WRITER} /dev/mtd0 {offset} {name}', timeout=WRITER_SECONDS)
            actual = raw(0, ERASE, offset)
            require(digest(actual) == step['after_sha256'], f'raw readback differs at {offset:#x}')
            completed.append(offset)
            say(f'Verified {"FCB" if step["metadata"] else "loader B"} erase block {offset:#08x}.')
    except BaseException as error:
        failure = error
        raise
    finally:
        # Read back what is there, but never let a failure of this read hide the one that stopped the install.
        try:
            writer_done()
            after, env = raw(0, BOOT_SIZE), raw(2, ENV_SIZE)
            (saved / 'boot-after.raw').write_bytes(after)
            result = dict(completed=completed, after_sha256=digest(after), env_unchanged=env == env_start, complete=after == blobs['after'])
        except Exception as late:
            if failure is None:
                raise
            after, env, result = None, None, dict(completed=completed, readback_error=str(late))
        if failure is not None:
            result['error'] = str(failure)
        (saved / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    require(after == blobs['after'] and env == env_start, 'final NAND bytes differ')
    say('Loader B and FCBs verified; loader A, remaining boot bytes and environment are byte-identical.')
    journal.record('loader installed', after=digest(after), saved=str(saved))
    return dict(installed=True, after_sha256=digest(after), saved=str(saved), selector_changed=False)


def arm(path, *, mode='secondary'):
    """Stage a named restart in RAM. Linux applies its selector inside RESTART2."""
    review = plan(path)
    require(mode in ('normal', 'secondary'), 'unknown restart mode')
    require(review['installed'], 'loader B must be installed and fully verified before arming')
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
