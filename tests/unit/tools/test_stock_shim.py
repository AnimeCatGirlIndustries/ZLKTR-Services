# SPDX-License-Identifier: GPL-3.0-only
"""The shim's tree-to-tags part, compiled for this machine and called, and its packer.

shim.c is the same file the stock container compiles for the controller; here the host's C compiler
makes a library of it. What only the controller's build can show (that the image runs wherever it
is put) is build_shim.sh's check.
"""
import ctypes
import gzip
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from stock import shim, slotimg
from stock.package import carrier_tree, kernel_memory, package_spec
from xzii_services.delivery import kexec
from xzii_services.image import legacy, package, payload

RECIPE = Path(shim.__file__).parent
CORE, MEM, REVISION, CMDLINE, INITRD2 = 0x54410001, 0x54410002, 0x54410007, 0x54410009, 0x54420005
NOT_A_TREE, NO_MEMORY, NO_COMMAND_LINE, BAD_ROOT_RANGE, COMMAND_LINE_TOO_LONG, NO_ROOM = range(1, 7)
XZ = 0x63715  # what the stock kernel reports on a unit: DIGPROG 0x00630005, the XZ's board revision
STOCK = 'console=ttymxc0,115200 consoleblank=0 ti_tsc=1 jtag=on isolcpus=3 ip=none rootwait video=mxcfb0 xzii.profile=stock rdinit=/init'
ADDRESS = bytes.fromhex('021122334455')  # a locally administered address, no unit's


@pytest.fixture(scope='module')
def lib(tmp_path_factory):
    compiler = shutil.which('cc')
    assert compiler, "the shim's host tests need a C compiler (cc)"
    library = tmp_path_factory.mktemp('shim') / 'shim.so'
    subprocess.run([compiler, '-shared', '-fPIC', '-O1', '-Wall', '-Wextra', '-Werror',
                    '-o', str(library), str(RECIPE / 'shim.c')], check=True)
    loaded = ctypes.CDLL(str(library))
    loaded.xz_tags.argtypes = [ctypes.c_char_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                               ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32]
    loaded.xz_tags.restype = ctypes.c_int
    loaded.xz_revision.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    loaded.xz_revision.restype = ctypes.c_uint32
    return loaded


def tree(root):
    """A device tree blob from nested dicts: a dict is a node, bytes a property, properties first."""
    strings = bytearray()

    def name(text):
        at = strings.find(text.encode() + b'\0')
        if at < 0:
            at = len(strings)
            strings.extend(text.encode() + b'\0')
        return at

    def node(label, contents):
        out = struct.pack('>I', 1) + label.encode() + b'\0'
        out += bytes(-len(out) % 4)
        for key, value in contents.items():
            if not isinstance(value, dict):
                out += struct.pack('>3I', 3, len(value), name(key)) + value + bytes(-len(value) % 4)
        for key, value in contents.items():
            if isinstance(value, dict):
                out += node(key, value)
        return out + struct.pack('>I', 2)

    structure = node('', root) + struct.pack('>I', 9)
    header = struct.pack('>10I', 0xd00dfeed, 56 + len(structure) + len(strings), 56, 56 + len(structure),
                         40, 17, 16, 0, len(strings), len(structure))
    return header + bytes(16) + structure + bytes(strings)


def cell(*values):
    return struct.pack(f'>{len(values)}I', *values)


def text(value):
    return value.encode() + b'\0'


def loader_b(line=STOCK, address=ADDRESS, **chosen):
    """The carrier tree as loader B hands it over: the root's place and the address filled in."""
    chosen = {'linux,initrd-start': cell(0x1e000000), 'linux,initrd-end': cell(0x1fc5a000)} | chosen
    return {'#address-cells': cell(1), '#size-cells': cell(1),
            'chosen': {'bootargs': text(line)} | chosen,
            'aliases': {'ethernet0': text('/ethernet@2188000')},
            'memory': {'device_type': text('memory'), 'reg': cell(0x10000000, 0x40000000)},
            'ethernet@2188000': {'local-mac-address': address}}


def expected(line, root=(0x1e000000, 0x1fc5a000), revision=XZ, memory=(0x10000000, 0x40000000)):
    """The list U-Boot 2009.08 writes (lib_arm/bootm.c), as words."""
    words = [5, CORE, 0, 0, 0, 3, REVISION, revision, 4, MEM, memory[1], memory[0]]
    count = (8 + len(line) + 1 + 4) >> 2
    words += [count, CMDLINE, *struct.unpack(f'<{count - 2}I', line.encode().ljust(4 * (count - 2), b'\0'))]
    if root:
        words += [4, INITRD2, root[0], root[1] - root[0]]
    return words + [0, 0]


