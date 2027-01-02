# SPDX-License-Identifier: MIT
"""A loader copy from a nand-boot package, against a stand-in recovery controller.

Synthetic raw data for admission and ordering; BCH and the ROM's own reading are covered by the XZ
emulator, not claimed by these byte tests.
"""
from copy import deepcopy
import json
import struct

from conftest import SMALL_TABLE as TABLE
from conftest import WRITER_CONTRACT, G, mtd_answer, tree
import pytest

from zlktr_services.delivery import bootloader as delivery
from zlktr_services.delivery import nand_io
from zlktr_services.image import bootloader
from zlktr_services.util import store as stores
from zlktr_services.util.hashing import sha256

ERASE, PAGE, RAW_PAGE, RAW_BLOCK = G.erase, G.page, G.raw_page, G.raw_block
(A, COPY), (B, _) = G.copies
FCB_BLOCKS = bootloader.fcb_blocks(G)
# How a write can stop: before the erase (None), torn, erased, after the first page, before the last page
CUTS = [None, 'torn', 'erased', 'first-page', 'last-page']


def cut_block(new, cut):
    """The raw block a write of `new` leaves when it stops at `cut`."""
    return {'torn': b'\x5c' * 100 + b'\xff' * (RAW_BLOCK - 100), 'erased': b'\xff' * RAW_BLOCK,
            'first-page': new[:RAW_PAGE] + b'\xff' * (RAW_BLOCK - RAW_PAGE),
            'last-page': new[:RAW_BLOCK - RAW_PAGE] + b'\xff' * RAW_PAGE}[cut]
WRITER, REBOOT = b'synthetic writer bytes', b'synthetic restart bytes'
# The loader build the packages name: the test contract, published by the fixture below
RECORD = {'build_id': 'b1', 'sha256': sha256(json.dumps(WRITER_CONTRACT).encode())}


@pytest.fixture
def contract():
    return deepcopy(WRITER_CONTRACT)


@pytest.fixture(autouse=True)
def loader_store(published):
    assert published == RECORD


def fcb_page(primary, secondary, first=512):
    """A stand-in FCB page: which page copy 1 starts at (1024: redirected to copy 2) and both copies' lengths, with a
    checksum, so a torn page reads as no FCB. What a real FCB holds is the loader build's to check, not xs's."""
    body = struct.pack('<4sIII', b'TFCB', first, primary, secondary)
    return (body + struct.pack('<I', sum(body) & 0xffffffff)).ljust(RAW_PAGE, b'\xff')


def read_fcb(page):
    """(first, primary, secondary) of a stand-in FCB page, or None when it is torn."""
    magic, first, primary, secondary, check = struct.unpack_from('<4sIIII', page)
    return (first, primary, secondary) if magic == b'TFCB' and check == sum(page[:16]) & 0xffffffff else None


def filled(fill):
    """One raw erase block of a byte, its two bad-block marker bytes left good."""
    data = bytearray(bytes([fill]) * RAW_BLOCK)
    for page in bootloader.MARKER_PAGES:
        data[page * RAW_PAGE + PAGE] = 0xff
    return bytes(data)


def boot(copies, pages):
    """A raw boot partition: FCBs giving the copies `pages` each, and {copy: {block number: fill byte}}."""
    data = bytearray(b'\xff' * G.raw(G.sizes['boot']))
    for page in G.fcb_pages:
        data[page * RAW_PAGE:(page + 1) * RAW_PAGE] = fcb_page(*pages)
    for copy, blocks in copies.items():
        for number, fill in blocks.items():
            at = (G.copies[copy - 1][0] + number * ERASE) // PAGE * RAW_PAGE
            data[at:at + RAW_BLOCK] = filled(fill)
    return bytes(data)


def data_pages(raw):
    """What a read through ECC gives for raw pages, in this stand-in: their data bytes."""
    return b''.join(raw[off:off + PAGE] for off in range(0, len(raw), RAW_PAGE))


