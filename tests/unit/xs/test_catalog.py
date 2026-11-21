# SPDX-License-Identifier: GPL-3.0-only
"""The catalog through the command: add, check, rename, remove, select, list."""
import hashlib
import json
import subprocess

from conftest import XS

from xzii_services import catalog
from xzii_services.util import journal


def xs(*words):
    return subprocess.run(XS + list(words), capture_output=True, text=True)


LEGACY, FIT = b'\x27\x05\x19\x56', b'\xd0\x0d\xfe\xed'


def image(tmp_path, name='a.img', data=LEGACY + b'an image'):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_add_list_select(tmp_path, store):
    assert xs('list').stdout.startswith('no images\nxdj/boot.img: nothing')
    added = xs('image', 'add', 'utility-1', image(tmp_path), '--origin', 'xzii e702c8b', '--check', 'the emulator check at e702c8b')
    assert added.returncode == 0 and 'utility-1: 12 bytes' in added.stdout
    assert (store / 'images' / 'utility-1' / 'boot.img').read_bytes() == LEGACY + b'an image'
    held = json.loads(xs('list', '--json').stdout)
    entry = held['images']['utility-1']
    assert held['selected'] == {} and entry['bytes'] == 12 and entry['origin'] == 'xzii e702c8b'
    assert [check['what'] for check in entry['checks']] == ['the emulator check at e702c8b']
    assert xs('select', 'utility-1').returncode == 0
    assert catalog.selected('xdj/boot.img') == ('utility-1', store / 'images' / 'utility-1' / 'boot.img')
    assert xs('list').stdout.splitlines()[0].startswith('* utility-1  12 bytes')


def test_an_image_with_no_check_is_selected_only_by_saying_so(tmp_path):
    xs('image', 'add', 'raw', image(tmp_path))
    refused = xs('select', 'raw')
    assert refused.returncode == 1 and 'no check recorded' in refused.stderr and catalog.selected('xdj/boot.img') is None
    assert 'UNCHECKED' in xs('list').stdout
    assert xs('select', 'raw', '--unchecked').returncode == 0
    assert journal.tail(1)[0] == journal.tail(1)[0] | {'verb': 'select', 'image': 'raw', 'unchecked': True, 'before': None}
    # a check recorded afterwards makes the next selection an ordinary one
    xs('image', 'add', 'other', image(tmp_path, 'b.img', LEGACY + b'another'))
    assert xs('image', 'check', 'other', 'booted on the emulator').returncode == 0
    assert xs('select', 'other').returncode == 0 and journal.tail(1)[0]['unchecked'] is False and journal.tail(1)[0]['before'] == 'raw'


def test_a_file_changed_since_it_was_added_is_not_selected(tmp_path, store):
    xs('image', 'add', 'one', image(tmp_path), '--check', 'x')
    (store / 'images' / 'one' / 'boot.img').write_bytes(b'tampered')
    refused = xs('select', 'one')
    assert refused.returncode == 1 and 'not the file that was added' in refused.stderr
    (store / 'images' / 'one' / 'boot.img').unlink()
    assert 'no file in the store' in xs('select', 'one').stderr


def test_rename_and_remove(tmp_path, store):
    xs('image', 'add', 'one', image(tmp_path), '--check', 'x')
    xs('image', 'add', 'two', image(tmp_path, 'b.img', LEGACY + b'two'), '--check', 'x')
    xs('select', 'one')
    assert xs('image', 'rename', 'one', 'first').returncode == 0
    assert catalog.selected('xdj/boot.img')[0] == 'first' and not (store / 'images' / 'one').exists()
    assert 'already in the catalog' in xs('image', 'rename', 'two', 'first').stderr
    refused = xs('image', 'remove', 'first')
    assert refused.returncode == 1 and 'is selected' in refused.stderr and (store / 'images' / 'first').exists()
    assert xs('image', 'remove', 'two').returncode == 0
    assert not (store / 'images' / 'two').exists() and list(catalog.read()['images']) == ['first']
    assert 'not in the catalog' in xs('image', 'remove', 'two').stderr


