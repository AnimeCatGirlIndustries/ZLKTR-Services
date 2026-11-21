# SPDX-License-Identifier: GPL-3.0-only
"""The catalog: the images this machine can give the controller, and which one each boot loader boots.

An image is a directory, `images/NAME/` in the store, holding `boot.img`: the one file a boot loader
fetches, a legacy U-Boot image or a FIT. The catalog is one file, `catalog.json`: an entry for each image
(its length and SHA-256, when it was added and by whom, where it came from, the checks it is recorded to
have passed) and, for each name a boot loader asks the server for, the image selected for it:

  xdj/boot.img   loader A, the stock U-Boot: a legacy image; the known-good image
  xdj/boot.itb   loader B, the modern U-Boot: a FIT; the trial image

`select` puts an image under the name its own header calls for. Adding, removing and renaming an image is
moving a file and editing that file; a selection is one edit. The TFTP server reads the catalog at each
request, so nothing is restarted.

Every change is made under a lock and written by rename, so two commands at once do not lose an edit
and a reader never sees half a file.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time

from xzii_services.util import journal
from xzii_services.util.store import store, who

FILE = 'catalog.json'
IMAGE = 'boot.img'
# The name each kind of image is served under, and the boot loader that asks for it.
BOOT_NAMES = {'legacy': 'xdj/boot.img', 'fit': 'xdj/boot.itb'}
LOADERS = {'xdj/boot.img': 'loader A (stock U-Boot)', 'xdj/boot.itb': 'loader B (modern U-Boot)'}
MAGIC = {b'\x27\x05\x19\x56': 'legacy', b'\xd0\x0d\xfe\xed': 'fit'}
NAME = re.compile(r'[a-z0-9][a-z0-9._-]*')


class Refused(Exception):
    """A change the catalog does not make; the text says why."""


def _check_name(name):
    if not NAME.fullmatch(name) or '..' in name:
        raise Refused(f'an image is named in lower-case letters, digits, dots, hyphens and underscores: {name!r}')


def image_path(name):
    """The file the boot loader is given for an image."""
    _check_name(name)
    return store() / 'images' / name / IMAGE


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as source:
        while block := source.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def read():
    """The catalog as it is now: {'images': {name: entry}, 'selected': {boot name: image name}}."""
    path = store() / FILE
    if not path.is_file():
        return {'images': {}, 'selected': {}}
    return json.loads(path.read_text())


@contextmanager
def _change():
    """The catalog, for one change: read under the lock, written by rename when the block ends without an error."""
    root = store()
    lock = os.open(root / (FILE + '.lock'), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        catalog = read()
        yield catalog
        new = root / (FILE + '.new')
        new.write_text(json.dumps(catalog, indent=2, sort_keys=True) + '\n')
        os.replace(new, root / FILE)
    finally:
        os.close(lock)


def add(name, source, origin=None, checks=()):
    """Take a packaged image into the store under a name. `origin` says where it came from (a commit, a
    build key); each of `checks` is what it is recorded to have passed, in the adder's words."""
    source = Path(source)
    if not source.is_file():
        raise Refused(f'{source} is not a file')
    target = image_path(name)
    with _change() as catalog:
        if name in catalog['images']:
            raise Refused(f'{name} is already in the catalog; remove it or choose another name')
        target.parent.mkdir(parents=True)
        shutil.copyfile(source, target)
        now = time.strftime('%Y-%m-%dT%H:%M:%S%z')
        entry = {'bytes': target.stat().st_size, 'sha256': sha256(target), 'added': now, 'added_by': who(),
                 'origin': origin, 'checks': [{'what': what, 'by': who(), 'at': now} for what in checks]}
        catalog['images'][name] = entry
    journal.record('image add', image=name, sha256=entry['sha256'], bytes=entry['bytes'], origin=origin)
    return entry


def remove(name):
    """Take an image out of the catalog and the store. A selected image is not removed."""
    target = image_path(name)
    with _change() as catalog:
        if name not in catalog['images']:
            raise Refused(f'{name} is not in the catalog')
        if name in catalog['selected'].values():
            raise Refused(f'{name} is selected: select another image first')
        del catalog['images'][name]
        shutil.rmtree(target.parent)
    journal.record('image remove', image=name)


