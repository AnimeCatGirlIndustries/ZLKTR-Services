# SPDX-License-Identifier: GPL-3.0-only
"""A nand-boot package: one loader copy of the boot partition, as declared bytes and ordered steps.

The package is xz-uboot's (`xzboot boot-package`, schema 3): the boot partition's raw bytes before and
after (mainline GPMI raw, data then OOB per page), the environment as snapshotted, the bytes the copy must
read back through ECC afterwards, and the steps that take the partition from before to after, in the order
they are written. Everything NAND-specific (BCH parity, the FCBs, the firmware's place) was decided when it
was made, by the loader build the package names (its contract, read from the loader store): the NAND's page and
erase sizes, the boot partition's size and layout come from that contract, and that build has checked the FCBs.
This module checks the package against itself and its contract; delivery/bootloader.py writes exactly it.

The boot partition holds four FCB blocks, then loader copy 1 (what the ROM starts at power-on) and loader
copy 2 (what it starts on a secondary restart, or when copy 1 has no header). A package is for one copy:
its steps lie in that copy and the FCB blocks, and nowhere else. The order is what keeps a startable copy
through an interrupted write, so it is checked here and not left to the producer alone:

  copy 1   fcb-redirect: each FCB pointed at copy 2 (word 104 = 1024, both counts copy 2's), from the
           redirect file; then the copy's blocks; then each FCB pointed back at copy 1 with its new count
           (the after file). Copy 1 is never in the ROM's sight while it is written.
  copy 2   the copy's blocks, then the FCBs

The FCB blocks go one at a time, the first block last, so three of four are whole at any moment and a torn
one fails its checksum: every valid FCB points at a complete copy throughout.
"""
import json
from pathlib import Path

from xzii_services.util.errors import require
from xzii_services.util.hashing import sha256

from . import loader

# Pages of each erase block that carry the factory bad-block marker: Linux and U-Boot read the marker
# byte (the first OOB byte of the page as the driver gives it) and take the block as bad unless it is 0xFF.
MARKER_PAGES = (0, 1)


def fcb_blocks(g):
    """The data offsets of the erase blocks holding FCBs."""
    return tuple(page * g.page for page in g.fcb_pages)


def content(g, step, files):
    """The raw block a step leaves at its offset: from the after file, or the redirect file for fcb-redirect."""
    return g.block(files[step['source']], step['offset'])


def states(g, files, steps):
    """The partition before the first step and after each one: len(steps) + 1 images."""
    image, result = bytearray(files['before']), [files['before']]
    for step in steps:
        at = g.raw(step['offset'])
        image[at:at + g.raw_block] = content(g, step, files)
        result.append(bytes(image))
    return result


def check_order(g, copy, steps):
    """The steps' places, kinds and order: copy 1 inside its FCBs' redirect and return, copy 2 before its FCBs."""
    (start, size), blocks = g.copies[copy - 1], fcb_blocks(g)
    descending = sorted(blocks, reverse=True)
    for step in steps:
        offset, kind = step['offset'], step['kind']
        require(isinstance(offset, int) and offset % g.erase == 0 and step.get('bytes') == g.erase, f'a step that is not one erase block: {offset}')
        require(kind in ('fcb-redirect', 'firmware', 'fcb'), f'an unknown step kind: {kind}')
        require(step.get('source') == ('redirect' if kind == 'fcb-redirect' else 'after'), f'a {kind} step from the wrong file at {offset:#x}')
        if kind == 'firmware':
            require(start <= offset < start + size, f'a step outside loader copy {copy} and the FCB blocks: {kind} at {offset:#x}')
        else:
            require(offset in blocks, f'an {kind} step outside the FCB blocks: {offset:#x}')
    kinds = [step['kind'] for step in steps]
    firmware = [step['offset'] for step in steps if step['kind'] == 'firmware']
    require(firmware == sorted(set(firmware)), 'the copy\'s blocks ascend, once each')
    if copy == 1 and steps:
        n = len(blocks)
        require(kinds == ['fcb-redirect'] * n + ['firmware'] * len(firmware) + ['fcb'] * n,
                'copy 1 is written between all four FCBs redirected to copy 2, first, and all four returned to it, last')
        require([s['offset'] for s in steps if s['kind'] == 'fcb-redirect'] == descending == [s['offset'] for s in steps if s['kind'] == 'fcb'],
                'the FCB blocks are redirected and returned in descending order, the first FCB block last')
    else:
        control = [step['offset'] for step in steps if step['kind'] == 'fcb']
        require(kinds == ['firmware'] * len(firmware) + ['fcb'] * len(control), 'the FCB steps come after the copy\'s own blocks')
        require(control == sorted(set(control), reverse=True), 'the FCB blocks descend, the first FCB block last')
    return [step['offset'] for step in steps]


