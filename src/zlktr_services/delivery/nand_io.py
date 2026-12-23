# SPDX-License-Identifier: MIT
"""The NAND as the recovery image's writers see it: the partitions a loader or slot write touches and reads, by label,
their geometry, raw and ECC reads, and the bounded block writer (one erase block, stopping at the first error, never
relocating; general nandwrite can relocate after a program failure even with --noskipbad)."""
from zlktr_services import unit
from zlktr_services.delivery import device, kexec, remote
from zlktr_services.image.loader import Geometry
from zlktr_services.util.errors import Refused, require
from zlktr_services.util.hashing import sha256
from zlktr_services.util.render import shell

WRITER = 'mtd-block-write'
# Where the bounded writer is: in the recovery image, and where it is staged on a release, which has none
WRITER_PATH = f'/sbin/{WRITER}'
STAGED_WRITER = f'/tmp/xs-writer/{WRITER}'
# What the command line of a release that can take a loader write says: its root the system volume on the partition
# named ubi, and `dev`, the word by which its supervisor is the development one, which honours DECK_HOLD
RELEASE_WORDS = {'ubi.mtd=ubi', 'root=ubi0:system', 'dev'}
# While this exists the supervisor of a development release does not start the deck, and still kicks the watchdog
DECK_HOLD = '/run/deck.hold'
# Every filesystem type a development release has mounted with its deck held and nothing plugged in or shared, as
# read from the installed image on the unit (2026-12-22). Anything else mounted is a stick, a share, or unknown.
RELEASE_FILESYSTEMS = {'ubifs', 'tmpfs', 'proc', 'sysfs', 'devtmpfs', 'devpts', 'cgroup2', 'pstore', 'debugfs'}
# The block devices the kernel makes of the NAND itself; any other entry under /sys/block is storage plugged in
NAND_BLOCK_DEVICES = ('mtdblock', 'ubiblock')
WRITER_SECONDS = 120
# What a loader write touches, and what a capture reads besides
INSTALLED = ('boot', 'env')
CAPTURED = INSTALLED + ('kernel_a', 'kernel_b')
FIELDS = 'name type size erasesize writesize oobsize bad_blocks flags'


def number(label):
    """The MTD number the running kernel gives the partition named `label`: looked up at each use, never kept."""
    return device.partition(label).number


def sysfs(labels):
    """{label: sysfs fields} of the partitions, refused unless each is the labelled, writable NAND partition with no bad
    block."""
    result, table = {}, device.running()
    for name in labels:
        number = device.partition(name, table).number
        lines = unit.text(f'for f in {FIELDS}; do cat {shell(f"/sys/class/mtd/mtd{number}")}/$f || exit; done').splitlines()
        require(len(lines) == len(FIELDS.split()), 'MTD geometry is incomplete')
        values = dict(zip(FIELDS.split(), lines, strict=True))
        require(values['name'] == name and values['type'] == 'nand', 'MTD device/name/type differs')
        require(int(values['bad_blocks']) == 0, f'mtd{number} ({name}) has bad blocks; a good region is required')
        require(int(values['flags'], 16) & device.MTD_WRITEABLE, 'MTD is not writable')
        result[name] = values
    return result


def geometry(g, labels=INSTALLED):
    """sysfs(labels), refused unless each partition is as the geometry `g` (a package's loader contract) has it."""
    result = sysfs(labels)
    for name, values in result.items():
        for field, expected in g.sysfs(name).items():
            require(int(values[field]) == expected, f'{name} {field} is {values[field]}, not the package\'s {expected}')
    return result


def running(labels=CAPTURED):
    """The geometry the running kernel shows for the partitions: what a capture is read with."""
    found = sysfs(labels)
    first = found[labels[0]]
    page, oob, erase = (int(first[k]) for k in ('writesize', 'oobsize', 'erasesize'))
    require(all((int(v['writesize']), int(v['oobsize']), int(v['erasesize'])) == (page, oob, erase) for v in found.values()),
            'the partitions disagree about the NAND\'s geometry')
    return Geometry(page, page + oob, erase, {name: int(v['size']) for name, v in found.items()}), found


def raw(g, label, size, offset=0):
    """`size` data bytes of the partition from `offset`, raw: each page's data then its OOB (page sizes from `g`)."""
    # BusyBox -o means include OOB; mtd-utils -o means OMIT it. Name the applet
    # explicitly so installing mtd-utils cannot silently change capture layout.
    data = unit.run(shell('busybox', 'nanddump', '-n', '-o', '--bb=padbad', '-s', offset, '-l', size, f'/dev/mtd{number(label)}ro'), timeout=120)
    require(len(data) == g.raw(size), 'short raw NAND read')
    return data