def rename(old, new):
    """Give an image another name; a selection follows it."""
    source, target = image_path(old).parent, image_path(new).parent
    with _change() as catalog:
        if old not in catalog['images']:
            raise Refused(f'{old} is not in the catalog')
        if new in catalog['images']:
            raise Refused(f'{new} is already in the catalog')
        os.rename(source, target)
        catalog['images'][new] = catalog['images'].pop(old)
        for boot, chosen in catalog['selected'].items():
            if chosen == old:
                catalog['selected'][boot] = new
    journal.record('image rename', image=old, to=new)


def problem(name, entry):
    """Why an image must not be given to the controller, or None: its file is the one the catalog recorded."""
    path = image_path(name)
    if not path.is_file():
        return f'{name} has no file in the store'
    if path.stat().st_size != entry['bytes'] or sha256(path) != entry['sha256']:
        return f'{name} is not the file that was added: its length or SHA-256 differs from the catalog'
    return None


def check(name, what):
    """Record that an image passed something, in the recorder's words."""
    with _change() as catalog:
        if name not in catalog['images']:
            raise Refused(f'{name} is not in the catalog')
        catalog['images'][name]['checks'].append({'what': what, 'by': who(), 'at': time.strftime('%Y-%m-%dT%H:%M:%S%z')})
    journal.record('image check', image=name, what=what)


def kind(path):
    """'legacy' or 'fit' by the file's header, whatever it is called; None for anything else."""
    with open(path, 'rb') as file:
        return MAGIC.get(file.read(4))


def select(name, unchecked=False):
    """Make an image the one served under the name its header calls for, from the next request.
    Returns (that boot name, the image selected for it before).

    Refused when the file is not the one that was added, when it is neither a legacy image nor a FIT,
    and when no check is recorded for it unless `unchecked` says to go on, which the journal then shows.
    """
    with _change() as catalog:
        entry = catalog['images'].get(name)
        if entry is None:
            raise Refused(f'{name} is not in the catalog')
        wrong = problem(name, entry)
        if wrong:
            raise Refused(wrong)
        found = kind(image_path(name))
        if found is None:
            raise Refused(f'{name} is neither a legacy U-Boot image nor a FIT: no boot loader asks for it')
        if not entry['checks'] and not unchecked:
            raise Refused(f'{name} has no check recorded: record one (xs image check), or select it with --unchecked')
        boot = BOOT_NAMES[found]
        before = catalog['selected'].get(boot)
        catalog['selected'][boot] = name
    journal.record('select', image=name, boot=boot, sha256=entry['sha256'], before=before, unchecked=bool(unchecked and not entry['checks']))
    return boot, before


def clear(boot):
    """Serve nothing under a boot name from the next request: its loader's fetch then fails at once
    (loader B then boots from its NAND slot). Returns the image selected before, or None."""
    if boot not in LOADERS:
        raise Refused(f'{boot} is not a name a boot loader asks for: {", ".join(LOADERS)}')
    with _change() as catalog:
        before = catalog['selected'].pop(boot, None)
    journal.record('select cleared', boot=boot, before=before)
    return before


def selected(boot):
    """(name, path) of the image selected for a boot name, or None when there is none or its file is gone."""
    catalog = read()
    name = catalog['selected'].get(boot)
    if name is None or name not in catalog['images']:
        return None
    path = image_path(name)
    return (name, path) if path.is_file() else None


def export(directory):
    """Write each boot name's selected image into a new directory, as `xs serve` gives it, with
    manifest.json saying what each file is. Refused when an image's file is not the one that was added."""
    from xzii_services.image import payload, uimage
    directory = Path(directory)
    if directory.exists() and any(directory.iterdir()):
        raise Refused(f'{directory} is not empty')
    held = read()
    names = {}
    for boot in LOADERS:
        name = held['selected'].get(boot)
        if name is None:
            continue
        wrong = problem(name, held['images'][name])
        if wrong:
            raise Refused(wrong)
        data = image_path(name).read_bytes()
        try:
            image_id = payload.inspect(data).image_id
        except (ValueError, uimage.NotAnImage):
            image_id = None          # a stock image names no identity of ours
        target = directory / boot
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        names[boot] = dict(image=name, loader=LOADERS[boot], format=kind(target), image_id=image_id,
                           bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    catalog_file = store() / FILE
    manifest = dict(schema=1, kind='tftp-tree', names=names,
                    catalog_sha256=hashlib.sha256(catalog_file.read_bytes()).hexdigest() if catalog_file.is_file() else None)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    journal.record('export tftp', directory=str(directory), names={boot: entry['image'] for boot, entry in names.items()})
    return manifest
