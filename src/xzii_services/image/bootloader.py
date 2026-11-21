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

  copy 1   header-erase (the copy's first block, erased: the ROM then finds no copy 1 and starts copy 2;
           no such step when that block is already erased), the copy's other blocks, the FCBs, and last
           the header (the first block's content)
  copy 2   the copy's blocks, then the FCBs

The FCB blocks go one at a time, the first block last, so three of four are whole at any moment.
"""
import json
from pathlib import Path

from .fdt import require
from .nand import BOOT_SIZE, COPY_SIZE, COPY_STARTS, ENV_SIZE, ERASE, FCB_PAGES, PAGE, RAW_PAGE, check_fcb, physical
from .payload import digest

RAW_BLOCK = ERASE // PAGE * RAW_PAGE
RAW_BOOT = BOOT_SIZE // PAGE * RAW_PAGE
ERASED = b'\xff' * RAW_BLOCK
PARTITION = dict(name='boot', mtd=0, nand_offset=0, size=BOOT_SIZE, erasesize=ERASE, writesize=PAGE,
                 oobsize=RAW_PAGE - PAGE, bad_blocks=0)
FCB_BLOCKS = tuple(page * PAGE for page in FCB_PAGES)
# Pages of each erase block that carry the factory bad-block marker: Linux and U-Boot read the marker
# byte (the first OOB byte of the page as the driver gives it) and take the block as bad unless it is 0xFF.
MARKER_PAGES = (0, 1)


def block(data, offset):
    """The raw bytes of the erase block at `offset` (in data bytes from the partition's start)."""
    at = offset // PAGE * RAW_PAGE
    return data[at:at + RAW_BLOCK]


def content(step, files):
    """The raw block a step leaves at its offset."""
    return ERASED if step['source'] == 'erased' else block(files['after'], step['offset'])


def states(files, steps):
    """The partition before the first step and after each one: len(steps) + 1 images."""
    image, result = bytearray(files['before']), [files['before']]
    for step in steps:
        at = step['offset'] // PAGE * RAW_PAGE
        image[at:at + RAW_BLOCK] = content(step, files)
        result.append(bytes(image))
    return result


def check_order(copy, steps, blank):
    """The steps' places, kinds and order. `blank`: copy 1's first block is already erased in the before file,
    so the ROM already finds no copy 1 and there is no header-erase to do."""
    start = COPY_STARTS[copy - 1]
    kinds, offsets = [step['kind'] for step in steps], [step['offset'] for step in steps]
    for step in steps:
        offset, kind = step['offset'], step['kind']
        require(isinstance(offset, int) and offset % ERASE == 0 and step.get('bytes') == ERASE, f'a step that is not one erase block: {offset}')
        require(step.get('source') in ('after', 'erased') and (step['source'] == 'erased') == (kind == 'header-erase'),
                f'only the header-erase step leaves an erased block: {offset:#x}')
        if kind == 'fcb':
            require(offset in FCB_BLOCKS, f'an fcb step outside the FCB blocks: {offset:#x}')
        elif kind in ('header-erase', 'header'):
            require(copy == 1 and offset == start, f'a {kind} step that is not copy 1\'s first block: {offset:#x}')
        else:
            require(kind == 'firmware' and start <= offset < start + COPY_SIZE and not (copy == 1 and offset == start),
                    f'a step outside loader copy {copy} and the FCB blocks: {kind} at {offset:#x}')
    body = steps
    if copy == 1 and steps:
        first = [] if blank else ['header-erase']
        require(kinds[:len(first)] == first and kinds[-1] == 'header' and kinds.count('header-erase') == len(first) and kinds.count('header') == 1,
                'copy 1 is written between one header-erase, first (none when its first block is already erased), and one header, last')
        body = steps[len(first):-1]
    require(len({step['offset'] for step in body}) == len(body), 'an offset repeats; only the header pair shares one')
    firmware = [step['offset'] for step in body if step['kind'] == 'firmware']
    control = [step['offset'] for step in body if step['kind'] == 'fcb']
    require([step['kind'] for step in body] == ['firmware'] * len(firmware) + ['fcb'] * len(control),
            'the FCB steps come after the copy\'s own blocks')
    require(firmware == sorted(firmware) and control == sorted(control, reverse=True),
            'the copy\'s blocks ascend and the FCB blocks descend, the first FCB block last')
    return offsets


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
    require(manifest.get('partition') == PARTITION, f'the package is not for the boot partition as this controller has it: {manifest.get("partition")}')
    files = {}
    for name, size in (('before', RAW_BOOT), ('after', RAW_BOOT), ('env', ENV_SIZE // PAGE * RAW_PAGE), ('ecc', COPY_SIZE)):
        record = manifest['files'][name]
        found = (path.parent / record['file']).resolve()
        require(found.parent == path.parent, f'{name} is outside the package')
        data = found.read_bytes()
        require(len(data) == size == record['bytes'] and digest(data) == record['sha256'], f'{name} is not the file the manifest names')
        files[name] = data
    require(manifest['snapshot'].get('boot_sha256') == digest(files['before']) and manifest['snapshot'].get('env_sha256') == digest(files['env']),
            'the snapshot is not the before and environment files')
    start = COPY_STARTS[copy - 1]
    require(manifest.get('ecc') == dict(offset=start, bytes=COPY_SIZE, file=manifest['files']['ecc']['file']),
            'the ECC read-back is not the whole of the package\'s copy')
    steps = manifest['steps']
    offsets = check_order(copy, steps, block(files['before'], start) == ERASED)
    held = {}                               # what each offset holds as the steps go
    for step in steps:
        offset, after = step['offset'], content(step, files)
        before = held.get(offset, block(files['before'], offset))
        require(digest(before) == step['before_sha256'] and digest(after) == step['after_sha256'], f'step hashes differ from the files at {offset:#x}')
        require(before != after, f'a step that changes nothing at {offset:#x}')
        if step['kind'] in ('firmware', 'header'):
            for page in MARKER_PAGES:
                require(after[page * RAW_PAGE + PAGE] == 0xff, f'a bad-block marker at {offset:#x}: the block would be taken as bad')
        held[offset] = after
    require(all(data == block(files['after'], offset) for offset, data in held.items()), 'the steps do not end at the after file')
    # Every block that differs has a step, and only the header pair may rewrite a block to what it held:
    # a copy 1 whose first block does not change is still taken out of the ROM's sight while it is written.
    differing = {offset for offset in range(0, BOOT_SIZE, ERASE) if block(files['before'], offset) != block(files['after'], offset)}
    require(differing <= set(offsets) and set(offsets) - differing <= {start}, 'the steps are not exactly the blocks that differ between before and after')
    # What the ROM will be told: the after file's four FCBs agree on both copies' lengths, and they are the declared ones.
    after = physical(files['after'])
    counts = {check_fcb(after[page * RAW_PAGE:(page + 1) * RAW_PAGE]) for page in FCB_PAGES}
    require(len(counts) == 1, 'the after file\'s FCB copies disagree')
    pages, other = manifest.get('firmware_pages'), manifest.get('other_copy', {})
    require(isinstance(pages, int) and 0 < pages * PAGE <= COPY_SIZE and other.get('copy') == 3 - copy, 'the package does not declare both copies\' extents')
    declared = (pages, other.get('pages')) if copy == 1 else (other.get('pages'), pages)
    require(next(iter(counts)) == declared, f'the after file\'s FCBs give the copies {next(iter(counts))} pages, the package declares {declared}')
    tools = manifest.get('tools_sha256', {})
    require(set(tools) == {'writer', 'reboot'} and all(isinstance(value, str) and len(value) == 64 for value in tools.values()),
            'the package does not bind the recovery tools')
    return files, manifest