def read(path, operation=None):
    """(files, manifest, geometry) of a nand-boot package, checked against itself and the contract of the loader build
    it names: its files are the ones it names, its steps are in the order that keeps a startable copy, chain from the
    before file to the after file, and touch exactly the blocks that differ, all of them in its copy and the FCBs."""
    path = Path(path).resolve()
    if path.is_dir():
        path /= 'manifest.json'
    manifest = json.loads(path.read_text())
    require(manifest.get('schema') == 3 and manifest.get('kind') == 'nand-boot' and manifest.get('platform') == 'pioneerdj,xdj-xz',
            'not an XDJ-XZ nand-boot package')
    require(manifest.get('operation') in ('install', 'restore'), 'unknown operation')
    require(operation is None or manifest['operation'] == operation, f'a package for {manifest["operation"]}, not {operation}')
    require(manifest.get('target') in ('hardware', 'emulator'), 'unknown target')
    copy = manifest.get('copy')
    require(copy in (1, 2), 'the package names no loader copy')
    g = loader.geometry(loader.of(manifest.get('contract')))
    require(len(g.copies) == 2 and g.fcb_pages, 'the package\'s loader contract does not lay out the boot partition')
    part = manifest.get('partition')
    require(isinstance(part, dict) and part.get('name') == 'boot' and all(part.get(k) == v for k, v in g.sysfs('boot').items()),
            f'the package is not for the whole boot partition: {part}')
    require(('redirect' in manifest['files']) == (copy == 1), 'a copy 1 package has a redirect file, and only it')
    files = {}
    (start, copy_size), boot = g.copies[copy - 1], g.raw(g.sizes['boot'])
    names = (('before', boot), ('after', boot), ('env', g.raw(g.sizes['env'])), ('ecc', copy_size))
    for name, size in names + ((('redirect', boot),) if copy == 1 else ()):
        record = manifest['files'][name]
        found = (path.parent / record['file']).resolve()
        require(found.parent == path.parent, f'{name} is outside the package')
        data = found.read_bytes()
        require(len(data) == size == record['bytes'] and sha256(data) == record['sha256'], f'{name} is not the file the manifest names')
        files[name] = data
    require(manifest['snapshot'].get('boot_sha256') == sha256(files['before']) and manifest['snapshot'].get('env_sha256') == sha256(files['env']),
            'the snapshot is not the before and environment files')
    require(manifest.get('ecc') == dict(offset=start, bytes=copy_size, file=manifest['files']['ecc']['file']),
            'the ECC read-back is not the whole of the package\'s copy')
    steps = manifest['steps']
    offsets = check_order(g, copy, steps)
    held = {}                               # what each offset holds as the steps go
    for step in steps:
        offset, after = step['offset'], content(g, step, files)
        before = held.get(offset, g.block(files['before'], offset))
        require(sha256(before) == step['before_sha256'] and sha256(after) == step['after_sha256'], f'step hashes differ from the files at {offset:#x}')
        require(before != after, f'a step that changes nothing at {offset:#x}')
        if step['kind'] == 'firmware':
            for page in MARKER_PAGES:
                require(after[page * g.raw_page + g.page] == 0xff, f'a bad-block marker at {offset:#x}: the block would be taken as bad')
        held[offset] = after
    require(all(data == g.block(files['after'], offset) for offset, data in held.items()), 'the steps do not end at the after file')
    # Every block that differs has a step; copy 1's steps also redirect and return an FCB whose final bytes are its old ones.
    differing = {offset for offset in range(0, g.sizes['boot'], g.erase) if g.block(files['before'], offset) != g.block(files['after'], offset)}
    require(differing <= set(offsets) and set(offsets) - differing <= (set(fcb_blocks(g)) if copy == 1 else set()),
            'the steps are not exactly the blocks that differ between before and after')
    pages, other = manifest.get('firmware_pages'), manifest.get('other_copy', {})
    require(isinstance(pages, int) and 0 < pages * g.page <= copy_size and other.get('copy') == 3 - copy, 'the package does not declare both copies\' extents')
    if copy == 1:
        # The redirect file: the before file with only its FCBs changed (what they say, the loader build checked)
        redirect = files['redirect']
        require(all(g.block(redirect, o) == g.block(files['before'], o) for o in range(0, g.sizes['boot'], g.erase) if o not in fcb_blocks(g)),
                'the redirect file differs from the before file outside the FCB blocks')
    tools = manifest.get('tools_sha256', {})
    require(set(tools) == {'writer', 'reboot'} and all(isinstance(value, str) and len(value) == 64 for value in tools.values()),
            'the package does not bind the recovery tools')
    return files, manifest, g
