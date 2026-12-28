# SPDX-License-Identifier: MIT
"""A kernel slot from a declared-bytes package: install a FIT there, or put the stock copy back.

The package is xz-uboot's (`xzboot` nand-slot, schema 3): the slot's raw bytes before and after (mainline
GPMI raw, data then OOB per page), the bytes the slot must read back through ECC afterwards, and the erase
blocks that differ, in write order. Everything NAND-specific (BCH parity, bad-block markers, the FIT's
place) was decided when it was made; this module checks the package against itself and writes exactly it.

The slot is the one the package names, kernel_a or kernel_b, found by its label in the running kernel's table and
checked there by number, place, size and geometry. When the package installs a FIT, the FIT's own tree must agree
with the running table about the slot and every partition the new image attaches. Only that partition is written; the boot partition, the environment and the other slot are
read before and after and must not change. It runs from the recovery image, with the same bounded writer
as the loader installation (one erase block at a time, stopping at the first error, never relocating), a
raw read-back after each block and a read-back of the whole slot through ECC at the end. An interrupted
run resumes from the same package when everything outside its blocks still matches. Install and restore
are the same operation on different packages.
"""
import json
from pathlib import Path

from zlktr_services.delivery import device, nand_io, remote
from zlktr_services.delivery.nand_io import CAPTURED, ecc, ecc_counts, ecc_digest, raw, writer_done
from zlktr_services.image import loader
from zlktr_services.util import journal, keep, render
from zlktr_services.util.errors import require
from zlktr_services.util.hashing import sha256
from zlktr_services.util.store import relative, run_directory

SLOTS = {'a': 'kernel_a', 'b': 'kernel_b'}
STAGE = '/tmp/xs-slot'


def read(path, operation, letter=None):
    """(files, manifest, geometry) of a nand-slot package, checked against itself and the contract of the loader build
    it names. Refused unless it is for one of the two kernel slots (slot `letter`, when given) and for `operation`, its
    files are the ones it names, and its actions are exactly the blocks that differ. manifest['partition'] is then the
    slot to write."""
    path = Path(path).resolve()
    if path.is_dir():
        path /= 'manifest.json'
    manifest = json.loads(path.read_text())
    require(manifest.get('schema') == 3 and manifest.get('kind') == 'nand-slot' and manifest.get('platform') == 'pioneerdj,xdj-xz',
            'not an XDJ-XZ nand-slot package')
    require(manifest.get('operation') == operation, f'a package for {manifest.get("operation")}, not {operation}')
    require(manifest.get('target') in ('hardware', 'emulator'), 'unknown target')
    g = loader.geometry(loader.of(manifest.get('contract')))
    part = manifest.get('partition')
    require(isinstance(part, dict) and part.get('name') in SLOTS.values() and all(part.get(k) == v for k, v in g.sysfs(part['name']).items()),
            f'the package is not for a whole kernel slot: {part}')
    require(letter is None or part['name'] == SLOTS[letter], f"the package is for {part['name']}, not for slot {letter}")
    files = {}
    size = g.sizes[part['name']]
    for name, length in (('before', g.raw(size)), ('after', g.raw(size)), ('ecc', size)):
        record = manifest['files'][name]
        found = (path.parent / record['file']).resolve()
        require(found.parent == path.parent, f'{name} is outside the package')
        data = found.read_bytes()
        require(len(data) == length == record['bytes'] and sha256(data) == record['sha256'], f'{name} is not the file the manifest names')
        files[name] = data
    require(manifest['snapshot'].get(f"{part['name']}_sha256") == sha256(files['before']), 'the snapshot is not the before file')
    actions, offsets = manifest['actions'], [step['offset'] for step in manifest['actions']]
    require(offsets == sorted(set(offsets)), 'actions are not in ascending order, once each')
    for step in actions:
        offset = step['offset']
        require(isinstance(offset, int) and offset % g.erase == 0 and 0 <= offset < size and step['bytes'] == g.erase,
                f"an action outside {part['name']}'s erase blocks: {offset}")
        require(step['nand_offset'] == part['nand_offset'] + offset, f'nand_offset differs from the slot\'s at {offset:#x}')
        require(sha256(g.block(files['before'], offset)) == step['before_sha256'] and sha256(g.block(files['after'], offset)) == step['after_sha256'],
                f'action hashes differ from the files at {offset:#x}')
    differing = [offset for offset in range(0, size, g.erase) if g.block(files['before'], offset) != g.block(files['after'], offset)]
    require(differing == offsets, 'the actions are not exactly the blocks that differ between before and after')
    return files, manifest, g


def protected(g, part):
    """{name: sha256} of the regions that must not change: everything a capture reads but the slot itself. The
    boot partition raw; the environment and the other slot through ECC, since a factory copy's marginal cells
    can change raw bits between reads."""
    return {name: sha256(raw(g, name, g.sizes[name])) if name == 'boot' else ecc_digest(name, g.sizes[name])
            for name in CAPTURED if name != part['name']}


