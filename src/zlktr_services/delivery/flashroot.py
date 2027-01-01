# SPDX-License-Identifier: MIT
"""The root on the deck's own flash: laying the flash root's partition out on a unit, and changing its system
(`xs flashroot`).

What is laid out is a system volume, zlktr-xz's store artifact (kind `system-volume`): its UBIFS image and, in its
manifest, the layout it was made for (xz-linux's xz/docs/kernel/notes/flash-root.md): the partition by name, where it
starts and ends, the NAND's erase size, and the volumes (`system` holding the image, `config`, and `data` taking the
rest). Nothing of the layout is kept here. A unit's partition is not blank (stock's settings, program and display data
are there, two of them UBI), and an attach alone would take stock's volume for its own, so the layout starts by
formatting the whole partition (ubiformat, which keeps the erase counters it can read). Once it is laid out, its
`config` and `data` hold the unit's own state, and a new system replaces the `system` volume alone.

    plan     read-only: the running kernel's partition against the layout, its bad blocks, that nothing has it
             attached, the image, the recovery image's tools, and which of install or update the chip takes
    install  a chip not laid out to the layout: save the whole partition first, then ubiformat, attach, the volumes,
             the image by volume update, a read-back of the image through UBI, detach
    update   a chip laid out to the layout: attach, save the system volume, write the image into it alone by volume
             update, read it back; config and data hashed before and after and refused unless the same; detach
    restore  the way back from a recorded save: an install's, the whole partition erased and written back; an
             update's, the system volume alone written back; each read back. Or from a whole-NAND snapshot
             (snapshot.json, nand.data): the partition's span of it, by offset, written back the same way, the unit's
             partition saved first. `--plan` runs a restore up to its first write

It runs from the recovery image: its kernel has UBI and attaches nothing at boot, and its root carries mtd-utils (found
on its PATH, each answering as mtd-utils). On an image that attached the partition, the deck has `config` and `data`
mounted; nothing here detaches it.
"""
import json
from pathlib import Path
import re
import struct
import time
import zlib

from zlktr_services import unit
from zlktr_services.delivery import device, remote
from zlktr_services.util import journal, keep, render
from zlktr_services.util.errors import Refused, require
from zlktr_services.util.hashing import sha256
from zlktr_services.util.render import shell
from zlktr_services.util.store import relative, run_directory

KIND = 'system-volume'
VOLUME_READ_SECONDS = 900     # a whole volume read or hashed on the controller
STAGE = '/tmp/xs-flashroot'
# The UBIFS image: its first node is the superblock (fs/ubifs/ubifs-media.h)
UBIFS_MAGIC, UBIFS_SB_NODE = 0x06101831, 6
# The recovery image's mtd-utils this uses
TOOLS = ('ubiformat', 'ubiattach', 'ubidetach', 'ubimkvol', 'ubiupdatevol', 'nanddump', 'nandwrite', 'flash_erase', 'mtdinfo')
# UBI's headers on the flash (drivers/mtd/ubi/ubi-media.h): big-endian, each with a CRC-32 that UBI starts at all ones
# and does not invert at the end
EC_MAGIC, VID_MAGIC, HEADER = b'UBI#', b'UBI!', 64
LAYOUT_VOLUME, RECORD, RECORDS = 0x7FFFEFFF, 172, 128
# A raw page (its data and spare area) with fewer zero bits than this is erased with bit flips; a page programmed
# with all-0xFF data carries the ECC's parity, far more
FLIPS = 16


def system_volume(path):
    """(image bytes, its sha256, layout) of a system-volume store entry (its directory or manifest), checked: the image
    is the one its manifest names, a UBIFS image no larger than the manifest allows, for a layout that holds it."""
    path = Path(path)
    if path.is_dir():
        path /= 'manifest.json'
    manifest = json.loads(path.read_text())
    require(manifest.get('kind') == KIND, f'{path} is not a {KIND}')
    data = (path.parent / manifest['image']).read_bytes()
    digest = sha256(data)
    require(digest == manifest.get('sha256') and len(data) == manifest.get('bytes'), f'{path.parent} holds another image than its manifest names')
    require(len(data) <= manifest.get('limit_bytes', 0), f'the image is {len(data)} bytes, more than its {manifest.get("limit_bytes")}')
    require(len(data) >= 24, f'{path.parent} holds too short an image to be UBIFS')
    magic, = struct.unpack_from('<I', data, 0)
    require(magic == UBIFS_MAGIC and data[20] == UBIFS_SB_NODE, f'{path.parent} is not a UBIFS image (its first node is not a superblock)')
    layout = manifest['layout']
    volumes = [(v['name'], v['bytes']) for v in layout['volumes']]
    require(volumes and all(size for _, size in volumes[:-1]), 'the layout\'s volumes are not sized, but for the last')
    require((dict(volumes).get(layout['volume']) or 0) >= len(data), f'the image does not fit the {layout["volume"]} volume')
    return data, digest, layout


