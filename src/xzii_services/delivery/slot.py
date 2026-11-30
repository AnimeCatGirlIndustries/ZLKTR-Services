# SPDX-License-Identifier: GPL-3.0-only
"""A kernel slot from a declared-bytes package: install a FIT there, or put the stock copy back.

The package is xz-uboot's (`xzboot` nand-slot, schema 3): the slot's raw bytes before and after (mainline
GPMI raw, data then OOB per page), the bytes the slot must read back through ECC afterwards, and the erase
blocks that differ, in write order. Everything NAND-specific (BCH parity, bad-block markers, the FIT's
place) was decided when it was made; this module checks the package against itself and writes exactly it.

The slot is the one the package names: kernel_a (mtd3) or kernel_b (mtd4), checked by its name, place, size
and geometry. Only that partition is written; the boot partition, the environment and the other slot are
read before and after and must not change. It runs from the recovery image, with the same bounded writer
as the loader installation (one erase block at a time, stopping at the first error, never relocating), a
raw read-back after each block and a read-back of the whole slot through ECC at the end. An interrupted
run resumes from the same package when everything outside its blocks still matches. Install and restore
are the same operation on different packages.
"""
import json
from pathlib import Path
import time

from xzii_services import unit
from xzii_services.delivery import kexec
from xzii_services.delivery.bootloader import (
    CAPTURED,
    SLOT_SIZE,
    WRITER,
    WRITER_SECONDS,
    ecc_digest,
    geometry,
    raw,
    writer_done,
)
from xzii_services.image.nand import BOOT_SIZE, ERASE, PAGE, RAW_PAGE
from xzii_services.image.payload import digest
from xzii_services.util import journal
from xzii_services.util.errors import require
from xzii_services.util.store import store

# The two slots as this controller has them; a package's partition must be one of these, whole.
PARTITIONS = {letter: dict(name=name, mtd=mtd, nand_offset=at, size=SLOT_SIZE, erasesize=ERASE, writesize=PAGE,
                           oobsize=RAW_PAGE - PAGE, bad_blocks=0)
              for letter, name, mtd, at in (('a', 'kernel_a', 3, 0x500000), ('b', 'kernel_b', 4, 0xf00000))}
RAW_SIZE = SLOT_SIZE // PAGE * RAW_PAGE
RAW_BLOCK = ERASE // PAGE * RAW_PAGE
STAGE = '/tmp/xs-slot'


def block(data, offset):
    """The raw bytes of the erase block at `offset` (in data bytes from the slot's start)."""
    at = offset // PAGE * RAW_PAGE
    return data[at:at + RAW_BLOCK]