def outside(g, current, files, manifest):
    """Refused unless the slot equals the package's before in every block the package does not write: the one
    rule for where it is. Inside the package's blocks anything goes; they are erased and rewritten, and a
    factory copy's marginal cells read differently from one read to the next."""
    steps, name = {step['offset'] for step in manifest['actions']}, manifest['partition']['name']
    for offset in range(0, g.sizes[name], g.erase):
        if offset not in steps:
            require(g.block(current, offset) == g.block(files['before'], offset), f'{name} differs outside the package\'s blocks at {offset:#x}')


def plan(path, operation=None, letter=None):
    """Read-only admission on the controller: what is left to write, and the hashes that must stay. Without
    `operation`, the package's own."""
    if operation is None:
        operation = json.loads((Path(path) / 'manifest.json' if Path(path).is_dir() else Path(path)).read_text()).get('operation')
    files, manifest, g = read(path, operation, letter)
    part = manifest['partition']
    name = part['name']
    nand_io.preflight(manifest['target'], 'a kernel slot', g)
    table = device.running(located=True)
    device.placed(part, table)
    tree = device.fit_tree(files['ecc'])
    if tree is not None:
        device.check(tree, {name} | device.attaches(tree), table)
    current = raw(g, name, g.sizes[name])
    outside(g, current, files, manifest)
    held = protected(g, part)
    # the package is bound to the controller by its boot partition, read raw (the regions read through ECC
    # cannot be compared with a capture's raw hashes)
    want = manifest['snapshot'].get('boot_sha256')
    require(want is None or want == sha256(raw(g, 'boot', g.sizes['boot'])), 'boot differs from the snapshot the package is bound to')
    remaining = [step for step in manifest['actions'] if sha256(g.block(current, step['offset'])) != step['after_sha256']]
    return dict(ready=True, partition=name, operation=operation, remaining=remaining, written=not remaining,
                resumed=current != files['before'] and bool(remaining),
                before_sha256=sha256(current), after_sha256=sha256(files['after']), protected=held)


def write(path, operation, letter=None, say=print):
    """Write a nand-slot package to the slot it names. Returns the result, as saved in the store."""
    files, manifest, g = read(path, operation, letter)
    part = manifest['partition']
    name = part['name']
    review = plan(path, operation, letter)
    if review['written']:
        say(f'{name} already holds the package\'s bytes; nothing written.')
        return review
    saved = run_directory('slots')
    current = raw(g, name, g.sizes[name])
    outside(g, current, files, manifest)
    remaining = [step for step in manifest['actions'] if sha256(g.block(current, step['offset'])) != step['after_sha256']]
    require([s['offset'] for s in remaining] == [s['offset'] for s in review['remaining']], f'{name} changed after the preflight')
    keep.whole(saved / f'{name}-before.raw', current)
    render.write(saved / 'manifest.json', manifest)
    staged = remote.stage(STAGE, {f"block-{step['offset']:x}.raw": g.block(files['after'], step['offset']) for step in review['remaining']})
    journal.record(f'slot {operation}', partition=name, before=review['before_sha256'], after=review['after_sha256'], saved=relative(saved))
    completed, failure, result = [], None, {}
    try:
        for step in review['remaining']:
            offset = step['offset']
            nand_io.write_block(g, name, offset, staged[f'block-{offset:x}.raw'], step['after_sha256'])
            completed.append(offset)
        failures, corrected = ecc_counts(name)
        seen = ecc(name, g.sizes[name])
        failures_after, corrected_after = ecc_counts(name)
        result['corrected_bits'] = corrected_after - corrected       # a record: the stock copy's own cells, say
        require(seen == files['ecc'] and failures_after == failures, f'{name} does not read back through ECC as the package says')
        say(f'{name} written: {len(completed)} erase blocks, read back raw and through ECC.')
    except BaseException as error:
        failure = error
        raise
    finally:
        try:
            writer_done()
            after = raw(g, name, g.sizes[name])
            (saved / f'{name}-after.raw').write_bytes(after)
            held = protected(g, part)
            result |= dict(completed=completed, after_sha256=sha256(after), complete=after == files['after'],
                           protected_unchanged=held == review['protected'])
        except Exception as late:
            if failure is None:
                raise
            result |= dict(completed=completed, readback_error=str(late))
        if failure is not None:
            result['error'] = str(failure)
        render.write(saved / 'result.json', result)
    require(result['complete'] and result['protected_unchanged'], f'final bytes differ: {name}, or a region that must not change')
    journal.record(f'slot {operation} written', partition=name, after=result['after_sha256'], saved=relative(saved))
    return dict(written=True, partition=name, saved=relative(saved), **result)
