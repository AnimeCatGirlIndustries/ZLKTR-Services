# SPDX-License-Identifier: MIT
"""A kernel slot from a nand-slot package, against a stand-in recovery controller."""
from copy import deepcopy
import json

from conftest import SMALL_TABLE as TABLE
from conftest import WRITER_CONTRACT, G, fdt, mtd_answer, tree
import pytest

from zlktr_services import unit
from zlktr_services.delivery import kexec, nand_io, slot
from zlktr_services.util import store as stores
from zlktr_services.util.hashing import sha256

SIZE = G.sizes['kernel_b']
RAW = G.raw(SIZE)
# a package's partition as xzboot writes it: the slot as the controller has it
PARTITIONS = {letter: dict(G.sysfs(name), name=name, mtd=TABLE[name][0], nand_offset=TABLE[name][1])
              for letter, name in slot.SLOTS.items()}
# The loader build the packages name: the test contract, published by the fixture below
RECORD = {'build_id': 'b1', 'sha256': sha256(json.dumps(WRITER_CONTRACT).encode())}


@pytest.fixture
def contract():
    return deepcopy(WRITER_CONTRACT)


@pytest.fixture(autouse=True)
def loader_store(published):
    assert published == RECORD
BLOCKS = SIZE // G.erase
BOOT = b'\0' * G.raw(G.sizes['boot'])         # as the stand-in controller has it


def package(directory, before, after, ecc, operation='install', letter='b'):
    """A nand-slot package as xzboot writes it, with its actions computed from before and after."""
    directory.mkdir(parents=True, exist_ok=True)
    part = PARTITIONS[letter]
    name = part['name']
    files = {'before': (f'{name}-before.raw', before), 'after': (f'{name}-after.raw', after), 'ecc': ('slot-ecc.bin', ecc)}
    for file, data in files.values():
        (directory / file).write_bytes(data)
    actions = [dict(offset=o, nand_offset=part['nand_offset'] + o, bytes=G.erase,
                    before_sha256=sha256(G.block(before, o)), after_sha256=sha256(G.block(after, o)))
               for o in range(0, SIZE, G.erase) if G.block(before, o) != G.block(after, o)]
    manifest = dict(schema=3, kind='nand-slot', operation=operation, target='emulator', platform='pioneerdj,xdj-xz',
                    partition=dict(part), contract=RECORD, snapshot={f'{name}_sha256': sha256(before), 'boot_sha256': sha256(BOOT)},
                    files={k: dict(file=n, bytes=len(d), sha256=sha256(d)) for k, (n, d) in files.items()}, actions=actions)
    (directory / 'manifest.json').write_text(json.dumps(manifest))
    return directory


def with_blocks(base, changes):
    """A copy of raw slot bytes with whole erase blocks replaced: {block number: fill byte}."""
    data = bytearray(base)
    for number, fill in changes.items():
        at = number * G.erase // G.page * G.raw_page
        data[at:at + G.raw_block] = bytes([fill]) * G.raw_block
    return bytes(data)


