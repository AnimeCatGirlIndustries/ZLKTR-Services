# SPDX-License-Identifier: MIT
"""Every test of the package runs against a store of its own, never this machine's."""
import copy
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time

from loaderkit import CONTRACT, make_loader
import pytest

from zlktr_services.image import loader, package
from zlktr_services.image import zimage as header
from zlktr_services.util import journal, keep
from zlktr_services.util import store as settings
from zlktr_services.util.hashing import sha256

XS = [sys.executable, '-m', 'zlktr_services.cli']

# How long a test waits for something that has to come: longer than that is hung. It is never how long a thing may
# take, which on a busy host is anything: a process alone can take seconds to start.
HUNG_SECONDS = 120
# a command that lasts until its test ends it, and a run's --wait that never runs out in one
SLEEP = [sys.executable, '-c', 'import time; time.sleep(600)']
LONG_WAIT = '600'


STARTED = []                                 # the running test's processes


def start(command, **options):
    """A process beside the test: `until` watches it, and it is killed when the test ends, however that ends."""
    process = subprocess.Popen(command, **options)
    STARTED.append(process)
    return process


@pytest.fixture(autouse=True)
def nothing_left():
    yield
    while STARTED:
        process = STARTED.pop()
        process.kill()
        process.wait()


def until(condition):
    """Wait for `condition()`. A process of the test's that ends meanwhile, or had ended and nobody had waited for it,
    fails the test at once with what it said: what is waited for may have been its to do."""
    deadline = time.monotonic() + HUNG_SECONDS
    watched = [process for process in STARTED if process.returncode is None]
    while not condition():
        for process in watched:
            if process.poll() is not None and not condition():          # asked again: it may have done it and ended since
                said = process.stderr.read() if process.stderr else 'its stderr is the test\'s own'
                pytest.fail(f'{process.args} ended with {process.returncode}: {said}')
        assert time.monotonic() < deadline, 'hung'
        time.sleep(0.02)


def taken(process):
    """Whether a lease run has its lease and has said so in the journal, the last it does before its command."""
    return any(entry['verb'] == 'lease taken' and entry['pid'] == process.pid for entry in journal.tail(20))


def host_of(processors, tmp_path, monkeypatch):
    """A host of so many processors, whatever this one has, for this process and those it starts: the emulator's
    places and the load limit follow it. All of them read the free bytes of every disk from the file `free`, 100 GB
    until a test writes another figure (`disk`). Every Python reads `sitecustomize` at its start; PYTHON_CPU_COUNT would
    do from 3.13 only."""
    directory = tmp_path / 'host'
    directory.mkdir(exist_ok=True)
    free = directory / 'free'
    if not free.exists():
        free.write_text(str(100 * 10**9))
    (directory / 'sitecustomize.py').write_text(
        f'import os, shutil\nos.cpu_count = lambda: {processors}\n'
        f'shutil.disk_usage = lambda path: shutil._ntuple_diskusage(0, 0, int(open({str(free)!r}).read()))\n')
    # no kept bytecode: a second host in one test would be read as the first
    monkeypatch.setenv('PYTHONDONTWRITEBYTECODE', '1')
    others = [entry for entry in os.environ.get('PYTHONPATH', '').split(os.pathsep) if entry and entry != str(directory)]
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join([str(directory), *others]))
    monkeypatch.setattr(os, 'cpu_count', lambda: processors)
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: shutil._ntuple_diskusage(0, 0, int(free.read_text())))


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(keep, '_sync', lambda fd: None)      # a test's files need not outlive the power
    path = tmp_path / 'store'
    path.mkdir()
    monkeypatch.setenv('XS_STORE', str(path))
    (tmp_path / 'build').mkdir()
    monkeypatch.setenv('ZLKTR_BUILD_DIR', str(tmp_path / 'build'))
    # nor this machine's settings, in this process or one it starts, when a test takes a variable away:
    # git reads these last, and an empty setting names nothing
    monkeypatch.setenv('GIT_CONFIG_COUNT', '2')
    for n, key in enumerate(('zlktr.store', 'zlktr.build')):
        monkeypatch.setenv(f'GIT_CONFIG_KEY_{n}', key)
        monkeypatch.setenv(f'GIT_CONFIG_VALUE_{n}', '')
    settings.setting.cache_clear()
    for key in tuple(os.environ):
        if key.startswith('XS_LEASE_'):
            monkeypatch.delenv(key)
    monkeypatch.delenv('ZLKTR_HOLDER', raising=False)
    host_of(4, tmp_path, monkeypatch)
    return Path(path)


@pytest.fixture
def disk(tmp_path):
    """`disk(gigabytes)`: what every disk has free from now on, for the commands a test starts and has started."""
    def free(gigabytes):
        new = tmp_path / 'host' / 'free.new'
        new.write_text(str(round(gigabytes * 10**9)) if gigabytes is not None else 'not a number')
        new.replace(tmp_path / 'host' / 'free')
    return free