def tags(lib, blob, room=2048, revision=XZ, limit=None, watchdog=0):
    out = (ctypes.c_uint32 * (room + 1))(*([0xdeadbeef] * (room + 1)))
    count = lib.xz_tags(blob, len(blob) if limit is None else limit, revision, watchdog, out, room)
    assert out[room] == 0xdeadbeef
    if count > 0:
        assert all(word == 0xdeadbeef for word in out[count:]), 'written past the list'
        return list(out[:count])
    return count


def test_revision_is_stock_loader_a_arithmetic(lib):
    assert lib.xz_revision(0, 0x00630005) == XZ
    assert lib.xz_revision(0, 0x00630002) == 0x63712
    assert lib.xz_revision(0x00600000, 0x00630005) == 0x60710  # the SoloLite word wins when it names one


def test_loader_b_tree_gives_stock_loader_a_tags(lib):
    line = STOCK + ' xzii.image=0123456789ab xzii.source=tftp'
    assert tags(lib, tree(loader_b(line))) == expected(line + ' fec_mac=02:11:22:33:44:55')


def test_kexec_carries_the_address_as_a_word(lib):
    line = STOCK + ' xzii.image=0123456789ab xzii.utility.mac=02:AA:bb:33:44:55 xzii.source=kexec'
    blob = tree(loader_b(line, address=bytes(6)))
    assert tags(lib, blob) == expected(line + ' fec_mac=02:AA:bb:33:44:55')


@pytest.mark.parametrize('line', [
    STOCK + ' xzii.utility.mac=02:AA:bb:33:44',          # short
    STOCK + ' xzii.utility.mac=02:AA:bb:33:44:5g',       # not hexadecimal
    STOCK + ' xzii.utility.mac=02:AA:bb:33:44:55:66',    # long
    STOCK + ' notxzii.utility.mac=02:AA:bb:33:44:55',    # another word that ends the same
])
def test_a_word_that_is_not_an_address_adds_nothing(lib, line):
    assert tags(lib, tree(loader_b(line, address=bytes(6)))) == expected(line)


@pytest.mark.parametrize('address', [bytes(6), bytes.fromhex('011122334455'), bytes.fromhex('0211223344')])
def test_an_address_no_loader_filled_in_adds_nothing(lib, address):
    assert tags(lib, tree(loader_b(address=address))) == expected(STOCK)


def test_a_line_with_its_own_fec_mac_is_left_alone(lib):
    line = 'fec_mac=02:00:00:00:00:01 ' + STOCK
    assert tags(lib, tree(loader_b(line))) == expected(line)


def test_leading_spaces_are_skipped_as_u_boot_skips_them(lib):
    assert tags(lib, tree(loader_b('  ' + STOCK, address=bytes(6)))) == expected(STOCK)


def test_a_running_watchdog_is_told_on_the_command_line(lib):
    line = STOCK + ' xzii.image=0123456789ab xzii.source=tftp'
    assert tags(lib, tree(loader_b(line)), watchdog=4) == expected(line + ' fec_mac=02:11:22:33:44:55 xzii.watchdog=1')
    assert tags(lib, tree(loader_b(line, address=bytes(6))), watchdog=1) == expected(line + ' xzii.watchdog=1')
    assert tags(lib, tree(loader_b(line)), watchdog=0) == expected(line + ' fec_mac=02:11:22:33:44:55')
    # the word counts against the kernel's limit: 16 characters
    fits = STOCK + ' a=' + 'x' * (1023 - 16 - len(STOCK) - 3)
    assert tags(lib, tree(loader_b(fits, address=bytes(6))), watchdog=4) == expected(fits + ' xzii.watchdog=1')
    assert tags(lib, tree(loader_b(fits + 'x', address=bytes(6))), watchdog=4) == -COMMAND_LINE_TOO_LONG


def test_no_root_no_initrd_tag(lib):
    blob = tree(loader_b() | {'chosen': {'bootargs': text(STOCK)}})
    assert tags(lib, blob) == expected(STOCK + ' fec_mac=02:11:22:33:44:55', root=None)


@pytest.mark.parametrize('extra', range(8))
def test_command_line_tag_size_at_every_alignment(lib, extra):
    line = STOCK + ' a=' + 'x' * extra
    assert tags(lib, tree(loader_b(line, address=bytes(6)))) == expected(line)


