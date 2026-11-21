# SPDX-License-Identifier: GPL-3.0-only
"""Kernel slot B from a declared-bytes package: install a FIT there, or put the stock copy back.

The package is xz-uboot's (`xzboot` nand-slot, schema 3): the slot's raw bytes before and after (mainline
GPMI raw, data then OOB per page), the bytes the slot must read back through ECC afterwards, and the erase
blocks that differ, in write order. Everything NAND-specific (BCH parity, bad-block markers, the FIT's
place) was decided when it was made; this module checks the package against itself and writes exactly it.

Only kernel_b (mtd4) is ever written, checked by its name, size and geometry; the boot partition, the
environment and kernel_a are read before and after and must not change. It runs from the recovery image,
with the same bounded writer as the loader installation (one erase block at a time, stopping at the first
error, never relocating), a raw read-back after each block and a read-back of the whole slot through ECC
at the end. An interrupted run resumes from the same package when everything outside its blocks still
matches. Install and restore are the same operation on different packages.
"""
import json
from pathlib import Path
import time

from xzii_services import unit
from xzii_services.delivery import kexec
from xzii_services.delivery.bootloader import CAPTURED, WRITER, WRITER_SECONDS, geometry, raw, writer_done
from xzii_services.image.fdt import require
from xzii_services.image.nand import ERASE, PAGE, RAW_PAGE
from xzii_services.image.payload import digest
from xzii_services.util import journal
from xzii_services.util.store import store

PARTITION = dict(name='kernel_b', mtd=4, nand_offset=0xf00000, size=0xa00000, erasesize=ERASE, writesize=PAGE,
                 oobsize=RAW_PAGE - PAGE, bad_blocks=0)
RAW_SIZE = PARTITION['size'] // PAGE * RAW_PAGE
RAW_BLOCK = ERASE // PAGE * RAW_PAGE
# read before and after, never written here
PROTECTED = tuple((number, name, size) for number, name, size in CAPTURED if name != 'kernel_b')
STAGE = '/tmp/xs-slot'


def block(data, offset):
    """The raw bytes of the erase block at `offset` (in data bytes from the slot's start)."""
    at = offset // PAGE * RAW_PAGE
    return data[at:at + RAW_BLOCK]


def read(path, operation):
    """(files, manifest) of a nand-slot package, checked against itself. Refused unless it is for kernel_b and
    for `operation`, its files are the ones it names, and its actions are exactly the blocks that differ."""
    path = Path(path).resolve()
    if path.is_dir():
        path /= 'manifest.json'
    manifest = json.loads(path.read_text())
    require(manifest.get('schema') == 3 and manifest.get('kind') == 'nand-slot' and manifest.get('platform') == 'pioneerdj,xdj-xz',
            'not an XDJ-XZ nand-slot package')
    require(manifest.get('operation') == operation, f'a package for {manifest.get("operation")}, not {operation}')
    require(manifest.get('target') in ('hardware', 'emulator'), 'unknown target')
    require(manifest.get('partition') == PARTITION, f'the package is not for kernel_b as this controller has it: {manifest.get("partition")}')
    files = {}
    for name, size in (('before', RAW_SIZE), ('after', RAW_SIZE), ('ecc', PARTITION['size'])):
        record = manifest['files'][name]
        found = (path.parent / record['file']).resolve()
        require(found.parent == path.parent, f'{name} is outside the package')
        data = found.read_bytes()
        require(len(data) == size == record['bytes'] and digest(data) == record['sha256'], f'{name} is not the file the manifest names')
        files[name] = data
    require(manifest['snapshot'].get('kernel_b_sha256') == digest(files['before']), 'the snapshot is not the before file')
    actions, offsets = manifest['actions'], [step['offset'] for step in manifest['actions']]
    require(offsets == sorted(set(offsets)), 'actions are not in ascending order, once each')
    for step in actions:
        offset = step['offset']
        require(isinstance(offset, int) and offset % ERASE == 0 and 0 <= offset < PARTITION['size'] and step['bytes'] == ERASE,
                f'an action outside kernel_b\'s erase blocks: {offset}')
        require(step['nand_offset'] == PARTITION['nand_offset'] + offset, f'nand_offset differs from the slot\'s at {offset:#x}')
        require(digest(block(files['before'], offset)) == step['before_sha256'] and digest(block(files['after'], offset)) == step['after_sha256'],
                f'action hashes differ from the files at {offset:#x}')
    differing = [offset for offset in range(0, PARTITION['size'], ERASE) if block(files['before'], offset) != block(files['after'], offset)]
    require(differing == offsets, 'the actions are not exactly the blocks that differ between before and after')
    return files, manifest


def ecc_counts():
    """(uncorrectable, corrected bits) of kernel_b's own reads: mtdcore keeps a count per partition."""
    failures, corrected = unit.text(f"cat /sys/class/mtd/mtd{PARTITION['mtd']}/ecc_failures "
                                    f"/sys/class/mtd/mtd{PARTITION['mtd']}/corrected_bits").split()
    return int(failures), int(corrected)


def protected():
    """{name: sha256} of the regions that must not change."""
    return {name: digest(raw(number, size)) for number, name, size in PROTECTED}