def ecc(label, size, offset=0):
    """`size` bytes of the partition from `offset`, read through ECC."""
    return unit.run(shell('busybox', 'nanddump', '--bb=padbad', '-s', offset, '-l', size, f'/dev/mtd{number(label)}ro'), timeout=180)


def ecc_digest(label, size):
    """SHA-256 of a whole partition read through ECC. A copy written by the factory has marginal cells whose
    raw bits can differ from one read to the next; through ECC they read the same."""
    return sha256(ecc(label, size))


def ecc_counts(label):
    """(uncorrectable, corrected bits) of the partition's own reads: mtdcore keeps a count per partition."""
    n = number(label)
    failures, corrected = unit.text(shell('cat', f'/sys/class/mtd/mtd{n}/ecc_failures', f'/sys/class/mtd/mtd{n}/corrected_bits')).split()
    return int(failures), int(corrected)


def writer_done(seconds=WRITER_SECONDS):
    """Wait until no block writer runs on the controller: a timed-out ssh leaves it running there."""
    done = unit.text(f'i=0; while pidof {shell(WRITER)} >/dev/null; do [ $i -ge {shell(seconds)} ] && echo running && exit; '
                     f'i=$((i + 1)); sleep 1; done; echo done', timeout=seconds + 30)
    require(done == 'done', f'{WRITER} is still running on the controller; read nothing and retry nothing until it exits')


def write_block(g, label, offset, staged, after_sha256, writer=WRITER_PATH):
    """Write one staged erase block at `offset` of the partition with the bounded writer, and read it back raw."""
    unit.run(shell(writer, f'/dev/mtd{number(label)}', offset, staged), timeout=WRITER_SECONDS)
    require(sha256(raw(g, label, g.erase, offset)) == after_sha256, f'raw read-back differs at {offset:#x}')


def image():
    """What the controller runs, as a NAND write sees it: `recovery`, `release` (a development release: the
    supervisor as PID 1, its root the system volume, `dev` on its command line), or None for anything else."""
    words = set(remote.words())
    if 'recovery' in words:
        return 'recovery'
    return 'release' if RELEASE_WORDS <= words and kexec.supervised() else None


def release_runtime():
    """Why a running release may not take a write to its boot partition now: the deck must be held stopped by the
    supervisor, nothing may be mounted but the image's own filesystems (no stick, no share of any kind), no storage
    may be plugged in, mounted or not, and UBI must not be on boot."""
    problems = []
    if unit.text(shell('test', '-e', DECK_HOLD) + ' && echo held || true') != 'held':
        problems.append(f'the supervisor is not holding the deck: {DECK_HOLD} is absent')
    if unit.text('pidof deck || true'):
        problems.append('the deck program is running')
    rows = [line.split() for line in unit.text('cat /proc/mounts').splitlines()]
    if not rows or any(len(row) != 6 for row in rows):
        raise Refused('cannot read the mounted filesystems')
    foreign = [f'{row[1]} ({row[2]})' for row in rows if row[2] not in RELEASE_FILESYSTEMS or (row[2] == 'ubifs' and not row[0].startswith('ubi'))]
    if foreign:
        problems.append(f'mounted, and not the image\'s own: {", ".join(foreign)}')
    plugged = [name for name in unit.text('ls /sys/block').split() if not name.startswith(NAND_BLOCK_DEVICES)]
    if plugged:
        problems.append(f'storage is plugged in: {", ".join(plugged)}')
    attached = unit.text('cat /sys/class/ubi/ubi*/mtd_num 2>/dev/null || true').split()
    if str(number('boot')) in attached:
        problems.append('the boot partition is attached to UBI')
    return problems


def runtime(kind):
    """Why the controller, running the image `kind`, may not take a NAND write now."""
    return release_runtime() if kind == 'release' else kexec.clean_runtime()


def preflight(target, what, g, release=False):
    """Refused unless the controller can take a NAND write for a package made for `target` with geometry `g`: the
    recovery image, nothing running or mounted that crosses, the partitions as `g` has them, the bounded writer and
    none of it running. `release`: the write may also be made from a running release, which has its own conditions
    (release_runtime) and no writer of its own. Returns the partitions' fields and which image it is."""
    kind = image()
    require(kind == 'recovery' or (release and kind == 'release'),
            f'writing {what} requires the recovery image' + (', or the release with its deck held' if release else ''))
    problems = runtime(kind)
    require(not problems, '; '.join(problems))
    running = remote.target()
    require(running == target, f'the package is for {target}, the controller is {running}')
    info = geometry(g, CAPTURED)
    if kind == 'recovery':
        require(unit.text(shell(WRITER_PATH, '--version')) == f'{WRITER} v1', 'the bounded raw MTD writer is required')
    writer_done()
    return info, kind
