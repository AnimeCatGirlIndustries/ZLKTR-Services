# SPDX-License-Identifier: MIT
"""The catalog: the images this machine can give the controller, and which one the boot loader boots.

An image is a directory, `images/NAME/` in the store, holding `boot.img`: the one file the boot loader
fetches, a FIT, and `manifest.json` when it was added as a package. The catalog is one file,
`catalog.json`: an entry for each image (its length and SHA-256, what the FIT says it is, the SHA-256 of
its package's manifest, when it was added and by whom, where it came from, the checks it is recorded to
have passed) and, for the name the boot loader asks the server for, the image selected for it:

  xdj/boot.itb   the modern U-Boot, either loader copy, at every power-on

Only what `payload.read` admits is added, whichever form it is given in (a boot file, a package directory,
its manifest), and the bytes stored are the bytes that were inspected. Whatever takes an image out again
(the TFTP server, `export`, `xs load`) is given it by `fetch` or `selected`, which read the file once,
refuse it unless it is the one that was added, and inspect those bytes again: what was checked is what is
used, and nothing today's inspection refuses is given out, whichever `xs` added it.

`select` puts an image under the boot name: one edit of the catalog. The TFTP server asks at each request,
so nothing is restarted.

A change holds the catalog's lock alone and a read of an image shares it, so a reader has the catalog and
the file of one moment. An image's directory is made whole beside the others and renamed into place
before the catalog names it, and the catalog is written by rename: a command that dies part-way leaves at
most a directory the catalog does not name, which the next `add` or `rename` to that name clears.
"""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import time

from zlktr_services.image import payload
from zlktr_services.util import journal, keep, render
from zlktr_services.util.errors import Refused, require
from zlktr_services.util.hashing import sha256
from zlktr_services.util.store import relative, store, who

FILE = 'catalog.json'
IMAGE = 'boot.img'
MANIFEST = 'manifest.json'
# The name the boot loader asks for, which the selected image is served under
BOOT = 'xdj/boot.itb'
NAME = re.compile(r'[a-z0-9][a-z0-9._-]*')
# Where an image's directory is made before it is renamed into place: no image can have this name
INCOMING = '.incoming'


def _check_name(name):
    if not NAME.fullmatch(name) or '..' in name:
        raise Refused(f'an image is named in lower-case letters, digits, dots, hyphens and underscores: {name!r}')


def image_path(name):
    """The file the boot loader is given for an image."""
    _check_name(name)
    return store() / 'images' / name / IMAGE


def read():
    """The catalog as it is now: {'images': {name: entry}, 'selected': {boot name: image name}}; refused when the file holds
    anything else."""
    path = store() / FILE
    if not path.is_file():
        return {'images': {}, 'selected': {}}
    try:
        held = json.loads(path.read_text())
    except ValueError as failure:
        raise Refused(f'{relative(path)} is not a catalog: {failure}') from failure
    require(isinstance(held, dict) and all(isinstance(held.get(part), dict) for part in ('images', 'selected')), f'{relative(path)} is not a catalog')
    return held