def _crc(data):
    return zlib.crc32(data) ^ 0xFFFFFFFF


def _header(data, magic):
    return len(data) == HEADER and data[:4] == magic and _crc(data[:60]) == struct.unpack_from('>I', data, 60)[0]


def ubi_table(data, erase):
    """The UBI volume table a partition's good blocks (read through ECC, bad ones skipped) carry, read from the flash
    without attaching: {'leb_bytes', 'volumes': [{'id', 'name', 'bytes', 'updating'}]}. None unless every block is
    UBI's (an erase counter header, or erased) of one image, with a volume table whose records pass their check."""
    images, table, leb = set(), None, None
    for start in range(0, len(data), erase):
        block = data[start:start + erase]
        ec = block[:HEADER]
        if ec == b'\xff' * HEADER:
            continue
        if not _header(ec, EC_MAGIC):
            return None
        vid_offset, data_offset, image = struct.unpack_from('>III', ec, 16)
        images.add(image)
        vid = block[vid_offset:vid_offset + HEADER]
        if table is None and _header(vid, VID_MAGIC) and struct.unpack_from('>I', vid, 8)[0] == LAYOUT_VOLUME:
            table, leb = _records(block[data_offset:], erase - data_offset), erase - data_offset
    if len(images) != 1 or table is None:
        return None
    return {'leb_bytes': leb, 'volumes': table}