class Controller:
    """mtd0 (boot), mtd2 (env), mtd3 (kernel_a), mtd4 (kernel_b) as raw bytes; the block writer; RAM scratch."""

    def __init__(self, kernel, ecc_for=None, fail_at=None, letter='b', marginal=False, cut=None):
        sizes = {0: G.sizes['boot'], 2: G.sizes['env'], 3: SIZE, 4: SIZE}
        self.slot = PARTITIONS[letter]['mtd']
        self.mtd = {n: bytearray(bytes([n]) * (size // G.page * G.raw_page)) for n, size in sizes.items()}
        self.mtd[self.slot] = bytearray(kernel)
        self.files, self.writes, self.ecc_for, self.fail_at, self.reads = {}, [], ecc_for or {}, fail_at, 0
        self.running_table = TABLE
        self.cut = cut                                    # how a failed write leaves its block: cut_block
        self.marginal, self.raw_reads = marginal, 0       # the factory copy's marginal cells: block 0 reads differently each time

    def run(self, command, data=None, timeout=30, check=True, named=False, fresh=False):
        say = lambda text: (text + '\n').encode()  # noqa: E731
        words = command.split()
        names = {0: 'boot', 2: 'env', 3: 'kernel_a', 4: 'kernel_b'}
        if command == 'cat /proc/cmdline':
            return say('console=ttymxc0 recovery rdinit=/init')
        if command.startswith('cat /proc/mtd'):
            return mtd_answer(self.running_table, G.erase)
        if command.startswith('cat /sys/firmware/fdt'):
            return tree(self.running_table)
        if command == 'cat /proc/device-tree/model':
            return say('Pioneer DJ XDJ-XZ (QEMU xdj-xz)')
        if command.startswith('for f in name'):
            number = int(command.split('/sys/class/mtd/mtd')[1][0])
            size = G.sizes[names[number]]
            return say('\n'.join([names[number], 'nand', str(size), str(G.erase), str(G.page), str(G.raw_page - G.page), '0', '0x400']))
        if command == '/sbin/mtd-block-write --version':
            return say('mtd-block-write v1')
        if command.startswith('i=0; while pidof'):
            return say('done')
        if command == f'cat /sys/class/mtd/mtd{self.slot}/ecc_failures /sys/class/mtd/mtd{self.slot}/corrected_bits':
            self.reads += 1
            return say(f'0 {3 * (self.reads // 2)}')
        if command.startswith('busybox nanddump -n -o'):
            offset, size, number = int(words[words.index('-s') + 1]), int(words[words.index('-l') + 1]), int(words[-1][8])
            at = offset // G.page * G.raw_page
            data = bytearray(self.mtd[number][at:at + size // G.page * G.raw_page])
            if self.marginal and number == self.slot and offset == 0 and 0 not in self.writes:
                self.raw_reads += 1
                data[100] ^= self.raw_reads & 1           # one bit that reads differently from one read to the next
            return bytes(data)
        if command.startswith('busybox nanddump --bb=padbad'):
            number = int(words[-1][8])
            if number != self.slot:                       # a protected region, read through ECC: its data bytes
                raw_part = bytes(self.mtd[number])
                return b''.join(raw_part[o:o + G.page] for o in range(0, len(raw_part), G.raw_page))
            return self.ecc_for.get(sha256(bytes(self.mtd[self.slot])), b'not readable')
        if command.startswith(('rm -rf', 'mkdir', 'chmod')):
            return b''
        if command.startswith('cat > '):
            self.files[words[2]] = data
            return b''
        if command.startswith('sha256sum /tmp/'):
            return say(sha256(self.files[words[1]]) + '  x')
        if command.startswith('/sbin/mtd-block-write /dev/mtd'):
            number, offset = int(words[1][8:]), int(words[2])
            assert number == self.slot, 'only the package\'s slot is ever written'
            at = offset // G.page * G.raw_page
            if offset == self.fail_at:
                if self.cut:
                    self.mtd[self.slot][at:at + G.raw_block] = cut_block(self.files[words[3]], self.cut)
                raise ValueError('program failed')
            self.mtd[self.slot][at:at + G.raw_block] = self.files[words[3]]
            self.writes.append(offset)
            return b''
        raise AssertionError(command)


@pytest.fixture
def controller(monkeypatch, store):
    def make(kernel, **options):
        made = Controller(kernel, **options)
        monkeypatch.setattr(unit, 'run', made.run)
        monkeypatch.setattr(kexec, 'clean_runtime', lambda: [])
        return made
    return make


STOCK = b'\x5a' * RAW
FIT = with_blocks(STOCK, {0: 0x11, 1: 0x22, 2: 0x33, BLOCKS - 1: 0xff})
ECC = b'\x11' * G.erase + b'\x22' * G.erase + b'\x33' * G.erase + b'\xff' * (SIZE - 3 * G.erase)


def test_what_was_there_is_on_the_disk_before_the_first_erase(tmp_path, controller, kept, monkeypatch):
    path, seen = package(tmp_path / 'install', STOCK, FIT, ECC), []
    controller(STOCK, ecc_for={sha256(FIT): ECC})
    block = nand_io.write_block
    monkeypatch.setattr(nand_io, 'write_block', lambda *a, **o: (seen.append(kept(next((stores.store() / 'slots').iterdir()))), block(*a, **o))[1])
    slot.write(path, 'install', say=lambda line: None)
    assert {p.name for p in seen[0]} == {'kernel_b-before.raw', 'manifest.json'}


@pytest.mark.parametrize('letter', ['a', 'b'])
def test_install_writes_exactly_the_packages_blocks_and_nothing_else(tmp_path, controller, letter):
    path = package(tmp_path / 'install', STOCK, FIT, ECC, letter=letter)
    unit_ = controller(STOCK, ecc_for={sha256(FIT): ECC}, letter=letter)
    written, name = PARTITIONS[letter]['mtd'], PARTITIONS[letter]['name']
    others = [n for n in (0, 2, 3, 4) if n != written]
    before = {n: bytes(unit_.mtd[n]) for n in others}
    result = slot.write(path, 'install', letter, say=lambda line: None)
    assert bytes(unit_.mtd[written]) == FIT and unit_.writes == [0, G.erase, 2 * G.erase, (BLOCKS - 1) * G.erase]
    assert result['complete'] and result['protected_unchanged'] and all(bytes(unit_.mtd[n]) == before[n] for n in others)
    assert result['partition'] == name and set(slot.plan(path)['protected']) == {'boot', 'env', 'kernel_a', 'kernel_b'} - {name}
    assert result['corrected_bits'] == 3
    assert slot.plan(path, letter=letter)['written']
    assert sorted(p.name for p in next((stores.store() / 'slots').iterdir()).iterdir()) == [
        f'{name}-after.raw', f'{name}-before.raw', 'manifest.json', 'result.json']


def test_a_slot_is_not_written_on_a_controller_that_is_not_clean(tmp_path, controller, monkeypatch):
    unit_ = controller(STOCK)
    monkeypatch.setattr(kexec, 'clean_runtime', lambda: ['the deck program is running'])
    with pytest.raises(ValueError, match='^the deck program is running$'):
        slot.write(package(tmp_path / 'install', STOCK, FIT, ECC), 'install', say=lambda line: None)
    assert unit_.writes == [] and unit_.files == {}


def test_a_package_made_from_another_controllers_capture_is_refused(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    unit_ = controller(STOCK)
    unit_.mtd[0][5] ^= 1                                  # the slot is the same: only the boot partition tells
    with pytest.raises(ValueError, match='boot differs from the snapshot the package is bound to'):
        slot.write(path, 'install', say=lambda line: None)
    assert unit_.writes == [] and unit_.files == {}


@pytest.mark.parametrize('field', ['before_sha256', 'after_sha256'])
def test_an_action_whose_hash_is_not_of_the_files_is_refused(tmp_path, field):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    manifest = json.loads((path / 'manifest.json').read_text())
    manifest['actions'][1][field] = '0' * 64
    (path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match=f'action hashes differ from the files at {G.erase:#x}'):
        slot.read(path, 'install')


def reorder(manifest):
    manifest['actions'].reverse()


@pytest.mark.parametrize('change, why', [
    (lambda m: m.update(kind='nand-boot'), 'not an XDJ-XZ nand-slot package'),
    (lambda m: m.update(schema=2), 'not an XDJ-XZ nand-slot package'),
    (lambda m: m.update(platform='another'), 'not an XDJ-XZ nand-slot package'),
    (lambda m: m.update(target='anything'), 'unknown target'),
    (lambda m: m['files']['ecc'].update(file='../slot-ecc.bin'), 'ecc is outside the package'),
    (lambda m: m['snapshot'].update(kernel_b_sha256='0' * 64), 'the snapshot is not the before file'),
    (reorder, 'actions are not in ascending order, once each'),
    (lambda m: m['actions'].insert(0, m['actions'][0]), 'actions are not in ascending order, once each'),
    (lambda m: m['actions'][-1].update(offset=SIZE), "an action outside kernel_b's erase blocks"),
    (lambda m: m['actions'][-1].update(offset=m['actions'][-1]['offset'] + 1), "an action outside kernel_b's erase blocks"),
    (lambda m: m['actions'][0].update(bytes=2 * G.erase), "an action outside kernel_b's erase blocks"),
    (lambda m: m['actions'][1].update(nand_offset=0), f'nand_offset differs from the slot\'s at {G.erase:#x}')])
def test_a_package_that_is_not_what_it_says_is_refused(tmp_path, change, why):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    (tmp_path / 'slot-ecc.bin').write_bytes(ECC)          # outside the package, and the same bytes
    manifest = json.loads((path / 'manifest.json').read_text())
    change(manifest)
    (path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match=why):
        slot.read(path, 'install')


@pytest.mark.parametrize('block, why', [(0, 'kernel_b changed after the preflight'), (40, "kernel_b differs outside the package's blocks")])
def test_a_slot_that_changes_between_the_plan_and_the_write_is_not_written(tmp_path, controller, monkeypatch, block, why):
    unit_ = controller(STOCK, ecc_for={sha256(FIT): ECC})
    directory = slot.run_directory

    def changed(kind):                                    # the first thing after the plan
        unit_.mtd[4][:] = with_blocks(STOCK, {block: 0x11})
        return directory(kind)
    monkeypatch.setattr(slot, 'run_directory', changed)
    with pytest.raises(ValueError, match=why):
        slot.write(package(tmp_path / 'install', STOCK, FIT, ECC), 'install', say=lambda line: None)
    assert unit_.writes == [] and unit_.files == {}


def test_a_slot_is_not_called_written_while_a_writer_still_runs(tmp_path, controller, monkeypatch):
    unit_ = controller(STOCK, ecc_for={sha256(FIT): ECC})
    monkeypatch.setattr(unit, 'run', lambda command, *rest, **named:
                        b'running' if command.startswith('i=0; while pidof') and unit_.writes else unit_.run(command, *rest, **named))
    with pytest.raises(ValueError, match='mtd-block-write is still running on the controller'):
        slot.write(package(tmp_path / 'install', STOCK, FIT, ECC), 'install', say=lambda line: None)
    assert not list((stores.store() / 'slots').glob('*/kernel_b-after.raw'))


def test_a_slot_whose_read_back_met_an_uncorrectable_page_is_an_error(tmp_path, controller, monkeypatch):
    controller(STOCK, ecc_for={sha256(FIT): ECC})
    counts = iter([(0, 0), (1, 0)])
    monkeypatch.setattr(slot, 'ecc_counts', lambda name: next(counts))
    with pytest.raises(ValueError, match='kernel_b does not read back through ECC as the package says'):
        slot.write(package(tmp_path / 'install', STOCK, FIT, ECC), 'install', say=lambda line: None)


@pytest.mark.parametrize('name, file', [('before', 'kernel_b-before.raw'), ('after', 'kernel_b-after.raw'), ('ecc', 'slot-ecc.bin')])
@pytest.mark.parametrize('damage', [lambda data: data[:-1], lambda data: bytes([data[0] ^ 1]) + data[1:]], ids=['short', 'changed'])
def test_a_damaged_file_of_a_package_is_refused(tmp_path, name, file, damage):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    (path / file).write_bytes(damage((path / file).read_bytes()))
    with pytest.raises(ValueError, match=f'^{name} is not the file the manifest names'):
        slot.read(path, 'install')


@pytest.mark.parametrize('name, file', [('before', 'kernel_b-before.raw'), ('after', 'kernel_b-after.raw'), ('ecc', 'slot-ecc.bin')])
def test_a_file_that_is_not_of_the_slots_size_is_refused_though_the_manifest_names_it(tmp_path, name, file):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    data = (path / file).read_bytes()[:-1]
    (path / file).write_bytes(data)
    manifest = json.loads((path / 'manifest.json').read_text())
    manifest['files'][name].update(bytes=len(data), sha256=sha256(data))
    (path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match=f'^{name} is not the file the manifest names'):
        slot.read(path, 'install')


@pytest.mark.parametrize('line, value, why', [
    (0, 'env', 'MTD device/name/type differs'), (1, 'nor', 'MTD device/name/type differs'), (7, '0x0', 'MTD is not writable'),
    (7, None, 'MTD geometry is incomplete'), (6, '1', r'mtd0 \(boot\) has bad blocks'), (4, '4096', "boot writesize is 4096, not the package's")])
def test_a_partition_that_is_not_as_the_package_needs_it_is_refused(tmp_path, controller, monkeypatch, line, value, why):
    """By the preflight that the loader writer shares."""
    unit_ = controller(STOCK)

    def run(command, *rest, **named):
        answer = unit_.run(command, *rest, **named)
        if not command.startswith('for f in name'):
            return answer
        lines = answer.decode().splitlines()
        lines[line:line + 1] = [] if value is None else [value]
        return '\n'.join(lines).encode()
    monkeypatch.setattr(unit, 'run', run)
    with pytest.raises(ValueError, match=why):
        slot.write(package(tmp_path / 'install', STOCK, FIT, ECC), 'install', say=lambda line: None)
    assert unit_.writes == [] and unit_.files == {}


def test_a_package_for_the_other_slot_is_refused_before_the_controller_is_asked(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC, letter='a')
    unit_ = controller(STOCK, letter='a')
    with pytest.raises(ValueError, match='the package is for kernel_a, not for slot b'):
        slot.write(path, 'install', 'b', say=lambda line: None)
    with pytest.raises(ValueError, match='the package is for kernel_a, not for slot b'):
        slot.plan(path, letter='b')
    assert unit_.writes == []


def test_restore_is_the_same_writer_on_another_package(tmp_path, controller):
    path = package(tmp_path / 'restore', FIT, STOCK, b'\x5a' * SIZE, operation='restore')
    unit_ = controller(FIT, ecc_for={sha256(STOCK): b'\x5a' * SIZE})
    slot.write(path, 'restore', say=lambda line: None)
    assert bytes(unit_.mtd[4]) == STOCK
    with pytest.raises(ValueError, match='a package for restore, not install'):
        slot.write(path, 'install', say=lambda line: None)


def test_a_package_whose_actions_are_not_the_differing_blocks_is_refused(tmp_path):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    manifest = json.loads((path / 'manifest.json').read_text())
    manifest['actions'] = manifest['actions'][1:]
    (path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='not exactly the blocks that differ'):
        slot.read(path, 'install')
    manifest = json.loads((package(tmp_path / 'other', STOCK, FIT, ECC) / 'manifest.json').read_text())
    # a slot with a bad block, and a partition that is no slot
    for change in (dict(bad_blocks=1), dict(name='rootfs', mtd=5, nand_offset=TABLE['ubi'][1])):
        manifest['partition'] = dict(PARTITIONS['b'], **change)
        (tmp_path / 'other' / 'manifest.json').write_text(json.dumps(manifest))
        with pytest.raises(ValueError, match='not for a whole kernel slot'):
            slot.read(tmp_path / 'other', 'install')


def test_a_package_for_a_slot_elsewhere_than_the_running_table_is_refused(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    manifest = json.loads((path / 'manifest.json').read_text())
    manifest['partition'] = dict(PARTITIONS['b'], mtd=3, nand_offset=TABLE['kernel_a'][1])     # kernel_b's name on kernel_a's place
    for step in manifest['actions']:
        step['nand_offset'] = TABLE['kernel_a'][1] + step['offset']
    (path / 'manifest.json').write_text(json.dumps(manifest))
    unit_ = controller(STOCK)
    with pytest.raises(ValueError, match='the running kernel has it as mtd4'):
        slot.write(path, 'install', say=lambda line: None)
    assert unit_.writes == []


def test_a_slot_that_differs_outside_the_packages_blocks_is_refused(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    unit_ = controller(with_blocks(STOCK, {40: 0x77}))
    with pytest.raises(ValueError, match='outside the package'):
        slot.write(path, 'install', say=lambda line: None)
    assert unit_.writes == []


def test_a_failed_write_keeps_its_error_and_the_same_package_finishes_it(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    unit_ = controller(STOCK, ecc_for={sha256(FIT): ECC}, fail_at=2 * G.erase)
    with pytest.raises(ValueError, match='program failed'):
        slot.write(path, 'install', say=lambda line: None)
    saved = json.loads(next((stores.store() / 'slots').glob('*/result.json')).read_text())
    assert saved['error'] == 'program failed' and saved['completed'] == [0, G.erase]
    unit_.fail_at = None
    slot.write(path, 'install', say=lambda line: None)
    assert bytes(unit_.mtd[4]) == FIT and unit_.writes[-2:] == [2 * G.erase, (BLOCKS - 1) * G.erase]


@pytest.mark.parametrize('changed, at', [(0, 5), (2, 5), (3, 5), (4, 40 * G.raw_block)], ids=['boot', 'env', 'the other slot', 'the slot'])
def test_a_write_after_which_anything_else_has_changed_is_an_error(tmp_path, controller, monkeypatch, changed, at):
    unit_ = controller(STOCK, ecc_for={sha256(FIT): ECC})
    count = nand_io.ecc_counts

    def counted(label):
        if unit_.reads:                                   # the second count: after the slot's own read-back
            unit_.mtd[changed][at] ^= 1
        return count(label)
    monkeypatch.setattr(slot, 'ecc_counts', counted)
    with pytest.raises(ValueError, match='final bytes differ: kernel_b, or a region that must not change'):
        slot.write(package(tmp_path / 'install', STOCK, FIT, ECC), 'install', say=lambda line: None)
    saved = json.loads(next((stores.store() / 'slots').glob('*/result.json')).read_text())
    assert (saved['complete'], saved['protected_unchanged']) == (changed != 4, changed == 4)


def test_a_slot_that_does_not_read_back_through_ecc_is_an_error(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    controller(STOCK)
    with pytest.raises(ValueError, match='through ECC'):
        slot.write(path, 'install', say=lambda line: None)


def test_a_factory_copys_marginal_cells_inside_the_packages_blocks_do_not_stop_it(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, ECC)
    unit_ = controller(STOCK, ecc_for={sha256(FIT): ECC}, marginal=True)
    result = slot.write(path, 'install', say=lambda line: None)
    assert unit_.raw_reads >= 2 and bytes(unit_.mtd[4]) == FIT and result['complete'] and result['protected_unchanged']


def fit_ecc(table, bootargs):
    """A slot's bytes through ECC that start with a FIT whose tree has `table` and `bootargs`."""
    fit = fdt({'/': {}, '/images': {}, '/images/fdt-1': {'type': b'flat_dt\0', 'data': tree(table, bootargs)}})
    return fit + b'\xff' * (SIZE - len(fit))


@pytest.mark.parametrize('running, image, why', [
    ({k: v for k, v in TABLE.items() if k != 'ubi'}, TABLE, 'no partition named ubi'),
    (TABLE | {'ubi': (5, TABLE['ubi'][1], TABLE['ubi'][2] - G.erase)}, TABLE, 'would boot to another table'),
    (TABLE, TABLE | {'kernel_b': (4, TABLE['kernel_b'][1], SIZE - G.erase)}, 'would boot to another table'),
])
def test_a_fit_whose_tree_disagrees_with_the_running_table_is_refused(tmp_path, controller, running, image, why):
    """The image would attach `ubi` (or boot from kernel_b) where the running kernel has something else."""
    path = package(tmp_path / 'install', STOCK, FIT, fit_ecc(image, 'console=ttymxc0 ubi.mtd=ubi root=ubi0:system'))
    unit_ = controller(STOCK)
    unit_.running_table = running
    with pytest.raises(ValueError, match=why):
        slot.plan(path)
    assert unit_.writes == []


def test_a_fit_whose_tree_agrees_is_planned(tmp_path, controller):
    path = package(tmp_path / 'install', STOCK, FIT, fit_ecc(TABLE, 'console=ttymxc0 ubi.mtd=ubi root=ubi0:system'))
    controller(STOCK)
    assert slot.plan(path)['ready']


# How a write can stop: before the erase (None), torn, erased, after the first page, before the last page
CUTS = [None, 'torn', 'erased', 'first-page', 'last-page']


def cut_block(new, cut):
    """The raw block a write of `new` leaves when it stops at `cut`."""
    return {'torn': b'\x5c' * 100 + b'\xff' * (G.raw_block - 100), 'erased': b'\xff' * G.raw_block,
            'first-page': new[:G.raw_page] + b'\xff' * (G.raw_block - G.raw_page),
            'last-page': new[:G.raw_block - G.raw_page] + b'\xff' * G.raw_page}[cut]


@pytest.mark.parametrize('cut', CUTS)
@pytest.mark.parametrize('block', range(4))
@pytest.mark.parametrize('operation', ['install', 'restore'])
def test_a_slot_write_stopped_at_any_block_and_cut_is_finished_by_the_same_package(tmp_path, controller, operation, block, cut):
    """Every block of an install (the FIT over the stock copy) and of a restore (back), stopped before the erase,
    after it, after the first page, before the last page, or torn; the same package then finishes the slot."""
    before, after = (STOCK, FIT) if operation == 'install' else (FIT, STOCK)
    ecc = ECC if operation == 'install' else b'\x5a' * SIZE
    path = package(tmp_path / operation, before, after, ecc, operation=operation)
    offsets = [step['offset'] for step in json.loads((path / 'manifest.json').read_text())['actions']]
    assert len(offsets) == 4
    unit_ = controller(before, ecc_for={sha256(after): ecc}, fail_at=offsets[block], cut=cut)
    with pytest.raises(ValueError, match='program failed'):
        slot.write(path, operation, say=lambda line: None)
    saved = json.loads(next((stores.store() / 'slots').glob('*/result.json')).read_text())
    assert saved['error'] == 'program failed' and saved['completed'] == offsets[:block]
    left = G.block(bytes(unit_.mtd[4]), offsets[block])
    remaining = offsets[block + (left == G.block(after, offsets[block])):]
    unit_.fail_at = None
    assert [s['offset'] for s in slot.plan(path, operation)['remaining']] == remaining
    written = len(unit_.writes)
    slot.write(path, operation, say=lambda line: None)
    assert bytes(unit_.mtd[4]) == after and unit_.writes[written:] == remaining
