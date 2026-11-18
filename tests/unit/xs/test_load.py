# SPDX-License-Identifier: GPL-3.0-only
"""A boot image's parts, and the command line a kexec load starts an image with."""
import struct
import zlib

import pytest

from xzii_services.delivery import kexec
from xzii_services.image import uimage


def zimage(body=b'k' * 200):
    data = bytearray(0x30) + body
    struct.pack_into('<3I', data, 0x24, uimage.ZIMAGE_MAGIC, 0, len(data))
    return bytes(data)


def tree(size=64):
    return struct.pack('>2I', uimage.FDT_MAGIC, size) + b't' * (size - 8)


def multi(kernel_part, root):
    data = struct.pack('>3I', len(kernel_part), len(root), 0) + kernel_part + b'\0' * (-len(kernel_part) % 4) + root
    fields = [uimage.MAGIC, 0, 0, len(data), 0x10008000, 0x10008000, zlib.crc32(data), 5, 2, uimage.TYPE_MULTI, 0, b'test']
    fields[1] = zlib.crc32(uimage.HEADER.pack(*fields))
    return uimage.HEADER.pack(*fields) + data


def test_an_image_gives_its_three_parts():
    kernel, dtb, root = zimage(), tree(), b'r' * 333
    image = multi(kernel + dtb + b'\0' * 50, root)       # padding after the tree, as a packer leaves it
    assert uimage.parts(image) == (kernel, dtb, root)


def test_what_is_not_such_an_image_is_refused():
    image = multi(zimage() + tree(), b'root')
    for wrong, why in ((image[:20], 'shorter'), (b'X' + image[1:], 'not a U-Boot'), (image[:-1] + b'X', 'checksum'),
                       (multi(zimage(), b'root'), 'no device tree'), (multi(b'n' * 100 + tree(), b'root'), 'not a zImage')):
        with pytest.raises(uimage.NotAnImage, match=why):
            uimage.parts(wrong)


RUNNING = ('isolcpus=3 xzii.image=old console=ttymxc0,115200 fec_mac=02:00:00:00:00:01 mtdparts=gpmi-nand:3M(boot) jtag=on isolcpus=3 '
           'rdinit=/init ip=none xzii.utility.address=192.0.2.2/24 xzii.utility.mac=02:00:00:00:00:01 xzii.source=tftp xzii.trial=abc')


def test_the_command_line_is_the_images_words_the_boards_words_and_no_address():
    line = kexec.command_line(['isolcpus=3', 'nohz_full=3', 'xzii.image=new'], RUNNING).split()
    assert line[:3] == ['isolcpus=3', 'nohz_full=3', 'xzii.image=new'] and line[-1] == 'xzii.source=kexec'
    assert line.count('isolcpus=3') == 1 and 'xzii.image=old' not in line
    for kept in ('console=ttymxc0,115200', 'fec_mac=02:00:00:00:00:01', 'mtdparts=gpmi-nand:3M(boot)', 'jtag=on', 'rdinit=/init', 'ip=none',
                 'xzii.utility.mac=02:00:00:00:00:01'):
        assert kept in line
    assert not any(word.startswith(('xzii.utility.address=', 'xzii.trial=')) for word in line) and 'xzii.source=tftp' not in line


def test_an_image_names_itself_or_is_not_loaded():
    assert kexec.image_id(['a=b', 'xzii.image=1242c137eb4d']) == '1242c137eb4d'
    with pytest.raises(kexec.Refused):
        kexec.image_id(['a=b'])


DTS = '''/dts-v1/;
/ {
    chosen { bootargs = "isolcpus=3 xzii.image=0123456789ab"; };
    nand { partitions {
        partition@0 { label = "boot"; read-only; };
        partition@400000 { label = "env"; read-only; };
        partition@500000 { label = "bb2"; read-only; };
        partition@600000 { label = "bb2"; read-only; };
    }; };
};
'''


def compiled():
    import subprocess
    return subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb'], input=DTS.encode(), capture_output=True, check=True).stdout


def test_full_access_takes_read_only_off_every_partition_and_nothing_else():
    tree = compiled()
    assert len(uimage.partitions(tree)) == 4 and all(uimage.read_only(tree, path) for _, path in uimage.partitions(tree))
    opened = uimage.full_access(tree)
    assert not any(uimage.read_only(opened, path) for _, path in uimage.partitions(opened))
    assert [label for label, _ in uimage.partitions(opened)] == [label for label, _ in uimage.partitions(tree)]
    assert uimage.bootargs(opened) == ['isolcpus=3', 'xzii.image=0123456789ab']
    assert uimage.full_access(opened) == opened


def test_an_image_with_full_access_keeps_its_parts_where_they_were():
    kernel, tree, root = zimage(), compiled(), b'r' * 1001
    padding = b'\0' * 4096                                # what keeps the root clear of the unpacking kernel
    image = multi(kernel + tree + padding, root)
    opened = uimage.with_full_access(image)
    k, t, r = uimage.parts(opened)
    assert (k, r) == (kernel, root) and not any(uimage.read_only(t, path) for _, path in uimage.partitions(t))
    assert len(uimage.first_part(opened)) == len(uimage.first_part(image)) == len(kernel + tree + padding)
    assert opened.index(root) == image.index(root)
    assert uimage.header(opened) == uimage.header(image)
    assert uimage.with_full_access(opened) == opened
