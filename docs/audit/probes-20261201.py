"""Local audit reproductions. Synthetic files only; no network or controller calls."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import runpy
import struct
import sys
import tempfile

from zlktr_services import catalog, cli
from zlktr_services.delivery import flashroot
from zlktr_services.delivery.tftp import server
from zlktr_services.image import loader, package, payload

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests/unit/xs'))
from test_payload import spec_at

fixtures = runpy.run_path(str(ROOT / 'tests/conftest.py'))
results = {}
with tempfile.TemporaryDirectory(prefix='xs-audit-') as temporary:
    base = Path(temporary)
    os.environ['XS_STORE'] = str(base / 'store')
    fake = base / 'fake.itb'
    fake.write_bytes(catalog.FIT + b'not a FIT')
    with contextlib.redirect_stdout(io.StringIO()):
        results['raw_fake_fit_add_exit'] = cli.main(['image', 'add', 'fake', str(fake)])
        results['raw_fake_fit_select_exit'] = cli.main(['select', 'fake'])
    stored = catalog.image_path('fake')
    stored.write_bytes(b'changed after selection')
    entry = catalog.read()['images']['fake']
    results['catalog_detects_mutation'] = catalog.problem('fake', entry) is not None
    selected = server.selection()(catalog.BOOT)
    results['tftp_resolver_returns_changed_bytes'] = selected.read_bytes() == b'changed after selection'

    invalid = bytearray(24)
    struct.pack_into('<I', invalid, 0, flashroot.UBIFS_MAGIC)
    invalid[20] = flashroot.UBIFS_SB_NODE
    path = base / 'invalid.ubifs'
    path.write_bytes(invalid)
    results['24_byte_nonfilesystem_accepted_as_ubifs'] = len(flashroot.check_image(path)[0]) == 24

    contract = copy.deepcopy(fixtures['CONTRACT'])
    contract['memory']['fdt']['addr'] = contract['memory']['kernel']['addr']
    loader.check(contract)
    results['overlapping_loader_regions_accepted'] = True
    source = base / 'source'
    source.mkdir()
    spec = spec_at(source)
    build = fixtures['make_loader'](base / 'loader', contract)
    out = base / 'packaged'
    record = package.package(spec, out, build=build)
    results['overlapping_components_packaged'] = record['image']['components']['kernel']['load'] == record['image']['components']['dtb']['load']
    results['invalid_gzip_fixture_packaged'] = payload.read(out)[0].parts['initrd'] == b'\x1f\x8b\x08' + bytes(40)

    record['loader']['contract_sha256'] = '0' * 64
    record['inputs']['kernel_release'] = 'not-the-built-release'
    (out / 'manifest.json').write_text(json.dumps(record))
    payload.read(out)
    results['altered_loader_and_release_claims_admitted'] = True

    normal = fixtures['make_loader'](base / 'normal')
    other = package.package(spec, base / 'other', build=normal)
    results['same_identity_despite_changed_load_addresses'] = record['image_id'] == other['image_id']
    results['different_fit_hash_despite_same_identity'] = record['image']['sha256'] != other['image']['sha256']

print(json.dumps(results, indent=2))
