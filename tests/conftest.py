# SPDX-License-Identifier: GPL-3.0-only
"""pytest's temporary directories go on the PMD volume beside the other caches, not the internal disk: the loader
and slot tests build whole-partition fakes, and pytest keeps its last three runs (about 1 GB each)."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil

import pytest

CACHES = Path('/Volumes/PMD/.cache')
if CACHES.is_dir():
    (CACHES / 'pytest-tmp').mkdir(exist_ok=True)
    os.environ.setdefault('PYTEST_DEBUG_TEMPROOT', str(CACHES / 'pytest-tmp'))


MiB = 1 << 20
# A loader build's contract with loader 4422dbd0's values, as xz-uboot writes it
CONTRACT = {
    'schema': 'xz-uboot.contract/1', 'build_id': 'b1',
    'boot': {'file': 'xdj/boot.itb', 'fit_config': 'conf-xz', 'ramdisk': 'optional',
             'order': [{'source': 'tftp', 'file': 'xdj/boot.itb'}, {'source': 'nand-b', 'partition': 'kernel_b'},
                       {'source': 'nand-a', 'partition': 'kernel_a'}]},
    'memory': {'ram': {'addr': 0x10000000, 'size': 1024 * MiB}, 'unpack': {'addr': 0x10008000, 'size': 0x1ff8000},
               'kernel': {'addr': 0x12000000, 'size': 16 * MiB}, 'fdt': {'addr': 0x13000000, 'size': MiB},
               'ramdisk': {'addr': 0x14000000, 'size': 32 * MiB}, 'scratch': {'addr': 0x16000000, 'size': 0x40000},
               'fit': {'addr': 0x18000000, 'size': 128 * MiB}},
    'nand': {'page': 2048, 'raw_page': 2112, 'oob': 64, 'erase': 0x20000,
             'boot': {'label': 'boot', 'offset': 0, 'size': 0x300000}, 'env': {'label': 'env', 'offset': 0x400000, 'size': MiB}},
    'slots': {'a': {'label': 'kernel_a', 'offset': 0x500000, 'size': 10 * MiB},
              'b': {'label': 'kernel_b', 'offset': 0xf00000, 'size': 10 * MiB}},
}


def make_loader(directory, contract=None, named=None):
    """A loader build directory as xz-uboot lays it out: its contract, its mkimage and dtc (this machine's), each named
    with its hash in its manifest. `named`: the hash the manifest gives the contract, when not its own."""
    directory = Path(directory)
    contract = copy.deepcopy(CONTRACT) if contract is None else contract
    directory.mkdir(parents=True, exist_ok=True)
    data = json.dumps(contract).encode()
    (directory / 'contract.json').write_bytes(data)
    artifacts = {}
    for relative, name in (('tools/mkimage', 'mkimage'), ('scripts/dtc/dtc', 'dtc')):
        found = shutil.which(name)
        if found:
            (directory / relative).parent.mkdir(parents=True, exist_ok=True)
            (directory / relative).symlink_to(found)
            artifacts[relative] = dict(sha256=hashlib.sha256((directory / relative).read_bytes()).hexdigest())
    (directory / 'manifest.json').write_text(json.dumps({'build_id': contract['build_id'], 'artifacts': artifacts, 'contract': {
        'path': 'contract.json', 'sha256': named or hashlib.sha256(data).hexdigest()}}))
    return directory


@pytest.fixture
def loader(tmp_path):
    """A loader build with loader 4422dbd0's contract, for packaging."""
    return make_loader(tmp_path / 'loader-build')


@pytest.fixture
def contract():
    """A loader contract with loader 4422dbd0's values, to change."""
    return copy.deepcopy(CONTRACT)


@pytest.fixture
def loader_build():
    """make_loader, for a test that makes builds of its own."""
    return make_loader
