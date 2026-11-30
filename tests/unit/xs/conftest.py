# SPDX-License-Identifier: GPL-3.0-only
"""Every test of the package runs against a store of its own, never this machine's."""
from pathlib import Path
import struct
import sys

import pytest

XS = [sys.executable, '-m', 'xzii_services.cli']


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    path = tmp_path / 'store'
    monkeypatch.setenv('XS_STORE', str(path))
    monkeypatch.delenv('XZII_HOLDER', raising=False)
    return Path(path)


# The unit's NAND table as its kernels have it: label: (MTD number, offset, size)
TABLE = {'boot': (0, 0, 0x300000), 'bb1': (1, 0x300000, 0x100000), 'env': (2, 0x400000, 0x100000),
         'kernel_a': (3, 0x500000, 0xa00000), 'kernel_b': (4, 0xf00000, 0xa00000), 'ubi': (5, 0x1900000, 0xe600000),
         'bbt': (6, 0xff00000, 0x100000)}


def fdt(nodes):
    """A flattened device tree from {path: {property: bytes}}, parents before children."""
    strings, structure = bytearray(), bytearray()

    def name_at(name):
        found = strings.find(name.encode() + b'\0')
        if found < 0 or (found and strings[found - 1] != 0):
            found = len(strings)
            strings.extend(name.encode() + b'\0')
        return found
    stack = []
    for path, props in nodes.items():
        parts = [] if path == '/' else path.strip('/').split('/')
        while stack and stack != parts[:len(stack)]:
            structure.extend(struct.pack('>I', 2))
            stack.pop()
        node = parts[-1] if parts else ''
        structure.extend(struct.pack('>I', 1) + node.encode() + b'\0')
        structure.extend(b'\0' * (-len(structure) % 4))
        stack = parts
        for prop, value in props.items():
            structure.extend(struct.pack('>3I', 3, len(value), name_at(prop)) + value)
            structure.extend(b'\0' * (-len(structure) % 4))
    structure.extend(struct.pack('>I', 2) * (len(stack) + 1) + struct.pack('>I', 9))
    start, reserve = 56, 40
    total = start + len(structure) + len(strings)
    header = struct.pack('>10I', 0xD00DFEED, total, start, start + len(structure), reserve, 17, 16, 0, len(strings), len(structure))
    return header + b'\0' * (start - len(header)) + bytes(structure) + bytes(strings)


def tree(table=TABLE, bootargs=None):
    """A board tree with `table` as its fixed-partitions, and `bootargs` in /chosen."""
    nodes = {'/': {}, '/chosen': {} if bootargs is None else {'bootargs': bootargs.encode() + b'\0'},
             '/nand': {}, '/nand/partitions': {'compatible': b'fixed-partitions\0', '#address-cells': struct.pack('>I', 1),
                                               '#size-cells': struct.pack('>I', 1)}}
    for label, (_, offset, size) in table.items():
        nodes[f'/nand/partitions/partition@{offset:x}'] = {'label': label.encode() + b'\0', 'reg': struct.pack('>2I', offset, size)}
    return fdt(nodes)


def mtd_answer(table=TABLE, erase=0x20000, flags='0x400', bad='0'):
    """What the controller prints for delivery/device.py's READ: /proc/mtd, then number, flags and bad blocks."""
    rows = ''.join(f'mtd{n}: {size:08x} {erase:08x} "{label}"\n' for label, (n, _, size) in table.items())
    sysfs = ''.join(f'{n} {flags} {bad}\n' for n, _, _ in table.values())
    return ('dev:    size   erasesize  name\n' + rows + '--\n' + sysfs).encode()