def plan(path, operation=None):
    """Read-only admission on the controller: what is left to write, and the hashes that must stay. Without
    `operation`, the package's own."""
    if operation is None:
        operation = json.loads((Path(path) / 'manifest.json' if Path(path).is_dir() else Path(path)).read_text()).get('operation')
    files, manifest = read(path, operation)
    require('recovery' in unit.text('cat /proc/cmdline').split(), 'writing a kernel slot requires the recovery image')
    problems = kexec.clean_runtime()
    require(not problems, '; '.join(problems))
    target = 'emulator' if '(QEMU xdj-xz)' in unit.text('cat /proc/device-tree/model') else 'hardware'
    require(target == manifest['target'], f'the package is for {manifest["target"]}, the controller is {target}')
    geometry(CAPTURED)
    require(unit.text(f'/sbin/{WRITER} --version') == f'{WRITER} v1', 'the bounded raw MTD writer is required')
    writer_done()
    current = raw(PARTITION['mtd'], PARTITION['size'])
    if current == files['before']:
        held = protected()
        for name, sha in held.items():
            want = manifest['snapshot'].get(f'{name}_sha256')
            require(want is None or want == sha, f'{name} differs from the snapshot the package is bound to')
    else:
        steps = {step['offset'] for step in manifest['actions']}
        for offset in range(0, PARTITION['size'], ERASE):
            if offset not in steps:
                require(block(current, offset) == block(files['before'], offset), f'kernel_b differs outside the package\'s blocks at {offset:#x}')
        held = protected()
    remaining = [step for step in manifest['actions'] if digest(block(current, step['offset'])) != step['after_sha256']]
    return dict(ready=True, operation=operation, remaining=remaining, written=not remaining, resumed=current != files['before'] and bool(remaining),
                before_sha256=digest(current), after_sha256=digest(files['after']), protected=held)


def write(path, operation, say=print):
    """Write a nand-slot package to kernel_b. Returns the result, as saved in the store."""
    files, manifest = read(path, operation)
    review = plan(path, operation)
    if review['written']:
        say('kernel_b already holds the package\'s bytes; nothing written.')
        return review
    stamp, n = time.strftime('%Y%m%d-%H%M%S'), 0
    while True:                 # one directory per run, even for a retry within the same second
        saved = store() / 'slots' / (stamp + (f'-{n}' if n else ''))
        try:
            saved.mkdir(parents=True)
            break
        except FileExistsError:
            n += 1
    current = raw(PARTITION['mtd'], PARTITION['size'])
    require(digest(current) == review['before_sha256'], 'kernel_b changed after the preflight')
    (saved / 'kernel_b-before.raw').write_bytes(current)
    (saved / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    unit.run(f'mkdir -p {STAGE} && chmod 700 {STAGE}')
    for step in review['remaining']:
        data, name = block(files['after'], step['offset']), f"{STAGE}/block-{step['offset']:x}.raw"
        unit.run(f'cat > {name}', data, timeout=60)
        require(unit.text(f'sha256sum {name}').split()[0] == digest(data), 'a staged block arrived with other bytes')
    journal.record(f'slot {operation}', partition='kernel_b', before=review['before_sha256'], after=review['after_sha256'], saved=str(saved))
    completed, failure, result = [], None, {}
    try:
        for step in review['remaining']:
            offset = step['offset']
            unit.run(f"/sbin/{WRITER} /dev/mtd{PARTITION['mtd']} {offset} {STAGE}/block-{offset:x}.raw", timeout=WRITER_SECONDS)
            require(digest(raw(PARTITION['mtd'], ERASE, offset)) == step['after_sha256'], f'raw read-back differs at {offset:#x}')
            completed.append(offset)
        failures, corrected = ecc_counts()
        seen = unit.run(f"busybox nanddump --bb=padbad -l {PARTITION['size']} /dev/mtd{PARTITION['mtd']}ro", timeout=180)
        failures_after, corrected_after = ecc_counts()
        result['corrected_bits'] = corrected_after - corrected       # a record: the stock copy's own cells, say
        require(seen == files['ecc'] and failures_after == failures, 'kernel_b does not read back through ECC as the package says')
        say(f'kernel_b written: {len(completed)} erase blocks, read back raw and through ECC.')
    except BaseException as error:
        failure = error
        raise
    finally:
        try:
            writer_done()
            after = raw(PARTITION['mtd'], PARTITION['size'])
            (saved / 'kernel_b-after.raw').write_bytes(after)
            held = protected()
            result |= dict(completed=completed, after_sha256=digest(after), complete=after == files['after'],
                           protected_unchanged=held == review['protected'])
        except Exception as late:
            if failure is None:
                raise
            result |= dict(completed=completed, readback_error=str(late))
        if failure is not None:
            result['error'] = str(failure)
        (saved / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    require(result['complete'] and result['protected_unchanged'], 'final bytes differ: kernel_b, or a region that must not change')
    journal.record(f'slot {operation} written', partition='kernel_b', after=result['after_sha256'], saved=str(saved))
    return dict(written=True, saved=str(saved), **result)