def raw_at(data, offset, size):
    return data[offset // PAGE * RAW_PAGE:(offset + size) // PAGE * RAW_PAGE]


SLOTS = {'/dev/mtd3ro': b'\xa3', '/dev/mtd4ro': b'\xb4'}
ENV = b'\xee' * (G.sizes['env'] // PAGE * RAW_PAGE)


def redirected(before, pages):
    """The before partition with its four FCBs pointing at copy 2 of `pages` pages."""
    data = bytearray(before)
    for page in G.fcb_pages:
        data[page * RAW_PAGE:(page + 1) * RAW_PAGE] = fcb_page(pages, pages, first=1024)
    return bytes(data)


def package(directory, before, after, copy, operation='install', target='emulator', change=None, redirect=None):
    """A nand-boot package as xzboot writes it, its steps computed from before and after in xzboot's order.
    `change(manifest)` edits the manifest before it is written; `redirect` replaces copy 1's redirect file."""
    directory.mkdir(parents=True, exist_ok=True)
    start = G.copies[copy - 1][0]
    counts = read_fcb(after[:RAW_PAGE])[1:]
    differs = [o for o in range(0, G.sizes['boot'], ERASE) if G.block(before, o) != G.block(after, o)]
    own = [o for o in differs if o >= FCB_BLOCKS[-1] + ERASE]
    control = sorted((o for o in differs if o in FCB_BLOCKS), reverse=True)
    sources = {'after': after}
    if copy == 1:
        sources['redirect'] = redirect or redirected(before, counts[1])
        plan = [(o, 'fcb-redirect', 'redirect') for o in FCBS] + [(o, 'firmware', 'after') for o in own] + [(o, 'fcb', 'after') for o in FCBS]
    else:
        plan = [(o, 'firmware', 'after') for o in own] + [(o, 'fcb', 'after') for o in control]
    held, steps = {}, []
    for offset, kind, source in plan:
        old = held.get(offset, G.block(before, offset))
        new = G.block(sources[source], offset)
        steps.append(dict(offset=offset, bytes=ERASE, kind=kind, source=source, before_sha256=sha256(old), after_sha256=sha256(new)))
        held[offset] = new
    ecc = data_pages(raw_at(after, start, COPY))
    files = {'before': ('boot-before.raw', before), 'after': ('boot-after.raw', after), 'env': ('env-before.raw', ENV), 'ecc': ('copy-ecc.bin', ecc)}
    if copy == 1:
        files['redirect'] = ('boot-redirect.raw', sources['redirect'])
    for name, data in files.values():
        (directory / name).write_bytes(data)
    manifest = dict(schema=3, kind='nand-boot', operation=operation, copy=copy, target=target, platform='pioneerdj,xdj-xz',
                    partition=dict(G.sysfs('boot'), name='boot', mtd=0, nand_offset=0), contract=RECORD, snapshot=dict(boot_sha256=sha256(before), env_sha256=sha256(ENV)),
                    files={k: dict(file=n, bytes=len(d), sha256=sha256(d)) for k, (n, d) in files.items()},
                    ecc=dict(offset=start, bytes=COPY, file='copy-ecc.bin'), steps=steps,
                    firmware_pages=counts[copy - 1], tools_sha256=dict(writer=sha256(WRITER), reboot=sha256(REBOOT)),
                    other_copy=dict(copy=3 - copy, pages=counts[2 - copy], corrected_bits=0, banner=True))
    if change:
        change(manifest)
    (directory / 'manifest.json').write_text(json.dumps(manifest))
    return directory


# The stock loader in copy 1 (three blocks), loader B in copy 2 (two), and a new build of each.
STOCK = boot({1: {0: 0xa0, 1: 0xa1, 2: 0xa2}, 2: {0: 0xb0, 1: 0xb1}}, (192, 128))
NEW_A = boot({1: {0: 0xc0, 1: 0xc1, 2: 0xa2, 3: 0xc3}, 2: {0: 0xb0, 1: 0xb1}}, (256, 128))
NEW_B = boot({1: {0: 0xa0, 1: 0xa1, 2: 0xa2}, 2: {0: 0xd0, 1: 0xb1, 2: 0xd2}}, (192, 192))
FCBS = [3 * ERASE, 2 * ERASE, ERASE, 0]


class Unit:
    """Stands for a recovery controller behind unit.run: mtd0, mtd2 and the kernel slots raw, the block
    writer, RAM scratch. `ecc_wrong`: reads through ECC give other data. `unreadable`: a (start, end) range
    of mtd0 whose reads through ECC count an uncorrectable page. `fail_at`: the writer fails on that staged
    file, `cut`: leaving the block neither what it was nor what it should be."""

    def __init__(self, before, ecc_wrong=False, unreadable=None, fail_at=None, cut=False, env=ENV):
        self.boot, self.env = bytearray(before), env
        self.files, self.writes, self.failures, self.states = {}, [], 0, []
        self.ecc_wrong, self.unreadable, self.fail_at, self.cut = ecc_wrong, unreadable, fail_at, cut

    def run(self, command, data=None, timeout=30, check=True, named=False, fresh=False):
        def say(text):
            return (text + '\n').encode()
        words = command.split()
        if command == 'cat /proc/cmdline':
            return say('console=ttymxc0 recovery rdinit=/init')
        if command == 'cat /proc/device-tree/model':
            return say('Pioneer DJ XDJ-XZ (QEMU xdj-xz)')
        if command.startswith('for f in name'):
            number = command.split('/sys/class/mtd/mtd')[1][0]
            name, size = {'0': ('boot', G.sizes['boot']), '2': ('env', G.sizes['env']),
                          '3': ('kernel_a', G.sizes['kernel_a']), '4': ('kernel_b', G.sizes['kernel_b'])}[number]
            return say('\n'.join([name, 'nand', str(size), str(ERASE), str(PAGE), str(G.raw_page - G.page), '0', '0x400']))
        if command.startswith('awk'):
            return say('tmpfs')
        if command.startswith('df -k'):
            return say('65536')
        if command == '/sbin/mtd-block-write --version':
            return say('mtd-block-write v1')
        if command.startswith('sha256sum /sbin/'):
            return say(sha256({'mtd-block-write': WRITER, 'recovery-reboot': REBOOT}[words[1].rsplit('/', 1)[1]]) + '  x')
        if command.startswith('cat /sys/class/reboot-mode'):
            return say('normal secondary')
        if command.startswith('test -x /sbin/recovery-reboot'):
            return say('available')
        if command.startswith('i=0; while pidof'):
            return say('done')
        if command.startswith('cat /proc/sys/kernel/random/boot_id'):
            return say('boot-1')
        if command == 'cat /sys/class/mtd/mtd0/ecc_failures /sys/class/mtd/mtd0/corrected_bits':
            return say(f'{self.failures} 0')
        if command.startswith('cat /proc/mtd'):
            return mtd_answer(TABLE, ERASE)
        if command.startswith('cat /sys/firmware/fdt'):
            return tree(TABLE)
        if command.startswith('busybox nanddump -n -o'):
            offset, size, device = int(words[words.index('-s') + 1]), int(words[words.index('-l') + 1]), words[-1]
            if device in SLOTS:
                length = G.sizes['kernel_a' if device == '/dev/mtd3ro' else 'kernel_b']
                return SLOTS[device] * G.raw(min(size, max(0, length - offset)))
            return bytes(raw_at(self.boot if device == '/dev/mtd0ro' else self.env, offset, size))
        if command.startswith('busybox nanddump --bb=padbad') and words[-1] != '/dev/mtd0ro':
            device = words[-1]
            if device == '/dev/mtd2ro':
                return data_pages(self.env)
            return SLOTS[device] * G.sizes['kernel_a' if device == '/dev/mtd3ro' else 'kernel_b']
        if command.startswith('busybox nanddump --bb=padbad'):
            offset, size = int(words[words.index('-s') + 1]), int(words[words.index('-l') + 1])
            if self.unreadable and offset < self.unreadable[1] and self.unreadable[0] < offset + size:
                self.failures += 1
            data = data_pages(raw_at(self.boot, offset, size))
            return data[:-1] + b'\0' if self.ecc_wrong else data
        if command.startswith(('rm -rf', 'mkdir', 'chmod')):
            return b''
        if command.startswith('cat > '):
            self.files[words[2]] = data
            return b''
        if command.startswith('sha256sum /tmp/'):
            return say(sha256(self.files[words[1]]) + '  x')
        if command.startswith('/sbin/mtd-block-write'):
            assert words[1] == '/dev/mtd0', 'only the boot partition is ever written'
            offset, name = int(words[2]), words[3]
            at = offset // PAGE * RAW_PAGE
            if name == self.fail_at:
                if self.cut:
                    self.boot[at:at + RAW_BLOCK] = cut_block(self.files[name], self.cut)
                    self.states.append(bytes(self.boot))      # what the ROM finds if the power goes now
                raise ValueError('program failed')
            self.states.append(bytes(self.boot))          # the partition as the ROM would find it while this block is written
            self.writes.append(offset)
            self.boot[at:at + RAW_BLOCK] = self.files[name]
            return b''
        raise AssertionError(f'unexpected command: {command}')


@pytest.fixture
def controller(monkeypatch, store):
    from zlktr_services import unit as unit_module
    from zlktr_services.delivery import kexec

    def make(before, **options):
        made = Unit(before, **options)
        monkeypatch.setattr(unit_module, 'run', made.run)
        monkeypatch.setattr(kexec, 'clean_runtime', lambda: [])
        return made
    return make


def quiet(line):
    pass


def startable(state, before, after):
    """Whether every valid FCB in a partition points at a whole copy, as it was or as it will be. A torn FCB
    fails its checksum and the ROM takes the next."""
    for page in G.fcb_pages:
        fcb = read_fcb(state[page * RAW_PAGE:(page + 1) * RAW_PAGE])
        if fcb is None:
            continue                                    # torn: the ROM takes the next
        for copy in (1 if fcb[0] == 512 else 2,):         # the copy this FCB sends the ROM to
            region = slice(G.copies[copy - 1][0] // PAGE * RAW_PAGE, (G.copies[copy - 1][0] + COPY) // PAGE * RAW_PAGE)
            if state[region] not in (before[region], after[region]):
                return False
    return True


def test_copy_2_is_written_whole_and_read_through_ecc_before_any_fcb(tmp_path, controller):
    path = package(tmp_path / 'b', STOCK, NEW_B, 2)
    unit = controller(STOCK)
    result = delivery.write(path, 'install', say=quiet)
    assert unit.writes == [B, B + 2 * ERASE, *FCBS]
    assert bytes(unit.boot) == NEW_B and result['complete'] and result['protected_unchanged'] and result['env_unchanged']
    assert result['copy'] == 2 and result['completed'] == list(range(6))
    assert all(startable(state, STOCK, NEW_B) for state in unit.states)
    review = delivery.plan(path)
    assert review['installed'] and review['steps'] == [] and set(review['protected']) == {'env', 'kernel_a', 'kernel_b'}
    saved = next((stores.store() / 'bootloader').iterdir())
    assert sorted(p.name for p in saved.iterdir()) == ['boot-after.raw', 'boot-before.raw', 'env-before.raw', 'manifest.json', 'result.json']


def test_what_was_there_is_on_the_disk_before_the_first_erase(tmp_path, controller, kept, monkeypatch):
    path, seen = package(tmp_path / 'b', STOCK, NEW_B, 2), []
    controller(STOCK)
    block = nand_io.write_block
    monkeypatch.setattr(nand_io, 'write_block', lambda *a, **o: (seen.append(kept(next((stores.store() / 'bootloader').iterdir()))), block(*a, **o))[1])
    delivery.write(path, 'install', say=quiet)
    assert {p.name for p in seen[0]} == {'boot-before.raw', 'env-before.raw', 'manifest.json'}


def test_copy_1_is_written_while_every_fcb_points_at_copy_2(tmp_path, controller):
    path = package(tmp_path / 'a', STOCK, NEW_A, 1)
    unit = controller(STOCK)
    result = delivery.write(path, 'install', say=quiet)
    assert unit.writes == [*FCBS, A, A + ERASE, A + 3 * ERASE, *FCBS]
    assert all(startable(state, STOCK, NEW_A) for state in unit.states)
    assert bytes(unit.boot) == NEW_A and result['complete'] and result['copy'] == 1
    assert delivery.plan(path, 'install')['installed']


def test_copy_1_keeps_its_header_when_copy_2_does_not_read(tmp_path, controller):
    path = package(tmp_path / 'a', STOCK, NEW_A, 1)
    unit = controller(STOCK, unreadable=(B, B + 128 * PAGE))
    with pytest.raises(ValueError, match='loader copy 2 does not read through ECC; copy 1 is left as it is'):
        delivery.write(path, 'install', say=quiet)
    assert unit.writes == [] and bytes(unit.boot) == STOCK      # no FCB was redirected to a copy that does not read


@pytest.mark.parametrize('copy, after, written', [(2, NEW_B, [B, B + 2 * ERASE]), (1, NEW_A, [*FCBS, A, A + ERASE, A + 3 * ERASE])])
def test_a_copy_that_does_not_read_through_ecc_gets_no_fcb_pointing_at_it(tmp_path, controller, copy, after, written):
    path = package(tmp_path / 'p', STOCK, after, copy)
    unit = controller(STOCK, ecc_wrong=True)
    with pytest.raises(ValueError, match='no FCB is changed'):
        delivery.write(path, 'install', say=quiet)
    assert unit.writes == written
    held = redirected(STOCK, 128) if copy == 1 else STOCK      # copy 1's FCBs stay pointed at copy 2
    assert all(G.block(bytes(unit.boot), o) == G.block(held, o) for o in FCBS)


@pytest.mark.parametrize('cut', CUTS)
@pytest.mark.parametrize('copy, step', [(1, s) for s in range(11)] + [(2, s) for s in range(6)])
def test_a_write_stopped_at_any_step_and_cut_keeps_its_error_and_the_same_package_finishes_it(tmp_path, controller, copy, step, cut):
    """Every step of both copies' packages (copy 1: redirects 0-3, its blocks 4-6, returns 7-10; copy 2: its blocks,
    then the FCBs), stopped before the erase, after it, after the first page, before the last page, or torn."""
    after = NEW_A if copy == 1 else NEW_B
    path = package(tmp_path / 'p', STOCK, after, copy)
    files, manifest, _ = bootloader.read(path)
    steps = manifest['steps']
    assert len(steps) == (11 if copy == 1 else 6)
    unit = controller(STOCK, fail_at=f'/tmp/xs-loader/step-{step}.raw', cut=cut)
    with pytest.raises(ValueError, match='program failed'):
        delivery.write(path, 'install', say=quiet)
    # where the writer must find the partition: the cut block may already be the step's after, or still its before
    states, offset = bootloader.states(G, files, steps), steps[step]['offset']
    left = G.block(bytes(unit.boot), offset)
    done = step + 1 if left == G.block(states[step + 1], offset) else step
    partial = left not in (G.block(states[step], offset), G.block(states[step + 1], offset))
    saved = json.loads(next((stores.store() / 'bootloader').glob('*/result.json')).read_text())
    assert saved['error'] == 'program failed' and saved['completed'] == list(range(step))
    assert saved['complete'] == (done == len(steps))      # a cut that already left the last block whole
    unit.fail_at = None
    review = delivery.plan(path)
    assert (review['done'], review['partial']) == (done, partial)
    result = delivery.write(path, 'install', say=quiet)
    assert bytes(unit.boot) == after
    assert result['installed'] if done == len(steps) else result['completed'] == list(range(done, len(steps)))
    assert all(startable(state, STOCK, after) for state in unit.states)


def test_a_partition_at_none_of_the_steps_is_refused(tmp_path, controller):
    path = package(tmp_path / 'b', STOCK, NEW_B, 2)
    elsewhere = bytearray(STOCK)
    elsewhere[(A + ERASE) // PAGE * RAW_PAGE] ^= 1                        # one bit of copy 1, which the package never touches
    unit = controller(bytes(elsewhere))
    with pytest.raises(ValueError, match="at none of the package's steps"):
        delivery.write(path, 'install', say=quiet)
    two = bytearray(STOCK)                                                # two of the package's blocks partial at once
    for offset in (B, B + 2 * ERASE):
        two[offset // PAGE * RAW_PAGE] ^= 1
    unit = controller(bytes(two))
    with pytest.raises(ValueError, match="at none of the package's steps"):
        delivery.plan(path)
    assert unit.writes == []


def test_a_fresh_write_needs_the_snapshotted_environment_and_a_finished_one_does_not(tmp_path, controller):
    path = package(tmp_path / 'b', STOCK, NEW_B, 2)
    unit = controller(STOCK, env=b'\x00' + ENV[1:])
    with pytest.raises(ValueError, match='environment differs from the bound snapshot'):
        delivery.write(path, 'install', say=quiet)
    assert unit.writes == []
    controller(NEW_B, env=b'\x00' + ENV[1:])
    assert delivery.plan(path)['installed']
    assert delivery.arm(path)['armed']


def test_arming_needs_the_package_written(tmp_path, controller):
    path = package(tmp_path / 'b', STOCK, NEW_B, 2)
    controller(STOCK)
    with pytest.raises(ValueError, match='must be written and fully verified before arming'):
        delivery.arm(path)


def test_arming_needs_a_restart_it_knows_and_the_tool_for_it(tmp_path, controller, monkeypatch):
    path, unit = package(tmp_path / 'b', STOCK, NEW_B, 2), controller(NEW_B)
    with pytest.raises(ValueError, match='unknown restart mode'):
        delivery.arm(path, mode='another')
    monkeypatch.setattr(delivery.unit, 'run', lambda command, *rest, **named:
                        b'' if command.startswith('test -x /sbin/recovery-reboot') else unit.run(command, *rest, **named))
    with pytest.raises(ValueError, match='named restart tool absent'):
        delivery.arm(path)
    assert unit.files == {}


def test_restore_is_the_same_writer_on_another_package(tmp_path, controller):
    path = package(tmp_path / 'r', NEW_A, STOCK, 1, operation='restore')
    unit = controller(NEW_A)
    delivery.write(path, 'restore', say=quiet)
    assert bytes(unit.boot) == STOCK and unit.writes == [*FCBS, A, A + ERASE, A + 3 * ERASE, *FCBS]
    with pytest.raises(ValueError, match='a package for restore, not install'):
        delivery.write(path, 'install', say=quiet)


def test_a_copy_1_whose_fcbs_keep_their_counts_still_redirects_and_returns_them_all(tmp_path):
    late = boot({1: {0: 0xa0, 1: 0xc1, 2: 0xa2}, 2: {0: 0xb0, 1: 0xb1}}, (192, 128))
    _, manifest, _ = bootloader.read(package(tmp_path / 'a', STOCK, late, 1))
    assert [(step['offset'], step['kind']) for step in manifest['steps']] == \
        [(o, 'fcb-redirect') for o in FCBS] + [(A + ERASE, 'firmware')] + [(o, 'fcb') for o in FCBS]


def test_a_redirect_file_that_differs_outside_the_fcbs_is_refused(tmp_path):
    other = bytearray(redirected(STOCK, 128))
    other[(A + 2 * ERASE) // PAGE * RAW_PAGE] ^= 1
    with pytest.raises(ValueError, match='differs from the before file outside the FCB blocks'):
        bootloader.read(package(tmp_path / 'p', STOCK, NEW_A, 1, redirect=bytes(other)))


def swap(i, j):
    def change(manifest):
        manifest['steps'][i], manifest['steps'][j] = manifest['steps'][j], manifest['steps'][i]
    return change


def drop(i):
    return lambda manifest: manifest['steps'].pop(i)


@pytest.mark.parametrize('copy, after, change, why', [
    (2, NEW_B, swap(1, 2), 'FCB steps come after'),                                  # an FCB before the copy is whole
    (2, NEW_B, swap(2, 5), 'the first FCB block last'),
    (2, NEW_B, drop(0), 'not exactly the blocks that differ'),
    (2, NEW_B, lambda m: m['steps'][0].update(kind='fcb'), 'outside the FCB blocks'),
    (2, NEW_B, lambda m: m['steps'][0].update(before_sha256='0' * 64), 'step hashes differ'),
    (2, NEW_B, lambda m: m.update(firmware_pages=2048), 'does not declare both copies'),
    (2, NEW_B, lambda m: m.update(copy=1), 'a copy 1 package has a redirect file'),
    (2, NEW_B, lambda m: m['partition'].update(bad_blocks=1), 'not for the whole boot partition'),
    (2, NEW_B, lambda m: m['tools_sha256'].pop('reboot'), 'does not bind the recovery tools'),
    (1, NEW_A, drop(0), 'between all four FCBs redirected'),                         # copy 1 written while an FCB points at it
    (1, NEW_A, swap(0, 1), 'descending order'),
    (1, NEW_A, swap(6, 7), 'between all four FCBs redirected'),                      # an FCB returned before copy 1 is whole
    (1, NEW_A, lambda m: m['steps'][0].update(source='after'), 'from the wrong file'),
    (2, NEW_B, lambda m: m['steps'].insert(0, dict(m['steps'][-1], kind='fcb-redirect', source='redirect')), 'FCB steps come after'),                  # copy 2 has no redirect
])
def test_a_package_out_of_order_or_out_of_place_is_refused(tmp_path, copy, after, change, why):
    with pytest.raises(ValueError, match=why):
        bootloader.read(package(tmp_path / 'p', STOCK, after, copy, change=change))


def test_a_package_that_changes_the_other_copy_is_refused(tmp_path):
    both = boot({1: {0: 0xc0, 1: 0xa1, 2: 0xa2}, 2: {0: 0xd0, 1: 0xb1}}, (192, 128))
    with pytest.raises(ValueError, match='outside loader copy 2 and the FCB blocks'):
        bootloader.read(package(tmp_path / 'p', STOCK, both, 2))
    with pytest.raises(ValueError, match='outside loader copy 1 and the FCB blocks'):
        bootloader.read(package(tmp_path / 'q', STOCK, both, 1))


def test_a_block_with_a_bad_block_marker_is_refused(tmp_path):
    marked = bytearray(NEW_B)
    marked[B // PAGE * RAW_PAGE + PAGE] = 0
    with pytest.raises(ValueError, match='bad-block marker'):
        bootloader.read(package(tmp_path / 'p', STOCK, bytes(marked), 2))


def test_a_capture_whose_two_reads_of_the_boot_partition_differ_is_refused_and_keeps_nothing(tmp_path, controller, monkeypatch):
    from zlktr_services import unit as unit_module
    unit = controller(STOCK)
    answer, reads = unit.run, []

    def run(command, *rest, **options):
        data = answer(command, *rest, **options)
        if command.startswith('busybox nanddump -n -o') and command.split()[-1] == '/dev/mtd0ro':
            reads.append(command)
            if len(reads) == 2:
                return bytes([data[0] ^ 1]) + data[1:]
        return data

    monkeypatch.setattr(unit_module, 'run', run)
    with pytest.raises(ValueError, match='repeated reads of boot differ'):
        delivery.capture(tmp_path / 'capture')
    assert not (tmp_path / 'capture').exists()


def test_a_capture_is_not_made_over_another_or_of_partitions_that_disagree(tmp_path, controller, monkeypatch):
    unit = controller(STOCK)
    (tmp_path / 'there').mkdir()
    with pytest.raises(ValueError, match='capture directory already exists'):
        delivery.capture(tmp_path / 'there')

    def run(command, *rest, **named):
        data = unit.run(command, *rest, **named)
        if not command.startswith('for f in name') or not data.startswith(b'kernel_b'):
            return data
        lines = data.decode().splitlines()
        return '\n'.join([*lines[:3], str(2 * ERASE), *lines[4:]]).encode()
    monkeypatch.setattr(delivery.unit, 'run', run)
    with pytest.raises(ValueError, match="the partitions disagree about the NAND's geometry"):
        delivery.capture(tmp_path / 'capture')
    assert not (tmp_path / 'capture').exists()


def test_a_capture_holds_both_kernel_slots_as_well(tmp_path, controller):
    controller(STOCK)
    record = delivery.capture(tmp_path / 'capture')
    names = sorted(p.name for p in (tmp_path / 'capture').iterdir())
    assert names == ['boot.raw', 'capture.json', 'env.raw', 'kernel_a.raw', 'kernel_b.raw']
    assert set(record['geometry']) == {'boot', 'env', 'kernel_a', 'kernel_b'}
    assert record['kernel_b_sha256'] == sha256((tmp_path / 'capture' / 'kernel_b.raw').read_bytes())


def test_a_loader_that_fetches_another_boot_file_is_refused(tmp_path, controller, published, loader_build, contract):
    contract['build_id'] = 'b9'
    contract['boot']['file'] = contract['boot']['order'][0]['file'] = 'xdj/other.itb'
    built = loader_build(stores.build() / 'loader' / 'b9', contract)
    record = {'build_id': 'b9', 'sha256': json.loads((built / 'manifest.json').read_text())['contract']['sha256']}
    path = package(tmp_path / 'b', STOCK, NEW_B, 2, change=lambda m: m.update(contract=record))
    controller(STOCK)
    with pytest.raises(ValueError, match='this loader fetches xdj/other.itb; xs serves xdj/boot.itb'):
        delivery.plan(path)


def test_a_controller_that_changes_during_the_write_stops_it_at_a_step_boundary_and_says_why(tmp_path, controller, monkeypatch):
    path = package(tmp_path / 'a', STOCK, NEW_A, 1)
    unit = controller(STOCK)
    monkeypatch.setattr(delivery.kexec, 'clean_runtime', lambda: ['storage mounted at /mnt'] if len(unit.writes) >= 4 else [])
    with pytest.raises(ValueError, match='stopped before step 4, the controller is no longer as the write needs it: storage mounted at /mnt'):
        delivery.write(path, 'install', say=quiet)
    assert len(unit.writes) == 4 and all(startable(state, STOCK, NEW_A) for state in unit.states)
    monkeypatch.setattr(delivery.kexec, 'clean_runtime', lambda: [])
    assert delivery.write(path, 'install', say=quiet)['complete']         # the same package finishes it


def test_a_running_release_is_refused_with_nothing_written(tmp_path, controller, monkeypatch):
    unit = controller(STOCK)
    monkeypatch.setattr(delivery.remote, 'words', lambda: 'console=ttymxc0 dev ubi.mtd=ubi root=ubi0:system init=/sbin/supervisor'.split())
    with pytest.raises(ValueError, match='writing a loader requires the recovery image'):
        delivery.write(package(tmp_path / 'a', STOCK, NEW_A, 1), 'install', say=quiet)
    assert unit.writes == [] and unit.files == {}


@pytest.mark.parametrize('asked, answer, why', [
    ('cat /proc/device-tree/model', 'Pioneer DJ XDJ-XZ', 'the package is for emulator, the controller is hardware'),
    ('cat /proc/device-tree/model', 'another board', 'the controller is not an XDJ-XZ: its tree says another board'),
    ('/sbin/mtd-block-write --version', 'mtd-block-write v0', 'the bounded raw MTD writer is required'),
    ('i=0; while pidof', 'running', 'is still running on the controller'),
    ('sha256sum /sbin/mtd-block-write', '0' * 64 + '  x', 'mtd-block-write differs from qualified input'),
    ('sha256sum /sbin/recovery-reboot', '0' * 64 + '  x', 'recovery-reboot differs from qualified input'),
    ('cat /sys/class/reboot-mode', 'normal', 'secondary reboot mode unavailable'),
    ('awk', 'ext4', '/tmp on the controller is not RAM'),
    ('df -k', '2047', '/tmp on the controller has 2047 kB free, 2048 kB are needed')])
def test_a_recovery_that_is_not_as_the_write_needs_it_is_refused_with_nothing_written(tmp_path, controller, monkeypatch, asked, answer, why):
    unit = controller(STOCK)
    run = unit.run
    monkeypatch.setattr(delivery.unit, 'run', lambda command, *rest, **named: (answer + '\n').encode() if command.startswith(asked) else run(command, *rest, **named))
    with pytest.raises(ValueError, match=why):
        delivery.write(package(tmp_path / 'a', STOCK, NEW_A, 1), 'install', say=quiet)
    assert unit.writes == [] and unit.files == {}


def test_a_loader_is_not_written_on_a_controller_that_is_not_clean(tmp_path, controller, monkeypatch):
    unit = controller(STOCK)
    monkeypatch.setattr(delivery.kexec, 'clean_runtime', lambda: ['storage mounted at /mnt'])
    with pytest.raises(ValueError, match='^storage mounted at /mnt$'):
        delivery.write(package(tmp_path / 'a', STOCK, NEW_A, 1), 'install', say=quiet)
    assert unit.writes == [] and unit.files == {}


@pytest.mark.parametrize('asked, answer, why', [
    ('busybox nanddump -n -o', lambda data: bytes([data[0] ^ 1]) + data[1:], 'environment changed during the write'),
    ('cat /proc/sys/kernel/random/boot_id', lambda data: b'boot-2', 'controller restarted during the write')])
def test_another_environment_or_a_restart_during_the_write_stops_it_before_the_next_step(tmp_path, controller, monkeypatch, asked, answer, why):
    unit = controller(STOCK)
    run = unit.run

    def changed(command, *rest, **named):
        data = run(command, *rest, **named)
        about = command.startswith(asked) and (asked.startswith('cat') or command.endswith('/dev/mtd2ro'))
        return answer(data) if about and len(unit.writes) >= 4 else data
    monkeypatch.setattr(delivery.unit, 'run', changed)
    with pytest.raises(ValueError, match=why):
        delivery.write(package(tmp_path / 'a', STOCK, NEW_A, 1), 'install', say=quiet)
    assert len(unit.writes) == 4 and all(startable(state, STOCK, NEW_A) for state in unit.states)


def test_a_package_for_a_boot_partition_elsewhere_than_the_running_table_is_refused(tmp_path, controller):
    unit = controller(STOCK)
    with pytest.raises(ValueError, match='the package is for boot as mtd1.* the running kernel has it as mtd0'):
        delivery.write(package(tmp_path / 'a', STOCK, NEW_A, 1, change=lambda m: m['partition'].update(mtd=1)), 'install', say=quiet)
    assert unit.writes == []


def test_a_finished_copy_whose_parity_is_wrong_is_not_called_installed(tmp_path, controller):
    controller(NEW_B, ecc_wrong=True)
    with pytest.raises(ValueError, match='loader copy 2 matches raw but does not read back through ECC as the package says'):
        delivery.plan(package(tmp_path / 'b', STOCK, NEW_B, 2))


def test_a_short_raw_read_is_refused(tmp_path, controller, monkeypatch):
    unit = controller(STOCK)
    monkeypatch.setattr(delivery.unit, 'run', lambda command, *rest, **named:
                        unit.run(command, *rest, **named)[:-1 if command.startswith('busybox nanddump -n -o') else None])
    with pytest.raises(ValueError, match='short raw NAND read'):
        delivery.write(package(tmp_path / 'b', STOCK, NEW_B, 2), 'install', say=quiet)
    assert unit.writes == []


def test_an_other_copy_that_reads_short_through_ecc_keeps_copy_1(tmp_path, controller, monkeypatch):
    unit = controller(STOCK)
    monkeypatch.setattr(delivery, 'ecc', lambda label, size, offset=0: nand_io.ecc(label, size, offset)[:-1])
    with pytest.raises(ValueError, match='loader copy 2 does not read through ECC; copy 1 is left as it is'):
        delivery.write(package(tmp_path / 'a', STOCK, NEW_A, 1), 'install', say=quiet)
    assert unit.writes == []


def test_a_boot_partition_that_changes_between_the_plan_and_the_write_is_not_written(tmp_path, controller, monkeypatch):
    unit = controller(STOCK)
    directory = delivery.run_directory

    def changed(kind):                                    # the first thing after the plan
        unit.boot[-1] ^= 1
        return directory(kind)
    monkeypatch.setattr(delivery, 'run_directory', changed)
    with pytest.raises(ValueError, match='NAND changed after preflight'):
        delivery.write(package(tmp_path / 'a', STOCK, NEW_A, 1), 'install', say=quiet)
    assert unit.writes == [] and unit.files == {}


@pytest.mark.parametrize('what, why', [
    ('a bad block', r'mtd0 \(boot\) has bad blocks'),
    ('a block elsewhere', "at none of the package's steps"),
    ('an earlier step', 'the boot partition is not at step 4'),
    ('the next step\'s block', 'the boot partition is not at step 4'),
    ('the next step\'s block, resumed', 'the boot partition is not at step 4')])
def test_a_boot_partition_that_is_not_where_the_last_step_left_it_stops_the_write(tmp_path, controller, monkeypatch, what, why):
    unit, writes = controller(STOCK), []
    entry = package(tmp_path / 'a', STOCK, NEW_A, 1)
    steps = json.loads((entry / 'manifest.json').read_text())['steps']
    if what.endswith('resumed'):                          # the run itself begins at a block cut off: only that one may be
        unit.boot[steps[0]['offset'] // PAGE * RAW_PAGE] ^= 1
        assert delivery.plan(entry)['partial']

    def run(command, *rest, **named):
        if len(unit.writes) == 4 and not writes:          # once, after the fourth step and its read-back
            if command.startswith('for f in name') and what == 'a bad block':
                lines = unit.run(command, *rest, **named).decode().splitlines()
                return '\n'.join([*lines[:6], '1', lines[7]]).encode()
            if command.startswith('for f in name'):
                writes.append(what)
                if what == 'an earlier step':
                    unit.boot[:] = unit.states[2]
                elif what.startswith('the next'):          # as a write of it that was cut off leaves it, and this run made none
                    unit.boot[steps[4]['offset'] // PAGE * RAW_PAGE] ^= 1
                else:
                    unit.boot[-1] ^= 1
        return unit.run(command, *rest, **named)
    monkeypatch.setattr(delivery.unit, 'run', run)
    with pytest.raises(ValueError, match=why):
        delivery.write(entry, 'install', say=quiet)
    assert len(unit.writes) == 4


def test_a_first_block_changed_after_the_save_stops_the_write(tmp_path, controller, monkeypatch):
    """It was whole in the plan, so it is not this package's own cut write."""
    unit, entry = controller(STOCK), package(tmp_path / 'a', STOCK, NEW_A, 1)
    first = json.loads((entry / 'manifest.json').read_text())['steps'][0]['offset']
    stage = delivery.remote.stage

    def changed(*args, **options):
        unit.boot[first // PAGE * RAW_PAGE] ^= 1
        return stage(*args, **options)
    monkeypatch.setattr(delivery.remote, 'stage', changed)
    with pytest.raises(ValueError, match='the boot partition is not at step 0'):
        delivery.write(entry, 'install', say=quiet)
    assert unit.writes == []


def test_a_block_that_does_not_read_back_as_written_stops_the_write(tmp_path, controller, monkeypatch):
    unit = controller(STOCK)

    def run(command, *rest, **named):
        data = unit.run(command, *rest, **named)
        if command.startswith('/sbin/mtd-block-write /dev') and len(unit.writes) == 2:
            unit.boot[unit.writes[-1] // PAGE * RAW_PAGE + 7] ^= 1       # the writer says nothing is wrong
        return data
    monkeypatch.setattr(delivery.unit, 'run', run)
    with pytest.raises(ValueError, match=f'raw read-back differs at {FCBS[1]:#x}'):
        delivery.write(package(tmp_path / 'a', STOCK, NEW_A, 1), 'install', say=quiet)
    assert unit.writes == FCBS[:2]


def test_a_finished_copy_is_read_through_ecc_once_more(tmp_path, controller, monkeypatch):
    unit = controller(STOCK)

    def run(command, *rest, **named):
        unit.ecc_wrong = len(unit.writes) == 6            # the last FCB is written: only the finished copy's read is left
        return unit.run(command, *rest, **named)
    monkeypatch.setattr(delivery.unit, 'run', run)
    with pytest.raises(ValueError, match='loader copy 2 does not read back through ECC as the package says$'):
        delivery.write(package(tmp_path / 'b', STOCK, NEW_B, 2), 'install', say=quiet)
    assert len(unit.writes) == 6


@pytest.mark.parametrize('changed', ['env', '/dev/mtd3ro', '/dev/mtd4ro', 'boot'])
def test_a_loader_write_after_which_anything_else_has_changed_is_an_error(tmp_path, controller, monkeypatch, changed):
    unit = controller(STOCK)

    def done():                                           # after the last block, before the final read-back
        if not unit.writes:
            return
        if changed == 'env':
            unit.env = bytes([ENV[0] ^ 1]) + ENV[1:]
        elif changed == 'boot':
            unit.boot[-1] ^= 1
        else:
            monkeypatch.setitem(SLOTS, changed, b'\x00')
    monkeypatch.setattr(delivery, 'writer_done', done)
    with pytest.raises(ValueError, match='final NAND bytes differ: the boot partition, or a region that must not change'):
        delivery.write(package(tmp_path / 'a', STOCK, NEW_A, 1), 'install', say=quiet)
    saved = json.loads(next((stores.store() / 'bootloader').glob('*/result.json')).read_text())
    assert (saved['complete'], saved['protected_unchanged']) == (changed != 'boot', changed == 'boot')