def _records(data, leb):
    """The volume table's records (struct ubi_vtbl_record), or None when one fails its check."""
    volumes = []
    for number in range(min(RECORDS, leb // RECORD)):
        record = data[number * RECORD:(number + 1) * RECORD]
        if _crc(record[:-4]) != struct.unpack_from('>I', record, RECORD - 4)[0]:
            return None
        reserved, _, pad, _, updating, length = struct.unpack_from('>IIIBBH', record)
        if reserved:
            volumes.append({'id': number, 'name': record[16:16 + length].decode(errors='replace'),
                            'bytes': reserved * (leb - pad), 'updating': bool(updating)})
    return volumes


def operation(layout, table):
    """Which writer a chip takes: 'update' when its UBI already carries the layout's volumes, numbered in its order,
    each sized one at its size in whole logical blocks; else 'install'."""
    if not table:
        return 'install'
    leb = table['leb_bytes']
    want = [(number, v['name'], -(-v['bytes'] // leb) * leb if v['bytes'] else None) for number, v in enumerate(layout['volumes'])]
    have = [(v['id'], v['name'], v['bytes']) for v in table['volumes']]
    fits = len(have) == len(want) and all(found[:2] == wanted[:2] and wanted[2] in (None, found[2])
                                          for found, wanted in zip(have, want, strict=True))
    return 'update' if fits else 'install'


def partition(layout, table=None):
    """The running kernel's partition the layout names, refused unless it is where the layout puts it, as large, in the
    layout's erase blocks."""
    part = layout['partition']
    table = device.running(located=True) if table is None else table
    if part['name'] not in table:
        raise Refused(f'the controller shows no partition named {part["name"]}: its kernel has another table')
    found = table[part['name']]
    want = (part['start_bytes'], part['end_bytes'] - part['start_bytes'], layout['erase_block_bytes'])
    require((found.offset, found.size, found.erase) == want,
            f'{part["name"]} is {found.size} bytes at {found.offset} in {found.erase}-byte blocks; the layout has {want[1]} at {want[0]} in {want[2]}')
    return found


def failed(verb, failure, result, out, key, what, **fields):
    """What a write that failed says: why, and how to undo it once a save is on record under `key`."""
    result['error'] = str(failure)
    if key in result:
        result['error'] += f'; {what} as it was: xs flashroot restore {out}'
    journal.failed(f'flashroot {verb} FAILED', error=str(failure), **fields)
    return Refused(result['error'])


def finish(out, result):
    """The record as the run ended. One that cannot be written leaves the record from before the first write, and does
    not hide why a write failed."""
    try:
        render.write(out / 'result.json', result)
    except OSError:
        if 'error' not in result:
            raise


RUNNING = 'a write to the flash is still running on the controller: wait until it ends, then run this again'


def running():
    """Whether a command that writes the flash runs on the controller: a connection that was lost leaves it there."""
    said = unit.text('command -v pidof >/dev/null || echo none; ' + shell('pidof', *WRITERS) + ' || true')
    require(said != 'none', 'the running system has no pidof: a write left running there cannot be seen')
    return bool(said)


def attached(number):
    """The UBI devices the running kernel has on mtd`number`."""
    names = unit.text('ls /sys/class/ubi 2>/dev/null || true').split()
    return [name for name in names if '_' not in name and name.startswith('ubi')
            and unit.text(shell('cat', f'/sys/class/ubi/{name}/mtd_num') + ' 2>/dev/null || true') == str(number)]


WRITERS = ('ubiformat', 'ubiattach', 'ubiupdatevol', 'flash_erase', 'nandwrite')


def tools():
    """{name: path} of the recovery image's mtd-utils, each found on its PATH and answering as mtd-utils; refused
    naming any missing."""
    found, missing = {}, []
    for name in TOOLS:
        path = unit.text(shell('command', '-v', name) + ' || true')
        version = unit.text(shell(path, '--version') + ' 2>&1 || true') if path else ''
        if 'mtd-utils' in version:
            found[name] = path
        else:
            missing.append(name)
    require(not missing, f'the running image has no mtd-utils {", ".join(missing)}: run from the recovery image')
    return found


def blockers(layout, data=None):
    """(the partition, why a write cannot run now): the recovery image, the partition, UBI, the tools, RAM."""
    problems = []
    if 'recovery' not in remote.words():
        problems.append('laying the flash root out runs from the recovery image')
    found = partition(layout)
    if found.writable is False:
        problems.append(f'the running kernel keeps {found.device} read-only')
    if running():
        problems.append(RUNNING)
    held = attached(found.number)
    if held:
        problems.append(f'UBI is attached to {found.device} ({", ".join(held)}): start the controller, again if need be, on the recovery image, which attaches nothing')
    if unit.text('test -d /sys/class/ubi && echo yes || echo no') != 'yes':
        problems.append('the running kernel has no UBI')
    try:
        tools()
    except Refused as missing:
        problems.append(str(missing))
    short = remote.scratch((len(data) // 1024 + 1024) if data else 0)
    if short:
        problems.append(short)
    return found, problems


def plan(entry):
    """Read-only: what a write of a system-volume entry would meet, and which writer the chip takes (`operation`:
    install or update, from its UBI volume table read off the flash). A dict with `ready` and `blockers`."""
    data, digest, layout = system_volume(entry)
    found, problems = blockers(layout, data)
    table = None
    if not any('mtd-utils' in problem for problem in problems):
        table = ubi_table(unit.run(shell(tools()['nanddump'], '--bb=skipbad', '-q', found.device), timeout=1800), found.erase)
    return dict(partition=found.label, device=found.device, offset=found.offset, bytes=found.size, erase=found.erase,
                bad_blocks=found.bad, image=relative(entry), image_bytes=len(data), image_sha256=digest,
                volumes=layout['volumes'], found_volumes=table and table['volumes'],
                operation=None if any('mtd-utils' in problem for problem in problems) else operation(layout, table),
                ready=not problems, blockers=problems)


def save(path, tool, found, say):
    """The partition's good blocks as they are, through ECC, into `path` (bad blocks skipped, so `nandwrite`, which
    skips them too, puts each block back where it was), read twice and refused unless both reads are the same;
    returns its sha256. Nothing is written before this returns."""
    good = found.size - (found.bad or 0) * found.erase
    reads = []
    for _ in range(2):
        data = unit.run(shell(tool, '--bb=skipbad', '-q', found.device), timeout=1800)
        require(len(data) == good, f'read {len(data)} bytes of {found.device}, not its {good} bytes of good blocks')
        reads.append(sha256(data))
    require(reads[0] == reads[1], f'two reads of {found.device} through ECC differ ({reads[0][:12]}, {reads[1][:12]}): '
            'nothing is written to a partition whose before-state cannot be read the same twice')
    keep.whole(path, data)
    say(f'   saved the whole partition, read twice the same: {path} ({reads[0][:12]})')
    return reads[0]


def install(entry, say=print):
    """Lay the partition out from a system-volume entry. Returns the result's record, saved beside the partition's
    before-state. The caller holds the controller (holding.py)."""
    data, digest, layout = system_volume(entry)
    review = plan(entry)
    require(review['ready'], '; '.join(review['blockers']))
    require(review['operation'] == 'install', 'the partition already carries the layout\'s volumes, and an install would '
            f'erase {", ".join(v["name"] for v in layout["volumes"] if v["name"] != layout["volume"])}: a new system goes in with xs flashroot update')
    found, use = partition(layout), tools()
    out = run_directory('flashroot')
    result = dict(review, started=time.strftime('%Y-%m-%dT%H:%M:%S%z'), steps=[])
    volumes = [(v['name'], v['bytes']) for v in layout['volumes']]
    index = [name for name, _ in volumes].index(layout['volume'])
    held = False
    try:
        say('1. the image into the controller\'s RAM, checked')
        image = remote.stage(STAGE, {'system.img': data})['system.img']
        say('2. the partition as it is, saved before anything is written')
        result['before_sha256'] = save(out / 'before.bin', use['nanddump'], found, say)
        render.write(out / 'result.json', result)
        journal.record('flashroot install', device=found.device, image=digest, before=result['before_sha256'])
        steps = [
            ('format the whole partition, keeping the erase counters', shell(use['ubiformat'], found.device, '-y', '-q'), 1800),
            ('attach it as ubi0', shell(use['ubiattach'], '-m', found.number, '-d', 0), 300),
        ] + [(f'make the {name} volume', shell(use['ubimkvol'], '/dev/ubi0', '-N', name, *(('-s', size) if size else ('-m',))), 60)
             for name, size in volumes] + [
            (f'write the image to the {layout["volume"]} volume', shell(use['ubiupdatevol'], f'/dev/ubi0_{index}', image), 600),
        ]
        for number, (what, command, timeout) in enumerate(steps, 3):
            held = held or use['ubiattach'] in command
            unit.run(command, timeout=timeout)
            result['steps'].append(what)
            say(f'{number}. {what}')
        say(f'{len(steps) + 3}. read back through UBI')
        names = [unit.text(shell('cat', f'/sys/class/ubi/ubi0_{i}/name')) for i in range(len(volumes))]
        require(names == [name for name, _ in volumes], f'the volumes read back as {names}')
        sizes = [int(unit.text(shell('cat', f'/sys/class/ubi/ubi0_{i}/data_bytes'))) for i in range(len(volumes))]
        for (name, size), have in zip(volumes, sizes, strict=True):
            require(not size or have >= size, f'the {name} volume is {have} bytes, less than {size}')
        back = unit.text(shell('head', '-c', len(data), f'/dev/ubi0_{index}') + ' | sha256sum',
                         timeout=VOLUME_READ_SECONDS).split()[0]
        require(back == digest, 'the system volume does NOT read back as the image: the partition is laid out but its root is wrong')
        result['volume_bytes'] = {name: have for (name, _), have in zip(volumes, sizes, strict=True)}
        unit.run(shell(use['ubidetach'], '-m', found.number), timeout=120)
        held = False
        result['passed'] = True
        say(f'{len(steps) + 4}. detached; the {layout["volume"]} volume reads back as the image ({digest[:12]})')
        journal.record('flashroot installed', device=found.device, image=digest)
    except Exception as failure:
        raise failed('install', failure, result, out, 'before_sha256', 'the partition', steps=result['steps']) from failure
    finally:
        if held:
            remote.tidy(shell(use['ubidetach'], '-m', found.number))
        remote.tidy(shell('rm', '-rf', STAGE))
        finish(out, result)
    return result


def volume_hash(node):
    """A UBI volume's whole contents' sha256, read on the controller."""
    return unit.text(shell('sha256sum', node), timeout=VOLUME_READ_SECONDS).split()[0]


def attach(found, use, volumes, sizes=None):
    """Attach the partition as ubi0 and refuse unless its volumes are `volumes` ([(name, bytes or None)]) in order, at
    `sizes` ({name: bytes}) when given, else at least the sized ones' bytes. Returns {name: bytes}. The caller
    detaches."""
    unit.run(shell(use['ubiattach'], '-m', found.number, '-d', 0), timeout=300)
    names = [unit.text(shell('cat', f'/sys/class/ubi/ubi0_{i}/name') + ' 2>/dev/null || true') for i in range(len(volumes))]
    require(names == [name for name, _ in volumes], f'the attached volumes are {names}, not the layout\'s')
    have = {name: int(unit.text(shell('cat', f'/sys/class/ubi/ubi0_{i}/data_bytes'))) for i, (name, _) in enumerate(volumes)}
    for name, size in volumes:
        require(have[name] == sizes[name] if sizes else not size or have[name] >= size,
                f'the {name} volume is {have[name]} bytes, not {sizes[name] if sizes else size}')
    return have


def rewrite(found, use, volumes, index, image, length, digest, say, record, out=None):
    """With the partition attached and checked: the other volumes hashed, the volume at `index` saved first when `out`
    names a directory (`system.bin` there, and the record in `result.json`, before anything is written), `image` (staged on the controller) written into it by volume update, the volume read back (its first
    `length` bytes against `digest`), the other volumes hashed again and refused unless the same. Its
    findings go into `record`."""
    node, others = f'/dev/ubi0_{index}', [(i, name) for i, (name, _) in enumerate(volumes) if i != index]
    record['kept'] = {name: volume_hash(f'/dev/ubi0_{i}') for i, name in others}
    say(f'   {", ".join(record["kept"])} hashed before anything is written')
    if out:
        require(unit.text(shell('cat', f'/sys/class/ubi/ubi0_{index}/upd_marker')) == '0',
                f'the {volumes[index][0]} volume holds an interrupted update: nothing in it to save; put a save back with xs flashroot restore')
        record['saved_sha256'] = save_volume(out / 'system.bin', node, say)
        render.write(out / 'result.json', record)
    unit.run(shell(use['ubiupdatevol'], node, image), timeout=600)
    say(f'   wrote the {volumes[index][0]} volume by volume update')
    back = unit.text(shell('head', '-c', length, node) + ' | sha256sum', timeout=VOLUME_READ_SECONDS).split()[0]
    require(back == digest, f'the {volumes[index][0]} volume does NOT read back as written')
    after = {name: volume_hash(f'/dev/ubi0_{i}') for i, name in others}
    require(after == record['kept'], f'{", ".join(n for n in after if after[n] != record["kept"][n])} changed while only '
            f'the {volumes[index][0]} volume was written')
    say(f'   read back; {", ".join(after)} unchanged')


def save_volume(path, node, say):
    """A UBI volume's whole contents into `path`, read twice and refused unless both reads are the same; returns the
    sha256."""
    reads = []
    for _ in range(2):
        data = unit.run(shell('cat', node), timeout=VOLUME_READ_SECONDS)
        reads.append(sha256(data))
    require(reads[0] == reads[1], f'two reads of {node} differ ({reads[0][:12]}, {reads[1][:12]}): nothing is written '
            'to a volume whose contents cannot be read the same twice')
    keep.whole(path, data)
    say(f'   saved the volume, read twice the same: {path} ({reads[0][:12]})')
    return reads[0]


def update(entry, say=print):
    """Replace the system volume of a laid-out partition with a system-volume entry's image, leaving the other volumes
    as they are. Returns the result's record, saved beside the system volume's before-state. The caller holds
    the controller (holding.py)."""
    data, digest, layout = system_volume(entry)
    review = plan(entry)
    require(review['ready'], '; '.join(review['blockers']))
    require(review['operation'] == 'update', 'the partition does not carry the layout\'s volumes: it is laid out with xs flashroot install')
    found, use = partition(layout), tools()
    out = run_directory('flashroot')
    result = dict(review, started=time.strftime('%Y-%m-%dT%H:%M:%S%z'))
    volumes = [(v['name'], v['bytes']) for v in layout['volumes']]
    index = [name for name, _ in volumes].index(layout['volume'])
    held = False
    try:
        say('1. the image into the controller\'s RAM, checked')
        image = remote.stage(STAGE, {'system.img': data})['system.img']
        say('2. attach the partition and check its volumes')
        held = True
        result['volume_bytes'] = attach(found, use, volumes, {v['name']: v['bytes'] for v in review['found_volumes']})
        journal.record('flashroot update', device=found.device, image=digest)
        say(f'3. the {layout["volume"]} volume as it is, saved; then the image into it alone')
        rewrite(found, use, volumes, index, image, len(data), digest, say, result, out)
        unit.run(shell(use['ubidetach'], '-m', found.number), timeout=120)
        held = False
        result['passed'] = True
        say(f'4. detached; the {layout["volume"]} volume reads back as the image ({digest[:12]})')
        journal.record('flashroot updated', device=found.device, image=digest)
    except Exception as failure:
        raise failed('update', failure, result, out, 'saved_sha256', 'the system volume') from failure
    finally:
        if held:
            remote.tidy(shell(use['ubidetach'], '-m', found.number))
        remote.tidy(shell('rm', '-rf', STAGE))
        finish(out, result)
    return result


def recorded(saved, name):
    """(record, the saved file's bytes, its sha256) of a save under store/flashroot/, refused unless the file is the
    one the record names and the running kernel has the partition where it was saved from."""
    saved = Path(saved)
    directory = saved if saved.is_dir() else saved.parent
    require((directory / 'result.json').exists(), f'{directory / name} has no record beside it (result.json): the run stopped before '
            'its first write to the flash, or was made by an xs that wrote its record last')
    record = json.loads((directory / 'result.json').read_text())
    require((directory / name).exists(), f'{directory} holds no save: that run wrote nothing to the flash')
    data = (directory / name).read_bytes()
    digest = sha256(data)
    require(record.get('saved_sha256' if name == 'system.bin' else 'before_sha256') == digest,
            f'{directory / name} is not the save its record names')
    require('recovery' in remote.words(), 'the way back runs from the recovery image')
    table = device.running(located=True)
    require(record['partition'] in table, f'the controller shows no partition named {record["partition"]}')
    found = table[record['partition']]
    require((found.offset, found.size, found.erase) == (record['offset'], record['bytes'], record['erase']) and found.writable is not False,
            f'{found.device} is not the writable partition this was saved from')
    require(not running(), RUNNING)
    require(not attached(found.number), f'UBI is attached to {found.device}: start the controller, again if need be, on the recovery image, which attaches nothing')
    return record, data, digest, found


def restore(saved, say=print, plan=False):
    """The way back from a recorded save (its directory, or its file): an install's (before.bin), the whole partition;
    an update's (system.bin), the system volume alone; a whole-NAND snapshot (snapshot.json), the partition's span of
    it. With `plan`, everything up to the first write, and what it would write. The caller holds the controller
    (holding.py) to write."""
    saved = Path(saved)
    directory = saved if saved.is_dir() else saved.parent
    if (directory / 'snapshot.json').exists():
        return restore_snapshot(directory, say, plan)
    if (directory / 'system.bin').exists():
        return restore_volume(directory, say, plan)
    return restore_partition(directory, say, plan)


def restore_volume(directory, say, plan=False):
    """An update's save back into the system volume alone: attached, its volumes named and sized as the update found
    them; the other volumes left as they are now (a release that ran since has written them), hashed before and after
    this restore and refused unless the same; the save written by volume update and read back whole."""
    record, data, digest, found = recorded(directory, 'system.bin')
    use = tools()
    if plan:
        others = [v['name'] for v in record['volumes'] if v['name'] != 'system']
        return dict(kind='volume', partition=found.label, device=found.device, save=relative(directory), saved_sha256=digest,
                    volumes=record['volume_bytes'], writes='the system volume alone',
                    keeps=f'{", ".join(others)} as they are now, proved unchanged by this restore')
    volumes = [(v['name'], v['bytes']) for v in record['volumes']]
    index = [v['name'] for v in record['volumes']].index('system')
    # what UBI reads back where nothing is written is erased flash: the save's trailing erased bytes need not travel
    image = data.rstrip(b'\xff')
    staged = remote.stage(STAGE, {'system.img': image})['system.img']
    journal.record('flashroot volume restore', device=found.device, saved=digest)
    held = True
    try:
        attach(found, use, volumes, record['volume_bytes'])
        say('1. attached; the volumes are named and sized as the update found them')
        rewrite(found, use, volumes, index, staged, len(image), sha256(image), say, {})
        require(volume_hash(f'/dev/ubi0_{index}') == digest, 'the system volume does NOT read back whole as the save; run the restore again')
        unit.run(shell(use['ubidetach'], '-m', found.number), timeout=120)
        held = False
    finally:
        if held:
            remote.tidy(shell(use['ubidetach'], '-m', found.number))
        remote.tidy(shell('rm', '-rf', STAGE))
    journal.record('flashroot volume restored', device=found.device, saved=digest)
    say('2. detached: the system volume reads back whole as the save')
    return digest


def erased(found, tool, ecc):
    """Refused unless every page that reads all 0xFF through ECC (`ecc`: the partition's good blocks) is erased raw
    too, with no parity programmed: UBI takes such a page for free and programs it again without an erase, and a
    second program corrupts a NAND page."""
    page = int(unit.text(shell('cat', f'/sys/class/mtd/mtd{found.number}/writesize')))
    raw = unit.run(shell(tool, '-n', '-o', '--bb=skipbad', '-q', found.device), timeout=1800)
    pages = len(ecc) // page
    require(pages and len(raw) % pages == 0, f'the raw read of {found.device} is {len(raw)} bytes, not whole pages of its {pages}')
    step, blank, full = len(raw) // pages, b'\xff' * page, b'\xff' * (len(raw) // pages)
    programmed = [i for i in range(pages) if ecc[i * page:(i + 1) * page] == blank and raw[i * step:(i + 1) * step] != full
                  and step * 8 - int.from_bytes(raw[i * step:(i + 1) * step]).bit_count() >= FLIPS]
    require(not programmed, f'{len(programmed)} pages of {found.device} read 0xFF through ECC but are programmed (the first at '
            f'byte {programmed[0] * page if programmed else 0} of its good blocks): UBI would program them again without an erase')


def restore_partition(directory, say, plan=False):
    """An install's save back: erase the partition, write the saved partition back, its all-0xFF pages left erased, and
    read it back, through ECC and raw. Refused unless the running kernel has the same bad blocks the partition had when
    saved."""
    record, data, digest, found = recorded(directory, 'before.bin')
    good = found.size - (found.bad or 0) * found.erase
    require(len(data) == good, f'the save is {len(data)} bytes; the partition has {good} bytes of good blocks now: '
            'its bad blocks have changed since it was saved, and this restore would put blocks in the wrong places')
    use = writer_tools()
    if plan:
        return dict(kind='partition', partition=found.label, device=found.device, save=relative(directory), before_sha256=digest,
                    bad_blocks=found.bad)
    journal.record('flashroot restore', device=found.device, before=digest)
    write_partition(found, use, data, digest, say)
    journal.record('flashroot restored', device=found.device, before=digest)
    return digest


def writer_tools():
    """The tools, and refused unless nandwrite can leave pages of 0xFF erased."""
    use = tools()
    require('skip-all-ffs' in unit.text(shell(use['nandwrite'], '--help') + ' 2>&1 || true'),
            f'{use["nandwrite"]} has no --skip-all-ffs: the restore would program the erased pages, which UBI then programs again')
    return use


def bad_now(found, use):
    """The partition's bad eraseblocks now, numbered within it, from mtdinfo's eraseblock map; refused unless as many
    as the kernel counts."""
    bad = sorted(int(number) for number in re.findall(r'(\d+): [0-9a-f]+\s+BAD', unit.text(shell(use['mtdinfo'], '-M', found.device))))
    require(len(bad) == (found.bad or 0), f'mtdinfo marks {len(bad)} bad blocks in {found.device}; the kernel counts {found.bad}')
    return bad


def snapshot_span(directory, found, bad):
    """(the partition's good blocks as a whole-NAND snapshot holds them, what was found): the snapshot's corrected
    data (bad blocks padded with 0xFF) checked against its SHA-256, every partition of it read the same twice, the
    partition's span taken by offset whatever table the unit had then, and the blocks bad now left out. Refused if a
    block gone bad since held anything in the snapshot."""
    meta = json.loads((directory / 'snapshot.json').read_text())
    whole = meta['whole']['data']
    data = (directory / whole['file']).read_bytes()
    require(len(data) == whole['bytes'] and sha256(data) == whole['sha256'], f'{directory / whole["file"]} is not the data its snapshot names')
    require(all(part['data'].get('second_read_same') for part in meta['partitions']),
            f'{directory} has a partition whose two reads differed')
    require(found.offset + found.size <= len(data), f'{directory} ends before {found.label} does')
    span, erase = data[found.offset:found.offset + found.size], found.erase
    first = found.offset // erase
    then = sorted(block - first for block in meta.get('bad_blocks', []) if first <= block < first + found.size // erase)
    lost = [block for block in bad if block not in then and span[block * erase:(block + 1) * erase] != b'\xff' * erase]
    require(not lost, f'blocks {lost} of {found.device} have gone bad since the snapshot, which holds data for them: '
            'there is nowhere to put it')
    good = b''.join(span[block * erase:(block + 1) * erase] for block in range(found.size // erase) if block not in bad)
    return good, dict(snapshot=relative(directory), snapshot_started=meta.get('started'), bad_then=then, bad_now=bad)


def restore_snapshot(directory, say, plan=False):
    """The partition as a whole-NAND snapshot holds it: the unit's partition saved first (as an install saves it, so
    this restore has its own way back), erased, the snapshot's span written back with its pages of 0xFF left erased,
    read back through ECC and raw."""
    require('recovery' in remote.words(), 'the way back runs from the recovery image')
    found = device.running(located=True).get('ubi')
    require(found is not None, 'the controller shows no partition named ubi: its kernel has another table')
    require(found.writable is not False, f'the running kernel keeps {found.device} read-only')
    require(not running(), RUNNING)
    require(not attached(found.number), f'UBI is attached to {found.device}: start the controller, again if need be, on the recovery image, which attaches nothing')
    use = writer_tools()
    data, source = snapshot_span(directory, found, bad_now(found, use))
    digest = sha256(data)
    review = dict(kind='snapshot', partition=found.label, device=found.device, offset=found.offset, bytes=found.size,
                  erase=found.erase, bad_blocks=found.bad, written_bytes=len(data), written_sha256=digest, **source)
    if plan:
        return review
    out = run_directory('flashroot')
    result = dict(review, started=time.strftime('%Y-%m-%dT%H:%M:%S%z'))
    try:
        say('1. the partition as it is, saved before anything is written')
        result['before_sha256'] = save(out / 'before.bin', use['nanddump'], found, say)
        render.write(out / 'result.json', result)
        journal.record('flashroot snapshot restore', device=found.device, snapshot=relative(directory), before=result['before_sha256'])
        write_partition(found, use, data, digest, say, first=2)
        result['passed'] = True
        journal.record('flashroot snapshot restored', device=found.device, written=digest)
    except Exception as failure:
        raise failed('snapshot restore', failure, result, out, 'before_sha256', 'the partition') from failure
    finally:
        finish(out, result)
    return digest


def write_partition(found, use, data, digest, say, first=1):
    """Erase the partition, write `data` (its good blocks) back with every page of 0xFF left erased, and read it back
    through ECC against `digest` and raw."""
    unit.run(shell(use['flash_erase'], '-q', found.device, 0, 0), timeout=1800)
    say(f'{first}. erased the partition')
    # streamed from here: the partition does not fit the controller's RAM beside everything else. A page of all 0xFF
    # is left erased: written, it would carry parity, and UBI would program it again
    unit.run(shell(use['nandwrite'], '-p', '--skip-all-ffs', '-q', found.device, '-'), data, timeout=1800)
    say(f'{first + 1}. wrote the partition back, its all-0xFF pages left erased')
    ecc = unit.run(shell(use['nanddump'], '--bb=skipbad', '-q', found.device), timeout=1800)
    require(sha256(ecc) == digest, 'the partition does NOT read back as written; do not power the controller off, and run the restore again')
    erased(found, use['nanddump'], ecc)
    say(f'{first + 2}. read back through ECC and compared, and raw: every page of 0xFF is erased')
