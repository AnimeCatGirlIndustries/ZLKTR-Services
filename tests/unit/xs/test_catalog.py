# SPDX-License-Identifier: MIT
"""The catalog through the command: add, check, rename, remove, select, list."""
import contextlib
import fcntl
import io
import json
import shutil
import subprocess
import threading

from conftest import HUNG_SECONDS, XS, start
import pytest

from zlktr_services import catalog, cli
from zlktr_services.util import journal
from zlktr_services.util.errors import Refused
from zlktr_services.util.hashing import sha256


def xs(*words):
    """In this process: one of its own would ask this machine's boot server what it gives (`xs select` does)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cli.main(list(words))
    return subprocess.CompletedProcess(words, status, out.getvalue(), err.getvalue())


FIT = b'\xd0\x0d\xfe\xed'


def tamper(path, data=b'tampered'):
    """Another file where an image's was: the store's files are read-only, so it is replaced, not written."""
    path.unlink()
    path.write_bytes(data)


def test_add_list_select(fits, store):
    assert xs('list').stdout.startswith('no images\nxdj/boot.itb: nothing')
    image = (fits() / 'boot.itb').read_bytes()
    added = xs('image', 'add', 'utility-1', str(fits() / 'boot.itb'), '--origin', 'zlktr-xz e702c8b', '--check', 'the emulator check at e702c8b')
    assert added.returncode == 0 and f'utility-1: hardware recovery {catalog.payload.inspect(image).image_id}, {len(image)} bytes' in added.stdout
    assert (store / 'images' / 'utility-1' / 'boot.img').read_bytes() == image
    held = json.loads(xs('list', '--json').stdout)
    entry = held['images']['utility-1']
    assert held['selected'] == {} and entry['bytes'] == len(image) and entry['sha256'] == sha256(image) and entry['origin'] == 'zlktr-xz e702c8b'
    assert (entry['target'], entry['profile'], entry['manifest_sha256']) == ('hardware', 'recovery', None)
    assert [check['what'] for check in entry['checks']] == ['the emulator check at e702c8b']
    assert xs('select', 'utility-1').returncode == 0
    assert catalog.selected() == ('utility-1', image)
    assert xs('list').stdout.splitlines()[0].startswith(f'* utility-1  hardware recovery  {len(image)} bytes')


def test_an_image_is_selected_without_a_check(fits):
    xs('image', 'add', 'raw', str(fits() / 'boot.itb'))
    assert xs('select', 'raw').returncode == 0 and catalog.selected()[0] == 'raw'
    assert journal.tail(1)[0] == journal.tail(1)[0] | {'verb': 'select', 'image': 'raw', 'before': None}


def test_every_form_is_admitted_and_a_package_keeps_its_manifest(fits, store):
    package = fits()
    image, manifest = (package / 'boot.itb').read_bytes(), (package / 'manifest.json').read_bytes()
    for name, form in (('file', package / 'boot.itb'), ('directory', package), ('manifest', package / 'manifest.json')):
        assert xs('image', 'add', name, str(form)).returncode == 0
        assert (store / 'images' / name / 'boot.img').read_bytes() == image
    held = catalog.read()['images']
    assert held['file']['manifest_sha256'] is None and not (store / 'images' / 'file' / 'manifest.json').exists()
    for name in ('directory', 'manifest'):
        assert held[name]['manifest_sha256'] == sha256(manifest)
        assert (store / 'images' / name / 'manifest.json').read_bytes() == manifest
    assert held['file']['image_id'] == held['directory']['image_id'] == json.loads(manifest)['image_id']
    # what is stored never changes again
    for file in (store / 'images').glob('*/*'):
        assert file.stat().st_mode & 0o222 == 0


def test_what_inspection_refuses_is_not_added(fits, tmp_path, store):
    """Whatever form it comes in: only the first four bytes of a FIT, a FIT with a changed byte, a manifest that
    says something else than its image."""
    image = (fits() / 'boot.itb').read_bytes()
    (tmp_path / 'magic.itb').write_bytes(FIT + b'just text, no tree')
    (tmp_path / 'other.bin').write_bytes(b'not an image')
    middle = len(image) // 2          # in the kernel: its hash in the FIT no longer holds
    (tmp_path / 'changed.itb').write_bytes(image[:middle] + bytes([image[middle] ^ 1]) + image[middle + 1:])
    (tmp_path / 'longer.itb').write_bytes(image + b'appended')
    lying = shutil.copytree(fits(), tmp_path / 'lying')
    record = json.loads((lying / 'manifest.json').read_text())
    (lying / 'manifest.json').write_text(json.dumps(record | {'target': 'emulator'}))
    for form, why in (('magic.itb', 'FDT'), ('other.bin', 'not a FIT'), ('changed.itb', 'hash mismatch'),
                      ('longer.itb', 'after the end of the FIT'), ('lying', 'differs from payload'),
                      ('lying/manifest.json', 'differs from payload'), ('missing.itb', 'is not a file')):
        refused = xs('image', 'add', 'one', str(tmp_path / form))
        assert refused.returncode == 1 and why in refused.stderr, (form, refused.stderr)
    assert catalog.read()['images'] == {} and not list(store.glob('images/*'))
    assert xs('select', 'one').returncode == 1


def test_a_file_changed_since_it_was_added_is_not_selected(fits, store):
    xs('image', 'add', 'one', str(fits()), '--check', 'x')
    tamper(store / 'images' / 'one' / 'boot.img')
    refused = xs('select', 'one')
    assert refused.returncode == 1 and 'not the file that was added' in refused.stderr
    # nor loaded: refused before anything is asked of the controller
    refused = xs('load', 'one', '--plan')
    assert refused.returncode == 1 and 'not the file that was added' in refused.stderr
    (store / 'images' / 'one' / 'boot.img').unlink()
    assert 'no file in the store' in xs('select', 'one').stderr
    assert catalog.read()['selected'] == {}


def test_an_image_an_older_xs_added_is_inspected_when_it_is_given_out(fits, store):
    """An entry that records no inspection is given out once its bytes pass inspection, and listed as such."""
    xs('image', 'add', 'one', str(fits()))
    held = catalog.read()
    for key in ('target', 'profile', 'image_id', 'manifest_sha256'):
        del held['images']['one'][key]
    (store / 'catalog.json').write_text(json.dumps(held))
    assert xs('select', 'one').returncode == 0
    assert catalog.selected() == ('one', (fits() / 'boot.itb').read_bytes())
    assert xs('list').stdout.splitlines()[0].startswith('* one  not recorded  ')


def test_an_image_that_no_longer_passes_inspection_is_not_given_out(fits, store):
    """The catalog's record matches the file, but the file is not an image inspection admits (one an older xs
    took, or one a later rule refuses): it is neither selected, fetched, exported nor loaded."""
    xs('image', 'add', 'one', str(fits()))
    junk = FIT + b'just text, no tree'
    tamper(store / 'images' / 'one' / 'boot.img', junk)
    held = catalog.read()
    held['images']['one'] |= {'bytes': len(junk), 'sha256': sha256(junk)}
    (store / 'catalog.json').write_text(json.dumps(held))
    for words in (('select', 'one'), ('load', 'one', '--plan')):
        refused = xs(*words)
        assert refused.returncode == 1 and 'one does not pass inspection' in refused.stderr
    with pytest.raises(Refused, match='does not pass inspection'):
        catalog.fetch('one')


def test_rename_and_remove(fits, store):
    xs('image', 'add', 'one', str(fits('a')), '--check', 'x')
    xs('image', 'add', 'two', str(fits('b') / 'boot.itb'), '--check', 'x')
    xs('select', 'one')
    assert xs('image', 'rename', 'one', 'first').returncode == 0
    assert catalog.selected() == ('first', (fits('a') / 'boot.itb').read_bytes()) and not (store / 'images' / 'one').exists()
    assert (store / 'images' / 'first' / 'manifest.json').read_bytes() == (fits('a') / 'manifest.json').read_bytes()
    assert 'already in the catalog' in xs('image', 'rename', 'two', 'first').stderr
    refused = xs('image', 'remove', 'first')
    assert refused.returncode == 1 and 'is selected' in refused.stderr and (store / 'images' / 'first').exists()
    assert xs('image', 'remove', 'two').returncode == 0
    assert not (store / 'images' / 'two').exists() and list(catalog.read()['images']) == ['first']
    assert 'not in the catalog' in xs('image', 'remove', 'two').stderr
    assert sorted(path.name for path in (store / 'images').iterdir()) == ['first']


def test_refusals_change_nothing(fits, store):
    xs('image', 'add', 'one', str(fits('a')))
    assert 'already in the catalog' in xs('image', 'add', 'one', str(fits('b'))).stderr
    assert (store / 'images' / 'one' / 'boot.img').read_bytes() == (fits('a') / 'boot.itb').read_bytes()
    for name in ('../out', 'Has Space', 'a/b', '.hidden', '.incoming'):
        assert xs('image', 'add', name, str(fits('a'))).returncode == 1
    assert sorted(path.name for path in (store / 'images').iterdir()) == ['one']
    assert xs('select', 'none').returncode == 1


def test_what_a_dead_command_left_is_cleared(fits, store):
    """A directory the catalog does not name, under an image's name or where one is made, is a command's that died."""
    for left in ('one', '.incoming', 'two'):
        (store / 'images' / left).mkdir(parents=True)
        (store / 'images' / left / 'boot.img').write_bytes(b'half an image')
    assert xs('image', 'add', 'one', str(fits())).returncode == 0
    assert xs('image', 'rename', 'one', 'two').returncode == 0
    assert sorted(path.name for path in (store / 'images').iterdir()) == ['two']
    assert sorted(path.name for path in (store / 'images' / 'two').iterdir()) == ['boot.img', 'manifest.json']
    assert catalog.fetch('two').data == (fits() / 'boot.itb').read_bytes()


def test_the_tftp_tree_is_what_the_server_gives(fits, tmp_path, store):
    image = (fits() / 'boot.itb').read_bytes()
    xs('image', 'add', 'trial', str(fits()), '--check', 'x')
    xs('select', 'trial')
    out = tmp_path / 'tree'
    done = xs('export-tftp', str(out))
    assert done.returncode == 0 and f'xdj/boot.itb: trial ({len(image)} bytes)' in done.stdout
    assert (out / 'xdj' / 'boot.itb').read_bytes() == image
    manifest = json.loads((out / 'manifest.json').read_text())
    assert manifest['names'] == {'xdj/boot.itb': {'image': 'trial', 'image_id': catalog.payload.inspect(image).image_id,
                                                  'bytes': len(image), 'sha256': sha256(image)}}
    assert manifest['catalog_sha256'] == sha256((store / 'catalog.json').read_bytes())
    assert 'not empty' in xs('export-tftp', str(out)).stderr
    tamper(store / 'images' / 'trial' / 'boot.img')
    assert 'not the file that was added' in xs('export-tftp', str(tmp_path / 'other')).stderr
    assert not (tmp_path / 'other').exists()


def test_a_boot_name_can_serve_nothing(fits, tmp_path, store):
    xs('image', 'add', 'trial', str(fits()), '--check', 'x')
    xs('select', 'trial')
    cleared = xs('select', '--clear', 'xdj/boot.itb')
    assert cleared.returncode == 0 and 'was trial' in cleared.stdout and catalog.selected() is None
    assert 'xdj/boot.itb: nothing' in xs('list').stdout
    assert xs('export-tftp', str(tmp_path / 'tree')).returncode == 0
    assert json.loads((tmp_path / 'tree' / 'manifest.json').read_text())['names'] == {}
    assert xs('image', 'remove', 'trial').returncode == 0          # no longer selected
    assert '--clear takes no image' in xs('select', '--clear', 'xdj/other').stderr
    assert xs('select', '--clear').returncode == 0


def test_a_change_waits_for_a_reader(fits, store):
    """A reader holds the catalog and the file of one moment: a rename waits until it has both."""
    xs('image', 'add', 'one', str(fits()))
    with catalog._lock(fcntl.LOCK_SH):
        renaming = start(XS + ['image', 'rename', 'one', 'two'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with pytest.raises(subprocess.TimeoutExpired):
            renaming.wait(1)
        assert catalog.read()['images'].keys() == {'one'} and (store / 'images' / 'one' / 'boot.img').is_file()
    assert renaming.wait(HUNG_SECONDS) == 0 and catalog.read()['images'].keys() == {'two'}


def test_the_selection_is_read_whole_while_it_is_renamed_and_replaced(fits):
    """Every read gives one image's own bytes, never a missing file or another's, whatever is done meanwhile."""
    images = {name: (fits(name) / 'boot.itb').read_bytes() for name in ('a', 'b')}
    for name in images:
        catalog.add(name, fits(name))
    catalog.select('a')
    stop, failures = threading.Event(), []

    def churn():
        try:
            while not stop.is_set():
                catalog.rename('a', 'a2')
                catalog.select('b')
                catalog.rename('a2', 'a')
                catalog.select('a')
        except Exception as failure:
            failures.append(failure)

    worker = threading.Thread(target=churn)
    worker.start()
    try:
        for _ in range(200):
            name, data = catalog.selected()
            assert data == images[name[0]]
    finally:
        stop.set()
        worker.join()
    assert not failures


def test_fetch_gives_the_bytes_that_were_added_or_refuses(fits, store):
    catalog.add('one', fits())
    assert catalog.fetch('one').data == (fits() / 'boot.itb').read_bytes()
    with pytest.raises(Refused, match='not in the catalog'):
        catalog.fetch('two')
    tamper(store / 'images' / 'one' / 'boot.img', (fits('b') / 'boot.itb').read_bytes())      # a good image, but another
    with pytest.raises(Refused, match='not the file that was added'):
        catalog.fetch('one')


def test_an_images_directory_is_on_the_disk_under_its_name_before_the_catalog_names_it(store, monkeypatch):
    stage, seen = catalog._incoming(), []
    monkeypatch.setattr(catalog.keep, 'names', lambda directory: seen.append((directory, (store / 'images' / 'one').is_dir())))
    catalog._publish(stage, store / 'images' / 'one')
    assert seen == [(store / 'images', True)]
