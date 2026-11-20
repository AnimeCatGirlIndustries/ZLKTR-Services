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
           'rdinit=/init ip=none xzii.other=1 xzii.utility.mac=02:00:00:00:00:01 xzii.source=tftp xzii.trial=abc')


def test_only_identity_is_carried_into_the_targets_own_boot_policy():
    own = ['console=ttymxc0,115200', 'recovery', 'rdinit=/init', 'xzii.image=new']
    line = kexec.command_line(own, RUNNING).split()
    assert line == own + ['xzii.utility.mac=02:00:00:00:00:01', 'xzii.source=kexec']


def test_one_shared_connection_per_run_and_a_fresh_one_after_kexec(monkeypatch):
    from xzii_services import unit
    monkeypatch.delenv(unit.SSH_VARIABLE, raising=False)
    asked = []
    monkeypatch.setattr(unit, '_ask', lambda: asked.append(1) or '192.0.2.2')
    monkeypatch.setattr(unit, '_known', {})
    shared = unit.ssh()
    assert 'ControlMaster=auto' in shared and any(o.startswith('ControlPath=/tmp/xs-ssh-') for o in shared)
    unit.ssh()
    assert len(asked) == 1                      # the address is asked once, then reused
    fresh = unit.ssh(fresh=True)
    assert 'ControlMaster=no' in fresh and 'ControlPath=none' in fresh and len(asked) == 2