# The unit's NAND table as its kernels have it: label: (MTD number, offset, size)
TABLE = {'boot': (0, 0, 0x300000), 'bb1': (1, 0x300000, 0x100000), 'env': (2, 0x400000, 0x100000),
         'kernel_a': (3, 0x500000, 0xa00000), 'kernel_b': (4, 0xf00000, 0xa00000), 'ubi': (5, 0x1900000, 0xe600000),
         'bbt': (6, 0xff00000, 0x100000)}


# Byte-level delivery tests keep every block and page, including OOB and marker positions,
# but use smaller pages. The manifest tests above this layer always use the real contract.
FULL_NAND = os.environ.get('XS_TEST_FULL_NAND') == '1'
SCALE = 1 if FULL_NAND else 32
SMALL_TABLE = {name: (number, offset // SCALE, size // SCALE) for name, (number, offset, size) in TABLE.items()}


def writer_contract():
    contract = copy.deepcopy(CONTRACT)
    nand = contract['nand']
    for key in ('page', 'raw_page', 'oob', 'erase'):
        nand[key] //= SCALE
    for part in (nand['boot'], nand['env'], *contract['slots'].values()):
        part['offset'] //= SCALE
        part['size'] //= SCALE
    for region in nand['copies']:
        region['start'] //= SCALE
        region['size'] //= SCALE
    return contract


WRITER_CONTRACT = writer_contract()
G = loader.geometry(WRITER_CONTRACT)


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


def zimage(length=0x4000, unpacked=0x100000, bss=0x8000, heap=0x10000):
    """A file with an ARM zImage's header and size table and nothing else."""
    z = bytearray(length)
    struct.pack_into('<3I', z, 0x24, header.MAGIC, 0, length)
    struct.pack_into('<3I', z, 0x30, 0x04030201, header.TABLE_MARK, 0x100)
    struct.pack_into('<7I', z, 0x100, 6, header.TABLE_MAGIC, 0x200, bss, 0x8000, heap, 0)
    struct.pack_into('<I', z, 0x200, unpacked)
    return bytes(z)


MODERN_MAP = b'c0008000 T _text\nc00081c0 T _stext\nc0110000 B _end\n'


def spec_at(path, args='console=ttymxc0,115200 recovery rdinit=/init', profile='recovery', system_map=MODERN_MAP, initrd=True):
    source = '/dts-v1/; / { compatible = "pioneerdj,xdj-xz", "fsl,imx6q"; chosen { bootargs = "' + args + '"; }; };'
    dtb = subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb'], input=source.encode(), capture_output=True, check=True).stdout
    parts = dict(kernel=zimage(), dtb=dtb, initrd=b'\x1f\x8b\x08' + bytes(40), system_map=system_map)
    if not initrd:
        del parts['initrd']
    text = f'schema = 2\nprofile = "{profile}"\ntarget = "hardware"\nkernel_release = "7.3.4"\nprovenance = "synthetic bounded inputs"\n'
    for name, data in parts.items():
        (path / (name + '.bin')).write_bytes(data)
        text += f'\n[inputs.{name}]\npath = "{name}.bin"\nsha256 = "{sha256(data)}"\n'
    spec = path / 'spec.toml'
    spec.write_text(text)
    return spec


@pytest.fixture(scope='session')
def fits(tmp_path_factory):
    """`fits(label)`: the directory of a package `xs package` made, a different image for each label. Made once
    a run; a test changes a copy, never these."""
    root, made = tmp_path_factory.mktemp('fits'), {}
    loader = make_loader(root / 'loader')

    def fit(label='a'):
        if label not in made:
            source = root / label
            source.mkdir()
            spec = spec_at(source, args=f'console=ttymxc0,115200 recovery loglevel={len(made)} rdinit=/init')
            package.package(spec, source / 'package', build=loader)
            made[label] = source / 'package'
        return made[label]
    return fit


@pytest.fixture
def kept(monkeypatch):
    """`kept(directory)`: refused unless every file there was kept whole, on the disk with its directory's names, by now."""
    synced, whole, names = {}, keep.whole, keep.names

    def note(path, data, mode=None):
        whole(path, data, mode)
        synced[path] = bytes(data)
        return path
    listed = set()
    monkeypatch.setattr(keep, 'whole', note)
    monkeypatch.setattr(keep, 'names', lambda directory: (listed.add(Path(directory)), names(directory))[1])

    def check(directory):
        files = [p for p in Path(directory).rglob('*') if p.is_file()]
        assert files and all(synced.get(p) == p.read_bytes() for p in files), (files, list(synced))
        assert Path(directory).parent in listed, 'the directory itself could be lost'
        return files
    return check