def read(path, operation, letter=None):
    """(files, manifest) of a nand-slot package, checked against itself. Refused unless it is for one of the
    two kernel slots (slot `letter`, when given) and for `operation`, its files are the ones it names, and
    its actions are exactly the blocks that differ. manifest['partition'] is then the slot to write."""
    path = Path(path).resolve()
    if path.is_dir():
        path /= 'manifest.json'
    manifest = json.loads(path.read_text())
    require(manifest.get('schema') == 3 and manifest.get('kind') == 'nand-slot' and manifest.get('platform') == 'pioneerdj,xdj-xz',
            'not an XDJ-XZ nand-slot package')
    require(manifest.get('operation') == operation, f'a package for {manifest.get("operation")}, not {operation}')
    require(manifest.get('target') in ('hardware', 'emulator'), 'unknown target')
    part = manifest.get('partition')
    require(part in PARTITIONS.values(), f'the package is not for a kernel slot as this controller has them: {part}')
    require(letter is None or part == PARTITIONS[letter], f"the package is for {part['name']}, not for slot {letter}")
    files = {}
    for name, size in (('before', RAW_SIZE), ('after', RAW_SIZE), ('ecc', SLOT_SIZE)):
        record = manifest['files'][name]
        found = (path.parent / record['file']).resolve()
        require(found.parent == path.parent, f'{name} is outside the package')
        data = found.read_bytes()
        require(len(data) == size == record['bytes'] and digest(data) == record['sha256'], f'{name} is not the file the manifest names')
        files[name] = data
    require(manifest['snapshot'].get(f"{part['name']}_sha256") == digest(files['before']), 'the snapshot is not the before file')
    actions, offsets = manifest['actions'], [step['offset'] for step in manifest['actions']]
    require(offsets == sorted(set(offsets)), 'actions are not in ascending order, once each')
    for step in actions:
        offset = step['offset']
        require(isinstance(offset, int) and offset % ERASE == 0 and 0 <= offset < SLOT_SIZE and step['bytes'] == ERASE,
                f"an action outside {part['name']}'s erase blocks: {offset}")
        require(step['nand_offset'] == part['nand_offset'] + offset, f'nand_offset differs from the slot\'s at {offset:#x}')
        require(digest(block(files['before'], offset)) == step['before_sha256'] and digest(block(files['after'], offset)) == step['after_sha256'],
                f'action hashes differ from the files at {offset:#x}')
    differing = [offset for offset in range(0, SLOT_SIZE, ERASE) if block(files['before'], offset) != block(files['after'], offset)]
    require(differing == offsets, 'the actions are not exactly the blocks that differ between before and after')
    return files, manifest


def ecc_counts(part):
    """(uncorrectable, corrected bits) of the slot's own reads: mtdcore keeps a count per partition."""
    failures, corrected = unit.text(f"cat /sys/class/mtd/mtd{part['mtd']}/ecc_failures "
                                    f"/sys/class/mtd/mtd{part['mtd']}/corrected_bits").split()
    return int(failures), int(corrected)


def protected(part):
    """{name: sha256} of the regions that must not change: everything a capture reads but the slot itself. The
    boot partition raw; the environment and the other slot through ECC, since a factory copy's marginal cells
    can change raw bits between reads."""
    return {name: digest(raw(number, size)) if name == 'boot' else ecc_digest(number, size)
            for number, name, size in CAPTURED if name != part['name']}


def outside(current, files, manifest):
    """Refused unless the slot equals the package's before in every block the package does not write: the one
    rule for where it is. Inside the package's blocks anything goes; they are erased and rewritten, and a
    factory copy's marginal cells read differently from one read to the next."""
    steps, name = {step['offset'] for step in manifest['actions']}, manifest['partition']['name']
    for offset in range(0, SLOT_SIZE, ERASE):
        if offset not in steps:
            require(block(current, offset) == block(files['before'], offset), f'{name} differs outside the package\'s blocks at {offset:#x}')


def plan(path, operation=None, letter=None):
    """Read-only admission on the controller: what is left to write, and the hashes that must stay. Without
    `operation`, the package's own."""
    if operation is None:
        operation = json.loads((Path(path) / 'manifest.json' if Path(path).is_dir() else Path(path)).read_text()).get('operation')
    files, manifest = read(path, operation, letter)
    part = manifest['partition']
    name = part['name']
    require('recovery' in unit.text('cat /proc/cmdline').split(), 'writing a kernel slot requires the recovery image')
    problems = kexec.clean_runtime()
    require(not problems, '; '.join(problems))
    target = 'emulator' if '(QEMU xdj-xz)' in unit.text('cat /proc/device-tree/model') else 'hardware'
    require(target == manifest['target'], f'the package is for {manifest["target"]}, the controller is {target}')
    geometry(CAPTURED)
    require(unit.text(f'/sbin/{WRITER} --version') == f'{WRITER} v1', 'the bounded raw MTD writer is required')
    writer_done()
    current = raw(part['mtd'], SLOT_SIZE)
    outside(current, files, manifest)
    held = protected(part)
    # the package is bound to the controller by its boot partition, read raw (the regions read through ECC
    # cannot be compared with a capture's raw hashes)
    want = manifest['snapshot'].get('boot_sha256')
    require(want is None or want == digest(raw(0, BOOT_SIZE)), 'boot differs from the snapshot the package is bound to')
    remaining = [step for step in manifest['actions'] if digest(block(current, step['offset'])) != step['after_sha256']]
    return dict(ready=True, partition=name, operation=operation, remaining=remaining, written=not remaining,
                resumed=current != files['before'] and bool(remaining),
                before_sha256=digest(current), after_sha256=digest(files['after']), protected=held)