@contextmanager
def _lock(mode):
    """The catalog's lock: fcntl.LOCK_EX for a change, fcntl.LOCK_SH to read the catalog and an image's file together."""
    lock = os.open(store() / (FILE + '.lock'), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(lock, mode)
        yield
    finally:
        os.close(lock)


def _put(path, data):
    """A file of the store, on the disk before anything names it, and read-only: it never changes again."""
    keep.whole(path, data, 0o444)


def _write(catalog):
    """The catalog's file, replaced whole. The caller holds the lock."""
    render.write(store() / FILE, catalog)


def _incoming():
    """An empty directory to make an image's in. The caller holds the lock, so one left there is a dead command's."""
    stage = store() / 'images' / INCOMING
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    return stage


def _publish(stage, directory):
    """Put a finished directory in an image's place. The caller holds the lock and has found the name free in
    the catalog, so a directory already there is a dead command's."""
    if directory.exists():
        shutil.rmtree(directory)
    os.rename(stage, directory)
    keep.names(directory.parent)


def _image(name, entry):
    """The payload of an image, its file read once; refused unless it is the one that was added and passes
    inspection. The caller holds the lock."""
    try:
        data = image_path(name).read_bytes()
    except FileNotFoundError:
        raise Refused(f'{name} has no file in the store') from None
    except OSError as failure:
        raise Refused(f'the file of {name} cannot be read: {failure.strerror}') from failure
    require(len(data) == entry['bytes'] and sha256(data) == entry['sha256'],
            f'{name} is not the file that was added: its length or SHA-256 differs from the catalog')
    try:
        return payload.inspect(data)
    except ValueError as refusal:
        raise Refused(f'{name} does not pass inspection: {refusal}') from refusal


def add(name, source, origin=None, checks=()):
    """Take an image into the store under a name: a boot file, a package directory or its manifest, refused
    unless `payload.read` admits it. `origin` says where it came from (a commit, a build key); each of
    `checks` is what it is recorded to have passed, in the adder's words."""
    directory = image_path(name).parent
    image = payload.read(source)
    with _lock(fcntl.LOCK_EX):
        catalog = read()
        if name in catalog['images']:
            raise Refused(f'{name} is already in the catalog; remove it or choose another name')
        stage = _incoming()
        _put(stage / IMAGE, image.data)
        if image.manifest is not None:
            _put(stage / MANIFEST, image.manifest)
        _publish(stage, directory)
        now = time.strftime('%Y-%m-%dT%H:%M:%S%z')
        entry = {'bytes': len(image.data), 'sha256': sha256(image.data), 'target': image.target, 'profile': image.profile,
                 'image_id': image.image_id, 'manifest_sha256': None if image.manifest is None else sha256(image.manifest),
                 'added': now, 'added_by': who(), 'origin': origin,
                 'checks': [{'what': what, 'by': who(), 'at': now} for what in checks]}
        catalog['images'][name] = entry
        _write(catalog)
    journal.record('image add', image=name, sha256=entry['sha256'], bytes=entry['bytes'], image_id=entry['image_id'], origin=origin)
    return entry


def remove(name):
    """Take an image out of the catalog and the store. A selected image is not removed."""
    directory = image_path(name).parent
    with _lock(fcntl.LOCK_EX):
        catalog = read()
        if name not in catalog['images']:
            raise Refused(f'{name} is not in the catalog')
        if name in catalog['selected'].values():
            raise Refused(f'{name} is selected: select another image first')
        del catalog['images'][name]
        _write(catalog)
        if directory.exists():
            shutil.rmtree(directory)
    journal.record('image remove', image=name)


def rename(old, new):
    """Give an image another name; a selection follows it. The files are linked under the new name before the
    catalog changes and leave the old one after, so the catalog never names a directory that is not there."""
    source, directory = image_path(old).parent, image_path(new).parent
    with _lock(fcntl.LOCK_EX):
        catalog = read()
        if old not in catalog['images']:
            raise Refused(f'{old} is not in the catalog')
        if new in catalog['images']:
            raise Refused(f'{new} is already in the catalog')
        require(source.is_dir(), f'{old} has no file in the store')
        stage = _incoming()
        for file in sorted(source.iterdir()):
            os.link(file, stage / file.name)
        _publish(stage, directory)
        catalog['images'][new] = catalog['images'].pop(old)
        for boot, chosen in catalog['selected'].items():
            if chosen == old:
                catalog['selected'][boot] = new
        _write(catalog)
        shutil.rmtree(source)
    journal.record('image rename', image=old, to=new)


def check(name, what):
    """Record that an image passed something, in the recorder's words."""
    with _lock(fcntl.LOCK_EX):
        catalog = read()
        if name not in catalog['images']:
            raise Refused(f'{name} is not in the catalog')
        catalog['images'][name]['checks'].append({'what': what, 'by': who(), 'at': time.strftime('%Y-%m-%dT%H:%M:%S%z')})
        _write(catalog)
    journal.record('image check', image=name, what=what)


def fetch(name):
    """The payload of an image in the catalog; refused unless its file is the one that was added and passes inspection."""
    with _lock(fcntl.LOCK_SH):
        entry = read()['images'].get(name)
        if entry is None:
            raise Refused(f'{name} is not in the catalog')
        return _image(name, entry)


def select(name):
    """Make an image the one served as BOOT, from the next request. Returns (BOOT, the image selected before).

    Refused when the file is not the one that was added, or does not pass inspection.
    """
    with _lock(fcntl.LOCK_EX):
        catalog = read()
        entry = catalog['images'].get(name)
        if entry is None:
            raise Refused(f'{name} is not in the catalog')
        _image(name, entry)
        before = catalog['selected'].get(BOOT)
        catalog['selected'][BOOT] = name
        _write(catalog)
    journal.record('select', image=name, boot=BOOT, sha256=entry['sha256'], before=before)
    return BOOT, before


def clear():
    """Serve nothing under the boot name from the next request: the loader's fetch then fails at once
    and it boots from its NAND slots. Returns the image selected before, or None."""
    with _lock(fcntl.LOCK_EX):
        catalog = read()
        before = catalog['selected'].pop(BOOT, None)
        _write(catalog)
    journal.record('select cleared', boot=BOOT, before=before)
    return before


def _selected(catalog):
    """(name, entry, payload) of the image `catalog` selects for the boot name, or None when it selects none;
    refused unless its file is the one that was added and passes inspection. The caller holds the lock."""
    name = catalog['selected'].get(BOOT)
    if name is None:
        return None
    entry = catalog['images'].get(name)
    require(entry is not None, f'{name} is selected and not in the catalog')
    return name, entry, _image(name, entry)


def selected():
    """(name, bytes) of the image selected for the boot name, or None when none is; refused unless its file
    is the one that was added and passes inspection."""
    with _lock(fcntl.LOCK_SH):
        chosen = _selected(read())
    return chosen and (chosen[0], chosen[2].data)


def export(directory):
    """Write the selected image into a new directory under the boot name, as `xs serve` gives it, with
    manifest.json saying what it is. Refused when the image's file is not the one that was added, or does not pass
    inspection."""
    directory = Path(directory)
    if directory.exists() and any(directory.iterdir()):
        raise Refused(f'{directory} is not empty')
    with _lock(fcntl.LOCK_SH):
        file = store() / FILE
        written = file.read_bytes() if file.is_file() else None
        chosen = _selected(read())
    names = {}
    if chosen:
        name, entry, image = chosen
        target = directory / BOOT
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(image.data)
        names[BOOT] = dict(image=name, image_id=image.image_id, bytes=entry['bytes'], sha256=entry['sha256'])
    manifest = dict(schema=1, kind='tftp-tree', names=names, catalog_sha256=None if written is None else sha256(written))
    directory.mkdir(parents=True, exist_ok=True)
    render.write(directory / 'manifest.json', manifest)
    journal.record('export tftp', directory=relative(directory), names={boot: entry['image'] for boot, entry in names.items()})
    return manifest
