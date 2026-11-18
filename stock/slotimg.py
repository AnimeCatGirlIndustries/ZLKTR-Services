# SPDX-License-Identifier: GPL-3.0-only
"""A U-Boot multi-image for `bootm`: a kernel with its device tree appended, and a root image, laid out so the
root sits clear of the kernel as it unpacks itself. Used by the stock image packers."""
import struct
import zlib
from dataclasses import dataclass


# The stock environment (docs/boards/xdj-xz/boot-and-storage.md#the-environment): where
# `nand read` puts a slot, and how much of the slot it reads.
LOAD_ADDRESS = 0x10800000
SLOT_READ = 0x700000
SLOT_SIZE = 0xA00000
# Where the stock kernel's image header has U-Boot copy the kernel and enter it; RAM starts
# at 0x10000000 and the kernel's text 0x8000 above it.
RAM_BASE = 0x10000000
KERNEL_ADDRESS = RAM_BASE + 0x8000

# The legacy U-Boot image header (include/image.h in U-Boot 2009.08).
HEADER = struct.Struct(">7I4B32s")
IH_MAGIC = 0x27051956
IH_OS_LINUX = 5
IH_ARCH_ARM = 2
IH_TYPE_MULTI = 4
IH_COMP_NONE = 0

# The ARM zImage's own header (arch/arm/boot/compressed/head.S and vmlinux.lds.S).
ZIMAGE_MAGIC_AT = 0x24
ZIMAGE_MAGIC = 0x016F2818
ZIMAGE_END_AT = 0x2C
ZIMAGE_TABLE_MARK_AT = 0x34
ZIMAGE_TABLE_MARK = 0x45454545
ZIMAGE_TABLE_AT = 0x38
ZIMAGE_TABLE_MAGIC = 0x5A534C4B
FDT_MAGIC = 0xD00DFEED
# Beyond the sizes the zImage states of itself: its own bss and stack while it runs moved.
ZIMAGE_SLACK = 0x80000


class Unfit(Exception):
    """The parts cannot make an image U-Boot can start."""


@dataclass
class Layout:
    image: bytes
    kernel_part: int          # bytes of the first part: zImage, tree, padding
    root_address: int         # where the root image sits once the slot is read to LOAD_ADDRESS
    kernel_end: int           # end of the unpacked kernel and its bss
    moved_end: int            # end of the zImage after it has moved itself out of the kernel's way


def zimage_sizes(zimage):
    """(unpacked kernel bytes, kernel bss bytes, the unpacker's heap bytes) from the zImage's table."""
    if len(zimage) < 0x40 or struct.unpack_from("<I", zimage, ZIMAGE_MAGIC_AT)[0] != ZIMAGE_MAGIC:
        raise Unfit("the kernel is not an ARM zImage")
    if struct.unpack_from("<I", zimage, ZIMAGE_END_AT)[0] != len(zimage):
        raise Unfit("the zImage's stated end is not its length: something is already appended to it")
    if struct.unpack_from("<I", zimage, ZIMAGE_TABLE_MARK_AT)[0] != ZIMAGE_TABLE_MARK:
        raise Unfit("the zImage has no size table")
    table = struct.unpack_from("<I", zimage, ZIMAGE_TABLE_AT)[0]
    _, magic, size_at, bss, _, heap = struct.unpack_from("<6I", zimage, table)
    if magic != ZIMAGE_TABLE_MAGIC:
        raise Unfit("the zImage's size table is not where its header says")
    return struct.unpack_from("<I", zimage, size_at)[0], bss, heap


def pack(zimage, tree, root, read=SLOT_READ, name="xdj-xz"):
    """The slot image for a zImage, a device tree blob and a root image (a compressed cpio)."""
    if struct.unpack_from(">I", tree)[0] != FDT_MAGIC:
        raise Unfit("the tree is not a device tree blob")
    unpacked, bss, heap = zimage_sizes(zimage)
    kernel = zimage + tree
    # The zImage starts at KERNEL_ADDRESS, where the kernel it unpacks has to end up, so it
    # first moves itself (with the tree, which it may grow by half for the boot loader's
    # tags) to just past the unpacked kernel and its bss. The root image must be beyond that.
    kernel_end = KERNEL_ADDRESS + unpacked + bss
    moved_end = kernel_end + len(zimage) + len(tree) * 2 + heap + ZIMAGE_SLACK
    sizes = 12                                 # two lengths and the terminating zero
    root_offset = HEADER.size + sizes + (len(kernel) + 3 & ~3)
    if LOAD_ADDRESS + root_offset < moved_end:
        kernel += bytes(moved_end - LOAD_ADDRESS - root_offset)
        kernel += bytes(-len(kernel) % 4)
        root_offset = HEADER.size + sizes + len(kernel)
    data = struct.pack(">3I", len(kernel), len(root), 0)
    data += kernel + bytes(-len(kernel) % 4) + root + bytes(-len(root) % 4)
    if KERNEL_ADDRESS + len(kernel) > LOAD_ADDRESS:
        raise Unfit("the kernel part, copied to its address, would reach the image it is copied from")
    fields = [IH_MAGIC, 0, 0, len(data), KERNEL_ADDRESS, KERNEL_ADDRESS, zlib.crc32(data),
              IH_OS_LINUX, IH_ARCH_ARM, IH_TYPE_MULTI, IH_COMP_NONE, name.encode()]
    fields[1] = zlib.crc32(HEADER.pack(*fields))
    image = HEADER.pack(*fields) + data
    if len(image) > read:
        raise Unfit(f"the image is {len(image)} bytes and U-Boot reads {read} of the slot: {len(image) - read} too many")
    return Layout(image, len(kernel), LOAD_ADDRESS + root_offset, kernel_end, moved_end)


def unpack(image):
    """(zImage with tree and padding, root image) of a slot image, with both checksums checked."""
    fields = list(HEADER.unpack_from(image))
    magic, header_crc, _, size, load, entry, data_crc, os_, arch, kind, comp, _ = fields
    fields[1] = 0
    data = image[HEADER.size:HEADER.size + size]
    if (magic, os_, arch, kind, comp, load, entry) != (IH_MAGIC, IH_OS_LINUX, IH_ARCH_ARM, IH_TYPE_MULTI, IH_COMP_NONE,
                                                       KERNEL_ADDRESS, KERNEL_ADDRESS):
        raise Unfit("not a slot image")
    if zlib.crc32(HEADER.pack(*fields)) != header_crc or len(data) != size or zlib.crc32(data) != data_crc:
        raise Unfit("a checksum does not match")
    kernel_len, root_len, end = struct.unpack_from(">3I", data)
    if end != 0:
        raise Unfit("more than two parts")
    at = 12
    kernel = data[at:at + kernel_len]
    at += kernel_len + 3 & ~3
    return kernel, data[at:at + root_len]
