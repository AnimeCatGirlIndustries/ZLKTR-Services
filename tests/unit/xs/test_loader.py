# SPDX-License-Identifier: GPL-3.0-only
"""A loader build's contract: read only through its manifest, checked, and compared with an image's tree."""
import copy
import json

from conftest import TABLE
import pytest

from xzii_services.image import loader
from xzii_services.util.errors import Refused
from xzii_services.util.hashing import sha256

MiB = 1 << 20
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


def build(directory, contract=CONTRACT, named=None):
    directory.mkdir(parents=True, exist_ok=True)
    data = json.dumps(contract).encode()
    (directory / 'contract.json').write_bytes(data)
    (directory / 'manifest.json').write_text(json.dumps({'build_id': contract['build_id'], 'contract': {
        'path': 'contract.json', 'sha256': named or sha256(data)}}))
    return directory


def test_a_contract_is_read_through_its_manifest(tmp_path):
    contract = loader.read(build(tmp_path / 'b1'))
    assert loader.region(contract, 'fit') == (0x18000000, 128 * MiB)
    assert loader.partitions(contract) == {'boot': (0, 0x300000), 'env': (0x400000, MiB),
                                           'kernel_a': (0x500000, 10 * MiB), 'kernel_b': (0xf00000, 10 * MiB)}
    with pytest.raises(Refused, match='not the one the manifest names'):
        loader.read(build(tmp_path / 'b2', named='0' * 64))


@pytest.mark.parametrize('change, why', [
    (lambda c: c.update(schema='xz-uboot.contract/9'), 'a contract of xz-uboot.contract/9'),
    (lambda c: c['boot']['order'].pop(0), 'does not fetch its own boot file'),
    (lambda c: c['memory']['fit'].update(addr=0x60000000), 'fit region is outside its RAM'),
    (lambda c: c['nand'].update(oob=32), 'page sizes do not add up'),
    (lambda c: c['slots']['b'].update(offset=0xf00001), 'not a partition record'),
])
def test_a_contract_that_does_not_hold_together_is_refused(tmp_path, change, why):
    contract = copy.deepcopy(CONTRACT)
    change(contract)
    with pytest.raises(Refused, match=why):
        loader.read(build(tmp_path / 'b', contract))


def test_an_image_tree_must_have_the_loaders_partitions_where_it_has_them():
    table = {label: (offset, size) for label, (_, offset, size) in TABLE.items()}
    loader.agrees(CONTRACT, table)
    with pytest.raises(Refused, match='the loader has env at 0x400000'):
        loader.agrees(CONTRACT, table | {'env': (0x400000, 0x80000)})
    with pytest.raises(Refused, match='no such partition'):
        loader.agrees(CONTRACT, {k: v for k, v in table.items() if k != 'kernel_a'})
