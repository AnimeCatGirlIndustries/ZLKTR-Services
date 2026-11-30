# SPDX-License-Identifier: GPL-3.0-only
"""A nand-boot package: one loader copy of the boot partition, as declared bytes and ordered steps.

The package is xz-uboot's (`xzboot boot-package`, schema 3): the boot partition's raw bytes before and
after (mainline GPMI raw, data then OOB per page), the environment as snapshotted, the bytes the copy must
read back through ECC afterwards, and the steps that take the partition from before to after, in the order
they are written. Everything NAND-specific (BCH parity, the FCBs, the firmware's place) was decided when it
was made. This module checks the package against itself; delivery/bootloader.py writes exactly it.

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

from .nand import BOOT_SIZE, COPY_SIZE, COPY_STARTS, ENV_SIZE, ERASE, FCB_PAGES, PAGE, RAW_PAGE, check_fcb, physical

RAW_BLOCK = ERASE // PAGE * RAW_PAGE
RAW_BOOT = BOOT_SIZE // PAGE * RAW_PAGE
# The boot partition's geometry as a package must state it; where it is comes from the running kernel's table
GEOMETRY = dict(name='boot', size=BOOT_SIZE, erasesize=ERASE, writesize=PAGE, oobsize=RAW_PAGE - PAGE, bad_blocks=0)
FCB_BLOCKS = tuple(page * PAGE for page in FCB_PAGES)
# Pages of each erase block that carry the factory bad-block marker: Linux and U-Boot read the marker
# byte (the first OOB byte of the page as the driver gives it) and take the block as bad unless it is 0xFF.
MARKER_PAGES = (0, 1)


def block(data, offset):
    """The raw bytes of the erase block at `offset` (in data bytes from the partition's start)."""
    at = offset // PAGE * RAW_PAGE
    return data[at:at + RAW_BLOCK]


def content(step, files):
    """The raw block a step leaves at its offset: from the after file, or the redirect file for fcb-redirect."""
    return block(files[step['source']], step['offset'])


def states(files, steps):
    """The partition before the first step and after each one: len(steps) + 1 images."""
    image, result = bytearray(files['before']), [files['before']]
    for step in steps:
        at = step['offset'] // PAGE * RAW_PAGE
        image[at:at + RAW_BLOCK] = content(step, files)
        result.append(bytes(image))
    return result


def check_order(copy, steps):
    """The steps' places, kinds and order: copy 1 inside its FCBs' redirect and return, copy 2 before its FCBs."""
    start, descending = COPY_STARTS[copy - 1], sorted(FCB_BLOCKS, reverse=True)
    for step in steps:
        offset, kind = step['offset'], step['kind']
        require(isinstance(offset, int) and offset % ERASE == 0 and step.get('bytes') == ERASE, f'a step that is not one erase block: {offset}')
        require(kind in ('fcb-redirect', 'firmware', 'fcb'), f'an unknown step kind: {kind}')
        require(step.get('source') == ('redirect' if kind == 'fcb-redirect' else 'after'), f'a {kind} step from the wrong file at {offset:#x}')
        if kind == 'firmware':
            require(start <= offset < start + COPY_SIZE, f'a step outside loader copy {copy} and the FCB blocks: {kind} at {offset:#x}')
        else:
            require(offset in FCB_BLOCKS, f'an {kind} step outside the FCB blocks: {offset:#x}')
    kinds = [step['kind'] for step in steps]
    firmware = [step['offset'] for step in steps if step['kind'] == 'firmware']
    require(firmware == sorted(set(firmware)), 'the copy\'s blocks ascend, once each')
    if copy == 1 and steps:
        require(kinds == ['fcb-redirect'] * 4 + ['firmware'] * len(firmware) + ['fcb'] * 4,
                'copy 1 is written between all four FCBs redirected to copy 2, first, and all four returned to it, last')
        require([s['offset'] for s in steps if s['kind'] == 'fcb-redirect'] == descending == [s['offset'] for s in steps if s['kind'] == 'fcb'],
                'the FCB blocks are redirected and returned in descending order, the first FCB block last')
    else:
        control = [step['offset'] for step in steps if step['kind'] == 'fcb']
        require(kinds == ['firmware'] * len(firmware) + ['fcb'] * len(control), 'the FCB steps come after the copy\'s own blocks')
        require(control == sorted(set(control), reverse=True), 'the FCB blocks descend, the first FCB block last')
    return [step['offset'] for step in steps]


def read(path, operation=None):
    """(files, manifest) of a nand-boot package, checked against itself: its files are the ones it names,
    its steps are in the order that keeps a startable copy, chain from the before file to the after file,
    and touch exactly the blocks that differ, all of them in its copy and the FCBs."""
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
    part = manifest.get('partition')
    require(isinstance(part, dict) and all(part.get(k) == v for k, v in GEOMETRY.items()), f'the package is not for the whole boot partition: {part}')
    require(('redirect' in manifest['files']) == (copy == 1), 'a copy 1 package has a redirect file, and only it')
    files = {}
    names = (('before', RAW_BOOT), ('after', RAW_BOOT), ('env', ENV_SIZE // PAGE * RAW_PAGE), ('ecc', COPY_SIZE))
    for name, size in names + ((('redirect', RAW_BOOT),) if copy == 1 else ()):
        record = manifest['files'][name]
        found = (path.parent / record['file']).resolve()
        require(found.parent == path.parent, f'{name} is outside the package')
        data = found.read_bytes()
        require(len(data) == size == record['bytes'] and sha256(data) == record['sha256'], f'{name} is not the file the manifest names')
        files[name] = data
    require(manifest['snapshot'].get('boot_sha256') == sha256(files['before']) and manifest['snapshot'].get('env_sha256') == sha256(files['env']),
            'the snapshot is not the before and environment files')
    start = COPY_STARTS[copy - 1]
    require(manifest.get('ecc') == dict(offset=start, bytes=COPY_SIZE, file=manifest['files']['ecc']['file']),
            'the ECC read-back is not the whole of the package\'s copy')
    steps = manifest['steps']
    offsets = check_order(copy, steps)
    held = {}                               # what each offset holds as the steps go
    for step in steps:
        offset, after = step['offset'], content(step, files)
        before = held.get(offset, block(files['before'], offset))
        require(sha256(before) == step['before_sha256'] and sha256(after) == step['after_sha256'], f'step hashes differ from the files at {offset:#x}')
        require(before != after, f'a step that changes nothing at {offset:#x}')
        if step['kind'] == 'firmware':
            for page in MARKER_PAGES:
                require(after[page * RAW_PAGE + PAGE] == 0xff, f'a bad-block marker at {offset:#x}: the block would be taken as bad')
        held[offset] = after
    require(all(data == block(files['after'], offset) for offset, data in held.items()), 'the steps do not end at the after file')
    # Every block that differs has a step; copy 1's steps also redirect and return an FCB whose final bytes are its old ones.
    differing = {offset for offset in range(0, BOOT_SIZE, ERASE) if block(files['before'], offset) != block(files['after'], offset)}
    require(differing <= set(offsets) and set(offsets) - differing <= (set(FCB_BLOCKS) if copy == 1 else set()),
            'the steps are not exactly the blocks that differ between before and after')
    # What the ROM will be told: the after file's four FCBs agree on both copies' lengths, and they are the declared ones.
    after = physical(files['after'])
    counts = {check_fcb(after[page * RAW_PAGE:(page + 1) * RAW_PAGE]) for page in FCB_PAGES}
    require(len(counts) == 1, 'the after file\'s FCB copies disagree')
    pages, other = manifest.get('firmware_pages'), manifest.get('other_copy', {})
    require(isinstance(pages, int) and 0 < pages * PAGE <= COPY_SIZE and other.get('copy') == 3 - copy, 'the package does not declare both copies\' extents')
    declared = (pages, other.get('pages')) if copy == 1 else (other.get('pages'), pages)
    require(next(iter(counts)) == declared, f'the after file\'s FCBs give the copies {next(iter(counts))} pages, the package declares {declared}')
    if copy == 1:
        # The redirect file: the before file with only its four FCBs changed, each pointing at copy 2 whole.
        redirect = files['redirect']
        require(all(block(redirect, o) == block(files['before'], o) for o in range(0, BOOT_SIZE, ERASE) if o not in FCB_BLOCKS),
                'the redirect file differs from the before file outside the FCB blocks')
        moved = physical(redirect)
        for page in FCB_PAGES:
            got = check_fcb(moved[page * RAW_PAGE:(page + 1) * RAW_PAGE], redirect=True)
            require(got == (other['pages'], other['pages']), f'a redirected FCB does not give copy 2\'s {other["pages"]} pages: {got}')
    tools = manifest.get('tools_sha256', {})
    require(set(tools) == {'writer', 'reboot'} and all(isinstance(value, str) and len(value) == 64 for value in tools.values()),
            'the package does not bind the recovery tools')
    return files, manifest
