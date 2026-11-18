# SPDX-License-Identifier: GPL-3.0-only
"""What the boot loader fetches: a U-Boot legacy multi-image of two parts, and those parts.

  part 1   the kernel's zImage with its device tree appended
  part 2   the root, a compressed cpio archive

`parts` checks both checksums and gives the kernel, the tree and the root as three separate pieces,
which is what a kexec load takes; `pack` makes an image with `mkimage`.

A utility image has full access to the controller: `full_access` takes the read-only property off every
NAND partition in its device tree.
"""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

HEADER = struct.Struct('>7I4B32s')
MAGIC, TYPE_MULTI = 0x27051956, 4
ZIMAGE_MAGIC, FDT_MAGIC = 0x016F2818, 0xD00DFEED


class NotAnImage(Exception):
    """The file is not a boot image of this form; the text says what is wrong."""


def parts(image):
    """(kernel, tree, root) of a boot image."""
    if len(image) < HEADER.size:
        raise NotAnImage('shorter than a header')
    fields = list(HEADER.unpack_from(image))
    magic, header_crc, _, size, _, _, data_crc, _, _, kind, _, _ = fields
    fields[1] = 0
    data = image[HEADER.size:HEADER.size + size]
    if magic != MAGIC or kind != TYPE_MULTI:
        raise NotAnImage('not a U-Boot multi-image')
    if zlib.crc32(HEADER.pack(*fields)) != header_crc or len(data) != size or zlib.crc32(data) != data_crc:
        raise NotAnImage('a checksum does not match')
    first, second, end = struct.unpack_from('>3I', data)
    if end != 0 or not first or not second:
        raise NotAnImage('not exactly two parts')
    kernel_part = data[12:12 + first]
    at = 12 + (first + 3 & ~3)
    root = data[at:at + second]
    if len(kernel_part) < 0x30 or struct.unpack_from('<I', kernel_part, 0x24)[0] != ZIMAGE_MAGIC:
        raise NotAnImage('the first part is not a zImage')
    start, stop = struct.unpack_from('<2I', kernel_part, 0x28)
    kernel = kernel_part[:stop - start]
    if len(kernel_part) < len(kernel) + 8 or struct.unpack_from('>I', kernel_part, len(kernel))[0] != FDT_MAGIC:
        raise NotAnImage('no device tree follows the zImage')
    tree = kernel_part[len(kernel):len(kernel) + struct.unpack_from('>I', kernel_part, len(kernel) + 4)[0]]
    return kernel, tree, root


def bootargs(tree):
    """The words of /chosen/bootargs in a device tree: the command line the image's builder gave it."""
    with tempfile.NamedTemporaryFile(suffix='.dtb') as file:
        file.write(tree)
        file.flush()
        found = subprocess.run(['fdtget', '-t', 's', file.name, '/chosen', 'bootargs'], capture_output=True, text=True)
    return found.stdout.split() if found.returncode == 0 else []


def _fdt(tree, *argv):
    """Run a dtc tool on a tree given as bytes; (exit status, standard output, the tree as it is afterwards)."""
    with tempfile.NamedTemporaryFile(suffix='.dtb') as file:
        file.write(tree)
        file.flush()
        done = subprocess.run([argv[0], *argv[1:-1], file.name, *argv[-1]], capture_output=True, text=True)
        file.seek(0)
        return done.returncode, done.stdout, file.read()


def partitions(tree):
    """[(label, node path)] of every NAND partition in a device tree; two may share a label."""
    found, pending = [], ['/']
    while pending:
        node = pending.pop()
        _, out, _ = _fdt(tree, 'fdtget', '-l', [node])
        for child in out.split():
            path = node.rstrip('/') + '/' + child
            if child.startswith('partition@'):
                status, label, _ = _fdt(tree, 'fdtget', '-t', 's', [path, 'label'])
                if status == 0:
                    found.append((label.strip(), path))
            else:
                pending.append(path)
    return found


def read_only(tree, path):
    """Whether a node carries the read-only property."""
    status, _, _ = _fdt(tree, 'fdtget', [path, 'read-only'])
    return status == 0


def full_access(tree):
    """The tree with the read-only property taken off every NAND partition. Checked."""
    for _, path in partitions(tree):
        if read_only(tree, path):
            status, _, tree = _fdt(tree, 'fdtput', '-d', [path, 'read-only'])
            if status:
                raise NotAnImage(f'fdtput could not make {path} writable')
    left = [label for label, path in partitions(tree) if read_only(tree, path)]
    if left:
        raise NotAnImage(f'still read-only: {", ".join(left)}')
    return tree


def header(image):
    """(load address, entry address, name) from a boot image's header."""
    fields = HEADER.unpack_from(image)
    return fields[4], fields[5], fields[11].rstrip(b'\0').decode()


def first_part(image):
    """The first part of a boot image as it is: the zImage, its tree, and the padding after them. The padding
    is what keeps the root clear of the kernel as it unpacks itself, and is kept by every repack."""
    first = struct.unpack_from('>I', image, HEADER.size)[0]
    return image[HEADER.size + 12:HEADER.size + 12 + first]


def pack(first, root, load, entry, name):
    """The boot image of two parts, made by mkimage; no time stamp in it."""
    with tempfile.TemporaryDirectory() as directory:
        one, two, out = Path(directory, 'first'), Path(directory, 'root'), Path(directory, 'image')
        one.write_bytes(first)
        two.write_bytes(root)
        done = subprocess.run(['mkimage', '-A', 'arm', '-O', 'linux', '-T', 'multi', '-C', 'none', '-a', hex(load), '-e', hex(entry),
                               '-n', name, '-d', f'{one}:{two}', str(out)], capture_output=True, text=True,
                              env=os.environ | {'SOURCE_DATE_EPOCH': '0'})
        if done.returncode:
            raise NotAnImage(f'mkimage failed: {done.stderr.strip()}')
        return out.read_bytes()


def with_full_access(image):
    """The same boot image with full access in its device tree; unchanged when it already has it. The first
    part keeps its length, so the root lands where it did."""
    kernel, tree, root = parts(image)
    opened = full_access(tree)
    if opened == tree:
        return image
    first = first_part(image)
    if len(kernel) + len(opened) > len(first):
        raise NotAnImage('the opened device tree does not fit where the tree was')
    new = pack((kernel + opened).ljust(len(first), b'\0'), root, *header(image))
    if parts(new) != (kernel, opened, root) or len(first_part(new)) != len(first):
        raise NotAnImage('the repacked image does not give back its parts at the same places')
    return new
