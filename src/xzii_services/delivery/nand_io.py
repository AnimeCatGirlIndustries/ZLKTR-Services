# SPDX-License-Identifier: GPL-3.0-only
"""The NAND as the recovery image's writers see it: the partitions a loader or slot write touches and reads, by label,
their geometry, raw and ECC reads, and the bounded block writer (one erase block, stopping at the first error, never
relocating; general nandwrite can relocate after a program failure even with --noskipbad)."""
from xzii_services import unit
from xzii_services.delivery import device, kexec, remote
from xzii_services.image.nand import BOOT_SIZE, ENV_SIZE, ERASE, PAGE, RAW_PAGE
from xzii_services.util.errors import require
from xzii_services.util.hashing import sha256
from xzii_services.util.render import shell

WRITER = 'mtd-block-write'
WRITER_SECONDS = 120
SLOT_SIZE = 0xa00000
# (label, size) of what a loader write touches, and of what a capture reads besides
INSTALLED = (('boot', BOOT_SIZE), ('env', ENV_SIZE))
CAPTURED = INSTALLED + (('kernel_a', SLOT_SIZE), ('kernel_b', SLOT_SIZE))


def number(label):
    """The MTD number the running kernel gives the partition named `label`: looked up at each use, never kept."""
    return device.partition(label).number


def geometry(parts=INSTALLED):
    """{label: sysfs fields} of the partitions, refused unless each is the labelled, writable NAND partition of the
    expected size and geometry with no bad block."""
    result, table = {}, device.running()
    for name, size in parts:
        number = device.partition(name, table).number
        fields = 'name type size erasesize writesize oobsize bad_blocks flags'
        lines = unit.text(f'for f in {fields}; do cat {shell(f"/sys/class/mtd/mtd{number}")}/$f || exit; done').splitlines()
        require(len(lines) == len(fields.split()), 'MTD geometry is incomplete')
        values = dict(zip(fields.split(), lines, strict=True))
        require(values['name'] == name and values['type'] == 'nand', 'MTD device/name/type differs')
        for field, expected in dict(size=size, erasesize=ERASE, writesize=PAGE, oobsize=RAW_PAGE - PAGE, bad_blocks=0).items():
            require(int(values[field]) == expected, f'mtd{number} ({name}) {field} differs; a good region of the expected geometry is required')
        require(int(values['flags'], 16) & device.MTD_WRITEABLE, 'MTD is not writable')
        result[name] = values
    return result


def raw(label, size, offset=0):
    """`size` data bytes of the partition from `offset`, raw: each page's data then its OOB."""
    # BusyBox -o means include OOB; mtd-utils -o means OMIT it. Name the applet
    # explicitly so installing mtd-utils cannot silently change capture layout.
    data = unit.run(shell('busybox', 'nanddump', '-n', '-o', '--bb=padbad', '-s', offset, '-l', size, f'/dev/mtd{number(label)}ro'), timeout=120)
    require(len(data) == size // PAGE * RAW_PAGE, 'short raw NAND read')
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


def write_block(label, offset, staged, after_sha256):
    """Write one staged erase block at `offset` of the partition with the bounded writer, and read it back raw."""
    unit.run(shell(f'/sbin/{WRITER}', f'/dev/mtd{number(label)}', offset, staged), timeout=WRITER_SECONDS)
    require(sha256(raw(label, ERASE, offset)) == after_sha256, f'raw read-back differs at {offset:#x}')


def preflight(target, what):
    """Refused unless the controller can take a NAND write for a package made for `target`: the recovery image,
    nothing running or mounted that crosses, the expected partitions, the bounded writer and none of it running."""
    require('recovery' in remote.words(), f'writing {what} requires the recovery image')
    problems = kexec.clean_runtime()
    require(not problems, '; '.join(problems))
    running = remote.target()
    require(running == target, f'the package is for {target}, the controller is {running}')
    info = geometry(CAPTURED)
    require(unit.text(shell(f'/sbin/{WRITER}', '--version')) == f'{WRITER} v1', 'the bounded raw MTD writer is required')
    writer_done()
    return info
