# SPDX-License-Identifier: GPL-3.0-only
"""The root on the deck's own flash: laying the `ubi` partition out on a unit (`xs flashroot`).

The design is xz-linux's xz/docs/kernel/notes/flash-root.md: the partition named `ubi` (mtd5, 25 to 255 MiB in
the kernel's table) holds UBI with three volumes, `system` (64 MiB, the read-only root, its image zlktr-xz's),
`config` (8 MiB) and `data` (the rest). A unit's partition is not blank (stock's settings, program and display
data are there, two of them UBI), and an attach alone would take stock's volume for its own, so the layout
starts by formatting the whole partition (ubiformat, which keeps the erase counters it can read).

    plan     read-only: the partition, its bad blocks, that nothing has it attached, the tools and the image
    install  save the whole partition first, then ubiformat, attach, the three volumes, the system image by
             volume update, a read-back of the image through UBI, detach
    restore  the way back: erase the partition and write a saved before-state back, then read it back

It runs from a utility or recovery image whose kernel has the `ubi` partition and does not have it attached.
The tools (mtd-utils, Alpine's musl build) are put in the controller's RAM, each checked by SHA-256.
"""
import hashlib
import io
import json
from pathlib import Path
import struct
import tarfile
import time
import urllib.request

from xzii_services import lease, unit
from xzii_services.util import journal
from xzii_services.util.store import store

PARTITION = 'ubi'
SIZE = 230 << 20
ERASE = 128 << 10
VOLUMES = (('system', 64 << 20), ('config', 8 << 20), ('data', None))
STAGE = '/tmp/xs-flashroot'
# linux/mtd/mtd-abi.h: the flag a partition has when the kernel allows writes to it
MTD_WRITEABLE = 0x400
# The UBIFS image: its first node is the superblock (fs/ubifs/ubifs-media.h)
UBIFS_MAGIC, UBIFS_SB_NODE = 0x06101831, 6

ALPINE = 'https://dl-cdn.alpinelinux.org/alpine/v3.22/main/armv7/'
PACKAGES = {
    'mtd-utils-ubi-2.2.1-r0.apk': '90de562e2ba64b3d1ed5e98fe5ea864e3469e3ee44e9b4af30751ce808b46905',
    'mtd-utils-nand-2.2.1-r0.apk': '20be1bd6ca154e97105983efeae75329462227ec68270c71aaca3a63dbf648bb',
    'mtd-utils-flash-2.2.1-r0.apk': '21e9b321870a01e0e03f1e33d347ac0590a4c4705ad5481bf2d7d02cb5cd5129',
}
TOOLS = {
    'ubiformat': ('mtd-utils-ubi-2.2.1-r0.apk', '5d97aaf16fdc3a6f6360cf9df41f393893e8f6f00899d892a87346fbf8ac7aef'),
    'ubiattach': ('mtd-utils-ubi-2.2.1-r0.apk', '2d41d8b04a6ed4d6e03928fa334324ba61aeed36c80c2f165ead3e19ca7b9cec'),
    'ubidetach': ('mtd-utils-ubi-2.2.1-r0.apk', '73389222e359696dd34faa4fe3e26f0dd9358f93624ff5196ec87ced421d71e2'),
    'ubimkvol': ('mtd-utils-ubi-2.2.1-r0.apk', '905b6d06403dffa757612cd482f08d51b6536cad7d615398719e2be2fa2ba4a8'),
    'ubiupdatevol': ('mtd-utils-ubi-2.2.1-r0.apk', '5f369bd5c87084d2bef98c966ea9a1ac7d26b74ede3d71b1ee483bec4c0a6445'),
    'nanddump': ('mtd-utils-nand-2.2.1-r0.apk', '7ea99d8d4a6d1042228e34939f41e7af231ba328183d1293e33c28f5122233f3'),
    'nandwrite': ('mtd-utils-nand-2.2.1-r0.apk', '0afcdade972cfa1091d2d7a30128fa996e824212c57447d4dab05c0b50f313d3'),
    'flash_erase': ('mtd-utils-flash-2.2.1-r0.apk', '982e392302d9a0911c3a89ecd1ce61145f585090de3ddce26a885c15a0da2506'),
}
MUSL = '/lib/ld-musl-armhf.so.1'