def test_refusals_change_nothing(tmp_path, store):
    xs('image', 'add', 'one', image(tmp_path))
    assert 'already in the catalog' in xs('image', 'add', 'one', image(tmp_path, 'b.img', b'other')).stderr
    assert (store / 'images' / 'one' / 'boot.img').read_bytes() == LEGACY + b'an image'
    assert 'is not a file' in xs('image', 'add', 'two', str(tmp_path / 'missing.img')).stderr
    for name in ('../out', 'Has Space', 'a/b', '.hidden'):
        assert xs('image', 'add', name, image(tmp_path)).returncode == 1
    assert sorted(path.name for path in (store / 'images').iterdir()) == ['one']
    assert xs('select', 'none').returncode == 1


def test_each_kind_of_image_is_selected_for_its_own_loader(tmp_path, store):
    xs('image', 'add', 'known-good', image(tmp_path), '--check', 'x')
    xs('image', 'add', 'trial', image(tmp_path, 'b.itb', FIT + b'a fit'), '--check', 'x')
    xs('image', 'add', 'neither', image(tmp_path, 'c.bin', b'not an image'), '--check', 'x')
    assert xs('select', 'known-good').stdout.startswith('xdj/boot.img: known-good')
    chosen = xs('select', 'trial')
    assert chosen.returncode == 0 and chosen.stdout.startswith('xdj/boot.itb: trial') and 'loader B' in chosen.stdout
    assert catalog.selected('xdj/boot.img')[0] == 'known-good' and catalog.selected('xdj/boot.itb')[0] == 'trial'
    refused = xs('select', 'neither')
    assert refused.returncode == 1 and 'neither a legacy' in refused.stderr
    listed = xs('list').stdout
    assert 'xdj/boot.img: known-good' in listed and 'xdj/boot.itb: trial' in listed
    assert 'is selected' in xs('image', 'remove', 'trial').stderr
    assert journal.tail(1)[0]['verb'] != 'image remove'


def test_the_tftp_tree_is_what_the_server_gives(tmp_path, store):
    xs('image', 'add', 'known-good', image(tmp_path), '--check', 'x')
    xs('image', 'add', 'trial', image(tmp_path, 'b.itb', FIT + b'a fit'), '--check', 'x')
    xs('select', 'known-good')
    xs('select', 'trial')
    out = tmp_path / 'tree'
    done = xs('export-tftp', str(out))
    assert done.returncode == 0 and 'xdj/boot.itb: trial (fit' in done.stdout
    assert (out / 'xdj' / 'boot.img').read_bytes() == LEGACY + b'an image'
    assert (out / 'xdj' / 'boot.itb').read_bytes() == FIT + b'a fit'
    manifest = json.loads((out / 'manifest.json').read_text())
    assert manifest['names']['xdj/boot.img']['image'] == 'known-good' and manifest['names']['xdj/boot.itb']['format'] == 'fit'
    assert manifest['catalog_sha256'] == hashlib.sha256((store / 'catalog.json').read_bytes()).hexdigest()
    assert 'not empty' in xs('export-tftp', str(out)).stderr
    (store / 'images' / 'trial' / 'boot.img').write_bytes(b'tampered')
    assert 'not the file that was added' in xs('export-tftp', str(tmp_path / 'other')).stderr


def test_a_boot_name_can_serve_nothing(tmp_path, store):
    xs('image', 'add', 'trial', image(tmp_path, 'b.itb', FIT + b'a fit'), '--check', 'x')
    xs('select', 'trial')
    cleared = xs('select', '--clear', 'xdj/boot.itb')
    assert cleared.returncode == 0 and 'was trial' in cleared.stdout and catalog.selected('xdj/boot.itb') is None
    assert 'xdj/boot.itb: nothing' in xs('list').stdout
    assert xs('image', 'remove', 'trial').returncode == 0          # no longer selected
    assert 'not a name a boot loader asks for' in xs('select', '--clear', 'xdj/other').stderr
