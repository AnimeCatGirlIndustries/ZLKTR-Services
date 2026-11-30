# SPDX-License-Identifier: GPL-3.0-only
"""The controller's NAND partitions, by label: the table the running kernel has (/proc/mtd, sysfs where the kernel
has it, and where each partition starts from the running kernel's own tree, /sys/firmware/fdt), and the table an
image's own device tree declares (its fixed-partitions).

Every writer finds what it writes by label in the running table, never by a fixed MTD number or offset. A writer
whose input carries a tree (a FIT for a kernel slot) refuses when that tree and the running kernel disagree about a
partition it writes or the new image attaches: the image would then boot to a different table from the one written.
"""
from dataclasses import dataclass
import struct

from xzii_services import unit
from xzii_services.image import fdt
from xzii_services.util.errors import Refused, require

# linux/mtd/mtd-abi.h: the flag a partition has when the kernel allows writes to it
MTD_WRITEABLE = 0x400
# One round trip: /proc/mtd, then per partition its number, flags and bad blocks from sysfs ('-' where the kernel has
# no such file: the factory's 3.0 has neither)
READ = ("cat /proc/mtd; echo --; for d in /sys/class/mtd/mtd*; do case $d in *ro) continue;; esac; "
        "echo ${d##*/mtd} $(cat $d/flags 2>/dev/null || echo -) $(cat $d/bad_blocks 2>/dev/null || echo -); done")
# The running kernel's flattened tree (absent on the factory's 3.0)
TREE = 'cat /sys/firmware/fdt 2>/dev/null || true'


@dataclass(frozen=True)
class Partition:
    label: str
    number: int
    size: int
    erase: int
    writable: bool | None = None    # None: the running kernel does not say
    bad: int | None = None
    offset: int | None = None       # None: not looked up, or the running kernel has no tree to say

    @property
    def device(self):
        return f'/dev/mtd{self.number}'


def running(located=False):
    """{label: Partition} of the running kernel; `located`, each with where it starts, from the kernel's own tree."""
    table, _, extra = unit.text(READ).partition('\n--')
    known = {}
    for line in extra.splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[0].isdecimal():
            flags, bad = (None if value == '-' else value for value in fields[1:])
            known[int(fields[0])] = (bool(int(flags, 16) & MTD_WRITEABLE) if flags else None, int(bad) if bad else None)
    starts = {}
    if located:
        tree = unit.run(TREE, timeout=60)
        starts = {label: offset for label, (offset, _) in declared(tree).items()} if tree else {}
    parts = {}
    for line in table.splitlines():
        fields = line.split()
        if len(fields) == 4 and fields[0].startswith('mtd') and fields[0].endswith(':') and fields[3].startswith('"'):
            number, label = int(fields[0][3:-1]), fields[3].strip('"')
            parts[label] = Partition(label, number, int(fields[1], 16), int(fields[2], 16), *known.get(number, (None, None)),
                                     starts.get(label))
    if located:
        tree_sizes = declared(tree) if starts else {}
        for label, part in parts.items():
            require(label not in tree_sizes or tree_sizes[label][1] == part.size,
                    f'the running kernel\'s tree and /proc/mtd disagree about the size of {label}')
    return parts


def partition(label, table=None):
    """The running kernel's partition named `label`."""
    table = running() if table is None else table
    if label not in table:
        raise Refused(f'the controller shows no partition named {label}: the kernel it runs has '
                      + ('no NAND partitions' if not table else f'{", ".join(table)}'))
    return table[label]


def declared(tree):
    """{label: (offset, size)} of the fixed-partitions in a flattened device tree."""
    found = fdt.Tree(tree)
    nodes = [node for node in sorted(found.nodes) if (node, 'compatible') in found.props
             and 'fixed-partitions' in found.strings(node, 'compatible')]
    require(len(nodes) == 1, f'the tree has {len(nodes)} fixed-partitions nodes, not one')
    cells = [struct.unpack('>I', found.get(nodes[0], name))[0] for name in ('#address-cells', '#size-cells')]
    require(cells == [1, 1], 'the tree\'s partitions are not one cell of offset and one of size')
    table = {}
    for child in found.children(nodes[0]):
        if (child, 'label') in found.props:
            table[found.string(child, 'label')] = struct.unpack('>2I', found.get(child, 'reg'))
    return table


def check(tree, labels, table=None):
    """Refused unless the running kernel has each of `labels` where and as large as `tree` declares it."""
    table = running(located=True) if table is None else table
    expected = declared(tree)
    for label in labels:
        require(label in expected, f'the image\'s tree has no partition named {label}')
        have = partition(label, table)
        require(have.offset is not None, f'the running kernel has no tree to say where {label} is; boot one that does')
        require((have.offset, have.size) == tuple(expected[label]),
                f'{label} is {have.size:#x} bytes at {have.offset:#x} in the running kernel and {expected[label][1]:#x} at '
                f'{expected[label][0]:#x} in the image\'s tree: the image would boot to another table')


def placed(record, table=None):
    """Refused unless a package's partition (xz-uboot's record of it: name, mtd, nand_offset, size) is the running
    kernel's partition of that name, at that number, place and size."""
    table = running(located=True) if table is None else table
    have = partition(record.get('name'), table)
    require(have.offset is not None, f'the running kernel has no tree to say where {have.label} is; boot one that does')
    require((have.number, have.offset, have.size) == (record.get('mtd'), record.get('nand_offset'), record.get('size')),
            f'the package is for {have.label} as mtd{record.get("mtd")}, {record.get("size")} bytes at {record.get("nand_offset")}; '
            f'the running kernel has it as mtd{have.number}, {have.size} bytes at {have.offset}')
    return have


def fit_tree(data):
    """The device tree inside a FIT at the start of `data` (a slot's bytes, the FIT then padding), or None when `data`
    does not start with a FIT."""
    if len(data) < 8 or struct.unpack_from('>I', data)[0] != fdt.MAGIC:
        return None
    total = struct.unpack_from('>I', data, 4)[0]
    fit = fdt.Tree(data[:total])
    trees = [node for node in fit.children('/images') if fit.string(node, 'type') == 'flat_dt']
    require(len(trees) == 1, f'the FIT has {len(trees)} device trees, not one')
    return fit.get(trees[0], 'data')


def attaches(tree):
    """The labels of the partitions an image attaches by its own command line (`ubi.mtd=LABEL`)."""
    found = fdt.Tree(tree)
    words = found.string('/chosen', 'bootargs').split() if ('/chosen', 'bootargs') in found.props else []
    return {word.partition('=')[2].split(',')[0] for word in words if word.startswith('ubi.mtd=')}