class Refused(Exception):
    """Something this module does not do; the text says why."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise Refused(message)


def tools():
    """{name: bytes} of the controller-side tools, from the store; each package fetched once from Alpine and checked."""
    directory = store() / 'tools'
    found = {}
    for name, (package, digest) in TOOLS.items():
        path = directory / name
        if not path.is_file():
            archive = directory / package
            if not archive.is_file():
                directory.mkdir(parents=True, exist_ok=True)
                archive.write_bytes(urllib.request.urlopen(ALPINE + package, timeout=60).read())
            require(sha256(archive.read_bytes()) == PACKAGES[package], f'{package} is not the package this was written against')
            with tarfile.open(fileobj=io.BytesIO(archive.read_bytes()), mode='r:gz') as tar:
                path.write_bytes(tar.extractfile(f'usr/sbin/{name}').read())
        data = path.read_bytes()
        require(sha256(data) == digest, f'{path} is not the {name} this was written against')
        found[name] = data
    return found


def check_image(path):
    """(bytes, sha256) of a system image: a UBIFS image whose first node is its superblock, no larger than `system`."""
    data = Path(path).read_bytes()
    require(len(data) >= 24, f'{path} is too short to be a UBIFS image')
    magic, = struct.unpack_from('<I', data, 0)
    require(magic == UBIFS_MAGIC and data[20] == UBIFS_SB_NODE, f'{path} is not a UBIFS image (its first node is not a superblock)')
    require(len(data) <= VOLUMES[0][1], f'{path} is {len(data)} bytes, more than the {VOLUMES[0][1]}-byte system volume')
    return data, sha256(data)


def device():
    """(the MTD device's number, its size, its erase size, whether the kernel lets it be written, its bad blocks)."""
    for line in unit.text('cat /proc/mtd').splitlines():
        fields = line.split()
        if len(fields) == 4 and fields[3] == f'"{PARTITION}"':
            number = int(fields[0].rstrip(':')[3:])
            flags = unit.text(f'cat /sys/class/mtd/mtd{number}/flags 2>/dev/null || true')
            bad = unit.text(f'cat /sys/class/mtd/mtd{number}/bad_blocks 2>/dev/null || true')
            return (number, int(fields[1], 16), int(fields[2], 16), not flags or bool(int(flags, 16) & MTD_WRITEABLE),
                    int(bad) if bad else None)
    raise Refused(f'the controller shows no partition named {PARTITION}: its kernel has the old table (boot a kernel '
                  'with the flash-root table, xz-linux 510055db or later)')


def attached(number):
    """The UBI devices the running kernel has on mtd`number`."""
    names = unit.text('ls /sys/class/ubi 2>/dev/null || true').split()
    return [name for name in names if '_' not in name and name.startswith('ubi')
            and unit.text(f'cat /sys/class/ubi/{name}/mtd_num 2>/dev/null || true') == str(number)]


def plan(image=None):
    """Read-only: what an install would meet. A dict with `ready` and `blockers`."""
    problems = []
    number, size, erase, writable, bad = device()
    if size != SIZE or erase != ERASE:
        problems.append(f'mtd{number} is {size} bytes in {erase}-byte blocks, not the design\'s {SIZE} in {ERASE}')
    if not writable:
        problems.append(f'the running kernel keeps mtd{number} read-only')
    held = attached(number)
    if held:
        problems.append(f'UBI is attached to mtd{number} ({", ".join(held)}): run from an image that does not mount the flash root')
    if unit.text('test -d /sys/class/ubi && echo yes || echo no') != 'yes':
        problems.append('the running kernel has no UBI')
    if unit.text(f'test -e {MUSL} && echo yes || echo no') != 'yes':
        problems.append(f'the running image has no {MUSL} for the tools')
    if unit.text("awk '$2 == \"/tmp\" {print $3}' /proc/mounts") != 'tmpfs':
        problems.append('/tmp on the controller is not RAM')
    record = dict(device=f'mtd{number}', bytes=size, erase=erase, bad_blocks=bad)
    if image is not None:
        data, digest = check_image(image)
        record |= dict(image=str(image), image_bytes=len(data), image_sha256=digest)
        need = (len(data) + sum(len(t) for t in tools().values())) // 1024 + 1024
        free = int(unit.text("df -k /tmp | awk 'NR == 2 {print $4}'"))
        if free < need:
            problems.append(f'/tmp has {free} kB free, the image and the tools need {need}')
    return record | dict(ready=not problems, blockers=problems)


def stage(files, say):
    """Put {name: bytes} in the controller's RAM under STAGE and check each by SHA-256."""
    unit.run(f'rm -rf {STAGE} && mkdir -m 700 {STAGE}')
    for name, data in files.items():
        unit.run(f'cat > {STAGE}/{name}', data, timeout=300)
        require(unit.text(f'sha256sum {STAGE}/{name}').split()[0] == sha256(data), f'{name} arrived on the controller with other bytes')
        if name in TOOLS:
            unit.run(f'chmod 700 {STAGE}/{name}')
    say(f'   staged and checked: {", ".join(files)}')


def directory():
    path = store() / 'flashroot' / time.strftime('%Y%m%d-%H%M%S')
    path.mkdir(parents=True)
    return path


def save(number, good, path, say):
    """The partition's good blocks as they are, through ECC, into `path` (bad blocks skipped, so `nandwrite`, which
    skips them too, puts each block back where it was); returns its sha256."""
    data = unit.run(f'{STAGE}/nanddump --bb=skipbad -q /dev/mtd{number}', timeout=1800)
    require(len(data) == good, f'read {len(data)} bytes of mtd{number}, not its {good} bytes of good blocks')
    path.write_bytes(data)
    digest = sha256(data)
    say(f'   saved the whole partition: {path} ({digest[:12]})')
    return digest


def install(image, say=print):
    """Lay the partition out from `image` (the system volume's UBIFS image). Returns the result's record."""
    data, digest = check_image(image)
    with lease.taken('unit', f'lay out the flash root from {Path(image).name}'):
        review = plan(image)
        require(review['ready'], '; '.join(review['blockers']))
        number = int(review['device'][3:])
        out = directory()
        result = dict(review, started=time.strftime('%Y-%m-%dT%H:%M:%S%z'), steps=[])
        try:
            say('1. the tools and the image into the controller\'s RAM')
            stage(tools() | {'system.img': data}, say)
            say('2. the partition as it is, saved before anything is written')
            good = SIZE - (review['bad_blocks'] or 0) * ERASE
            result['before_sha256'] = save(number, good, out / 'before.bin', say)
            journal.record('flashroot install', device=review['device'], image=digest, before=result['before_sha256'])
            steps = [
                ('format the whole partition, keeping the erase counters', f'{STAGE}/ubiformat /dev/mtd{number} -y -q', 1800),
                ('attach it as ubi0', f'{STAGE}/ubiattach -m {number} -d 0', 300),
            ] + [(f'make the {name} volume', f'{STAGE}/ubimkvol /dev/ubi0 -N {name} ' + (f'-s {size}' if size else '-m'), 60)
                 for name, size in VOLUMES] + [
                ('write the system image by volume update', f'{STAGE}/ubiupdatevol /dev/ubi0_0 {STAGE}/system.img', 600),
            ]
            for number_, (what, command, timeout) in enumerate(steps, 3):
                unit.run(command, timeout=timeout)
                result['steps'].append(what)
                say(f'{number_}. {what}')
            say(f'{len(steps) + 3}. read back through UBI')
            names = [unit.text(f'cat /sys/class/ubi/ubi0_{i}/name') for i in range(len(VOLUMES))]
            require(names == [name for name, _ in VOLUMES], f'the volumes read back as {names}')
            for i, (name, size) in enumerate(VOLUMES):
                if size:
                    have = int(unit.text(f'cat /sys/class/ubi/ubi0_{i}/data_bytes'))
                    require(have >= size, f'the {name} volume is {have} bytes, less than {size}')
            back = unit.text(f'head -c {len(data)} /dev/ubi0_0 | sha256sum').split()[0]
            require(back == digest, 'the system volume does NOT read back as the image: the partition is laid out but its root is wrong; '
                    f'write the image again, or put the partition back: xs flashroot restore {out / "before.bin"}')
            result['volumes'] = {name: int(unit.text(f'cat /sys/class/ubi/ubi0_{i}/data_bytes')) for i, (name, _) in enumerate(VOLUMES)}
            unit.run(f'{STAGE}/ubidetach -m {number}', timeout=120)
            result['passed'] = True
            say(f'{len(steps) + 4}. detached; the system volume reads back as the image ({digest[:12]})')
            journal.record('flashroot installed', device=review['device'], image=digest)
        except Exception as failure:
            result['error'] = str(failure)
            journal.record('flashroot install FAILED', error=str(failure), steps=result['steps'])
            raise
        finally:
            unit.run(f'rm -rf {STAGE}', check=False)
            (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def restore(before, say=print):
    """The way back: erase the partition and write a saved before-state back, then read it back."""
    data = Path(before).read_bytes()
    digest = sha256(data)
    with lease.taken('unit', f'restore the flash root partition from {Path(before).name}'):
        number, size, erase, writable, bad = device()
        require(size == SIZE and erase == ERASE and writable, f'mtd{number} is not the writable {SIZE}-byte partition this restores')
        good = SIZE - (bad or 0) * ERASE
        require(len(data) == good, f'{before} is {len(data)} bytes; the partition has {good} bytes of good blocks now: '
                'its bad blocks have changed since it was saved, and this restore would put blocks in the wrong places')
        require(not attached(number), f'UBI is attached to mtd{number}: run from an image that does not mount the flash root')
        named = {name: blob for name, blob in tools().items() if name in ('flash_erase', 'nandwrite', 'nanddump')}
        stage(named | {'before.bin': data}, say)
        journal.record('flashroot restore', device=f'mtd{number}', before=digest)
        unit.run(f'{STAGE}/flash_erase -q /dev/mtd{number} 0 0', timeout=1800)
        say('1. erased the partition')
        unit.run(f'{STAGE}/nandwrite -p -q /dev/mtd{number} {STAGE}/before.bin', timeout=1800)
        say('2. wrote the saved partition back')
        back = sha256(unit.run(f'{STAGE}/nanddump --bb=skipbad -q /dev/mtd{number}', timeout=1800))
        unit.run(f'rm -rf {STAGE}', check=False)
        require(back == digest, 'the partition does NOT read back as the saved one; do not power the controller off, and run the restore again')
        journal.record('flashroot restored', device=f'mtd{number}', before=digest)
        say('3. read back and compared: the partition is as it was saved')
    return digest