def write(path, operation, letter=None, say=print):
    """Write a nand-slot package to the slot it names. Returns the result, as saved in the store."""
    files, manifest = read(path, operation, letter)
    part = manifest['partition']
    name, mtd = part['name'], part['mtd']
    review = plan(path, operation, letter)
    if review['written']:
        say(f'{name} already holds the package\'s bytes; nothing written.')
        return review
    stamp, n = time.strftime('%Y%m%d-%H%M%S'), 0
    while True:                 # one directory per run, even for a retry within the same second
        saved = store() / 'slots' / (stamp + (f'-{n}' if n else ''))
        try:
            saved.mkdir(parents=True)
            break
        except FileExistsError:
            n += 1
    current = raw(mtd, SLOT_SIZE)
    outside(current, files, manifest)
    remaining = [step for step in manifest['actions'] if digest(block(current, step['offset'])) != step['after_sha256']]
    require([s['offset'] for s in remaining] == [s['offset'] for s in review['remaining']], f'{name} changed after the preflight')
    (saved / f'{name}-before.raw').write_bytes(current)
    (saved / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    unit.run(f'mkdir -p {STAGE} && chmod 700 {STAGE}')
    for step in review['remaining']:
        data, staged = block(files['after'], step['offset']), f"{STAGE}/block-{step['offset']:x}.raw"
        unit.run(f'cat > {staged}', data, timeout=60)
        require(unit.text(f'sha256sum {staged}').split()[0] == digest(data), 'a staged block arrived with other bytes')
    journal.record(f'slot {operation}', partition=name, before=review['before_sha256'], after=review['after_sha256'], saved=str(saved))
    completed, failure, result = [], None, {}
    try:
        for step in review['remaining']:
            offset = step['offset']
            unit.run(f'/sbin/{WRITER} /dev/mtd{mtd} {offset} {STAGE}/block-{offset:x}.raw', timeout=WRITER_SECONDS)
            require(digest(raw(mtd, ERASE, offset)) == step['after_sha256'], f'raw read-back differs at {offset:#x}')
            completed.append(offset)
        failures, corrected = ecc_counts(part)
        seen = unit.run(f'busybox nanddump --bb=padbad -l {SLOT_SIZE} /dev/mtd{mtd}ro', timeout=180)
        failures_after, corrected_after = ecc_counts(part)
        result['corrected_bits'] = corrected_after - corrected       # a record: the stock copy's own cells, say
        require(seen == files['ecc'] and failures_after == failures, f'{name} does not read back through ECC as the package says')
        say(f'{name} written: {len(completed)} erase blocks, read back raw and through ECC.')
    except BaseException as error:
        failure = error
        raise
    finally:
        try:
            writer_done()
            after = raw(mtd, SLOT_SIZE)
            (saved / f'{name}-after.raw').write_bytes(after)
            held = protected(part)
            result |= dict(completed=completed, after_sha256=digest(after), complete=after == files['after'],
                           protected_unchanged=held == review['protected'])
        except Exception as late:
            if failure is None:
                raise
            result |= dict(completed=completed, readback_error=str(late))
        if failure is not None:
            result['error'] = str(failure)
        (saved / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    require(result['complete'] and result['protected_unchanged'], f'final bytes differ: {name}, or a region that must not change')
    journal.record(f'slot {operation} written', partition=name, after=result['after_sha256'], saved=str(saved))
    return dict(written=True, partition=name, saved=str(saved), **result)