def test_two_cell_addresses_and_a_node_with_a_unit_address(lib):
    blob = tree({'chosen': {'bootargs': text(STOCK), 'linux,initrd-start': cell(0, 0x1e000000),
                            'linux,initrd-end': cell(0, 0x1fc5a000)},
                 'memory@10000000': {'reg': cell(0, 0x10000000, 0x40000000)}})  # the defaults: 2 and 1
    assert tags(lib, blob) == expected(STOCK)


def test_the_alias_names_one_node_among_others_of_its_name(lib):
    other = bytes.fromhex('02ffffffffff')
    blob = tree(loader_b() | {
        'aliases': {'ethernet0': text('/soc/bus@2100000/ethernet@2188000')},
        'ethernet@2188000': {'local-mac-address': other},
        'other': {'bus@2100000': {'ethernet@2188000': {'local-mac-address': other}}},
        'soc': {'bus@2000000': {'ethernet@2188000': {'local-mac-address': other}},
                'bus@2100000': {'ethernet@2188000': {'local-mac-address': ADDRESS,
                                                     'child': {'local-mac-address': other}},
                                'ethernet@2188000x': {'local-mac-address': other}}}})
    assert tags(lib, blob) == expected(STOCK + ' fec_mac=02:11:22:33:44:55')


@pytest.mark.parametrize('change, why', [
    ({'memory': {}}, NO_MEMORY),
    ({'memory': {'reg': cell(0x10000000, 0)}}, NO_MEMORY),
    ({'memory': {'reg': cell(0x10000000)}}, NO_MEMORY),
    ({'#address-cells': cell(3)}, NO_MEMORY),
    ({'chosen': {}}, NO_COMMAND_LINE),
    ({'chosen': {'bootargs': b'unterminated'}}, NO_COMMAND_LINE),
    ({'chosen': {'bootargs': b''}}, NO_COMMAND_LINE),
    ({'chosen': {'bootargs': b'\0'}}, NO_COMMAND_LINE),
    ({'chosen': {'bootargs': b'   \0'}}, NO_COMMAND_LINE),
    ({'chosen': {'bootargs': text(STOCK), 'linux,initrd-start': cell(0x1e000000)}}, BAD_ROOT_RANGE),
    ({'chosen': {'bootargs': text(STOCK), 'linux,initrd-end': cell(0x1e000000)}}, BAD_ROOT_RANGE),
    ({'chosen': {'bootargs': text(STOCK), 'linux,initrd-start': cell(0x1e000000),
                 'linux,initrd-end': cell(0x1e000000)}}, BAD_ROOT_RANGE),
    ({'chosen': {'bootargs': text(STOCK), 'linux,initrd-start': cell(1, 0x1e000000),
                 'linux,initrd-end': cell(1, 0x1fc5a000)}}, BAD_ROOT_RANGE),
    ({'chosen': {'bootargs': text(STOCK), 'linux,initrd-start': b'\x1e\0\0',
                 'linux,initrd-end': cell(0x1fc5a000)}}, BAD_ROOT_RANGE),
])
def test_a_tree_that_does_not_say_enough_gives_no_list(lib, change, why):
    assert tags(lib, tree(loader_b() | change)) == -why


def test_the_kernel_command_line_limit(lib):
    fits = STOCK + ' a=' + 'x' * (1023 - len(STOCK) - 3)
    assert len(fits) == 1023
    assert tags(lib, tree(loader_b(fits, address=bytes(6)))) == expected(fits)
    assert tags(lib, tree(loader_b(fits + 'x', address=bytes(6)))) == -COMMAND_LINE_TOO_LONG
    # the address counts: 26 characters are added to the line
    assert tags(lib, tree(loader_b(fits[:1023 - 26]))) == expected(fits[:1023 - 26] + ' fec_mac=02:11:22:33:44:55')
    assert tags(lib, tree(loader_b(fits[:1023 - 25]))) == -COMMAND_LINE_TOO_LONG


def test_no_room_writes_nothing(lib):
    blob = tree(loader_b())
    need = len(expected(STOCK + ' fec_mac=02:11:22:33:44:55'))
    assert tags(lib, blob, room=need) == expected(STOCK + ' fec_mac=02:11:22:33:44:55')
    assert tags(lib, blob, room=need - 1) == -NO_ROOM


def test_what_is_not_a_tree(lib):
    blob = tree(loader_b())
    assert tags(lib, b'\0' * 64) == -NOT_A_TREE
    assert tags(lib, blob, limit=len(blob) - 1) == -NOT_A_TREE      # longer than what it may read
    assert tags(lib, blob, limit=39) == -NOT_A_TREE
    old = bytearray(blob)
    struct.pack_into('>I', old, 20, 16)
    assert tags(lib, bytes(old)) == -NOT_A_TREE
    outside = bytearray(blob)
    struct.pack_into('>I', outside, 36, len(blob))                   # a structure block past the end
    assert tags(lib, bytes(outside)) == -NOT_A_TREE


def test_a_damaged_structure_gives_no_list(lib):
    """Every cut of the structure block: no list from a tree that ends early, and no crash."""
    blob = tree(loader_b())
    start, size = struct.unpack_from('>I', blob, 8)[0], struct.unpack_from('>I', blob, 36)[0]
    for cut in range(0, size - 4, 4):
        short = bytearray(blob)
        struct.pack_into('>I', short, 36, cut)
        assert tags(lib, bytes(short)) < 0, cut
    for at in range(start, start + size, 4):      # one word overwritten: whatever it answers, it stays in bounds
        bad = bytearray(blob)
        struct.pack_into('>I', bad, at, 0xffffffff)
        tags(lib, bytes(bad))


def fake_shim():
    """The header build_shim.sh's image begins with (shim.S), the words `wrap` writes still zero."""
    image = bytearray(shim.SIZE)
    struct.pack_into('<I', image, slotimg.ZIMAGE_MAGIC_AT, slotimg.ZIMAGE_MAGIC)
    struct.pack_into('<3I', image, 0x30, 0x04030201, slotimg.ZIMAGE_TABLE_MARK, shim.TABLE)
    struct.pack_into('<7I', image, shim.TABLE, 6, slotimg.ZIMAGE_TABLE_MAGIC, 0, 0, 0x8000, 0x10000, 0)
    return bytes(image)


def fake_kernel(unpacked=2 * shim.MIB, padding=8):
    packed = gzip.compress(bytes(unpacked), mtime=0)
    image = bytearray(0x40) + packed + bytes(padding)
    image += bytes(-len(image) % 4)
    struct.pack_into('<3I', image, slotimg.ZIMAGE_MAGIC_AT, slotimg.ZIMAGE_MAGIC, 0, len(image))
    return bytes(image)


def test_wrap_is_a_zimage_to_the_packager_and_keeps_the_kernel_whole():
    kernel = fake_kernel()
    image = shim.wrap(fake_shim(), kernel, 2 * shim.MIB + 0x26000)
    assert image[shim.SIZE:] == kernel
    assert shim.zimage_length(image) == len(image)
    # the table xs package and kexec read: unpacked length, bss, the unpacker's heap
    assert legacy.zimage_sizes(image) == (2 * shim.MIB, 0x26000, 0x10000)
    at = struct.unpack_from('<I', image, shim.LENGTH_WORD_AT)[0]
    assert image[at:at + 4] == struct.pack('<I', 2 * shim.MIB)
    assert image[:shim.SIZE] != fake_shim() and len(image) % 4 == 0


def test_wrap_refusals():
    kernel, memory = fake_kernel(), 3 * shim.MIB
    with pytest.raises(ValueError, match='not the shim'):
        shim.wrap(fake_shim()[:-4], kernel, memory)
    with pytest.raises(ValueError, match='already wrapped'):
        shim.wrap(shim.wrap(fake_shim(), kernel, memory)[:shim.SIZE], kernel, memory)
    with pytest.raises(ValueError, match='not an ARM zImage'):
        shim.wrap(fake_shim(), bytes(len(kernel)), memory)
    with pytest.raises(ValueError, match='no gzip-compressed kernel'):
        shim.wrap(fake_shim(), fake_kernel(unpacked=4096), memory)
    with pytest.raises(ValueError, match='less than its unpacked length'):
        shim.wrap(fake_shim(), kernel, 2 * shim.MIB - 1)
    moved = bytearray(fake_shim())
    struct.pack_into('<I', moved, slotimg.ZIMAGE_TABLE_AT, shim.TABLE + 4)
    with pytest.raises(ValueError, match='size table'):
        shim.wrap(bytes(moved), kernel, memory)


def test_kernel_memory_is_from_the_first_byte_to_the_end():
    # the 3.0 kernel's _text comes after its init sections: the image begins at _stext
    system_map = '80008000 T _stext\n80008000 T stext\n800a9000 T _text\n807524ec B __bss_start\n807dbf14 B _end\n'
    assert kernel_memory(system_map) == 0x7d3f14
    assert kernel_memory('c0008000 T _text\nc0008080 T _stext\nc0110000 B _end\n') == 0x108000  # a modern kernel
    for damaged in ('80008000 T _stext\n800a9000 T _text\n', '800a9000 T _text\n807dbf14 B _end\n', '80008000 T _stext\n807dbf14 B _end\n',
                    '807dbf14 T _stext\n807dbf14 T _text\n80008000 B _end\n'):
        with pytest.raises(ValueError, match='does not bound'):
            kernel_memory(damaged)


def test_the_sources_agree_on_the_layout():
    """shim.S, shim.lds and build_shim.sh state the size and the header's places shim.py writes to."""
    source = (RECIPE / 'shim.S').read_text()
    assert f'#define SHIM_SIZE\t{shim.SIZE:#x}' in source
    assert '. = 0x2000;' in (RECIPE / 'shim.lds').read_text()
    assert f'-eq {shim.SIZE}' in (RECIPE / 'build_shim.sh').read_text()
    for at, what in [(slotimg.ZIMAGE_END_AT, 'its end'), (shim.LENGTH_WORD_AT, 'where the image holds'), (shim.BSS_AT, "the kernel's bss")]:
        assert f'.word\t0\t\t\t@ {at:#x}: {what}' in source


def carrier_as_loader_b_leaves_it(tmp_path, line):
    """The real carrier tree after what loader B does to it, done here by fdtput: the command line with
    its source, the root's place, the Ethernet address on the node the alias names."""
    blob, _ = carrier_tree()
    path = tmp_path / 'carrier.dtb'
    path.write_bytes(blob)
    for arguments in (['-t', 's', str(path), '/chosen', 'bootargs', line],
                      ['-t', 'x', str(path), '/chosen', 'linux,initrd-start', '1e000000'],
                      ['-t', 'x', str(path), '/chosen', 'linux,initrd-end', '1fc5a000'],
                      ['-t', 'bx', str(path), '/ethernet@2188000', 'local-mac-address', *ADDRESS.hex(' ').split()]):
        subprocess.run(['fdtput', *arguments], check=True)
    return path.read_bytes()


def test_the_carrier_tree_through_the_shim(lib, tmp_path):
    blob, _ = carrier_tree()
    line = package.fdt.Tree(blob).string('/chosen', 'bootargs')
    assert line == STOCK and 'fec_mac' not in line and 'mtdparts' not in line
    # as packaged, with no loader's hand on it: no root, no address
    assert tags(lib, blob) == expected(line, root=None)
    # loader B
    delivered = line + ' xzii.image=0123456789ab xzii.source=tftp'
    assert tags(lib, carrier_as_loader_b_leaves_it(tmp_path, delivered)) == expected(delivered + ' fec_mac=02:11:22:33:44:55')
    # kexec: xs load's line, the tree's address left zero
    carried = kexec.command_line((line + ' xzii.image=0123456789ab').split(), 'console=ttymxc0,115200 dev xzii.utility.mac=02:aa:bb:33:44:55 rdinit=/init')
    path = tmp_path / 'kexec.dtb'
    path.write_bytes(blob)
    subprocess.run(['fdtput', '-t', 's', str(path), '/chosen', 'bootargs', carried], check=True)
    assert tags(lib, path.read_bytes()) == expected(carried + ' fec_mac=02:aa:bb:33:44:55', root=None)


def test_a_stock_build_packages_as_a_stock_fit(tmp_path):
    """The files a stock build leaves and the spec it writes, through `xs package`."""
    kernel = shim.wrap(fake_shim(), fake_kernel(), 2 * shim.MIB + 0x26000)
    files = {'zImage-shim': kernel, 'carrier.dtb': carrier_tree()[0], 'initramfs.cpio.gz': gzip.compress(b'root', mtime=0),
             'System.map': f'80008000 T _stext\n800a9000 T _text\n{0x80008000 + 2 * shim.MIB + 0x26000:08x} B _end\n'.encode()}
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    spec = tmp_path / 'package.toml'
    spec.write_text(package_spec('3.0.101-xz-observe', 'a test', {name: payload.digest(data) for name, data in files.items()}))
    record = package.package(spec, tmp_path / 'out')
    item, _ = payload.read(tmp_path / 'out')
    assert (item.profile, item.format, item.target) == ('stock', 'fit', 'hardware')
    assert item.parts['kernel'] == kernel and record['inputs']['kernel_release'] == '3.0.101-xz-observe'
    assert item.bootargs.split()[-1] == 'xzii.image=' + item.image_id
    with pytest.raises(ValueError, match='cannot be written'):
        package_spec('3.0.101 observe', 'a test', {})
