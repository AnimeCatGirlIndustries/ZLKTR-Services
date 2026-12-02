# SPDX-License-Identifier: GPL-3.0-only
"""A loader build's contract: read only through its manifest, checked, and compared with an image's tree."""
from conftest import TABLE
import pytest

from xzii_services.image import loader
from xzii_services.util.errors import Refused

MiB = 1 << 20


def test_a_contract_is_read_through_its_manifest(tmp_path, loader_build):
    contract = loader.read(loader_build(tmp_path / 'b1'))
    assert loader.region(contract, 'fit') == (0x18000000, 128 * MiB)
    assert loader.partitions(contract) == {'boot': (0, 0x300000), 'env': (0x400000, MiB),
                                           'kernel_a': (0x500000, 10 * MiB), 'kernel_b': (0xf00000, 10 * MiB)}
    with pytest.raises(Refused, match='not the one the manifest names'):
        loader.read(loader_build(tmp_path / 'b2', named='0' * 64))


@pytest.mark.parametrize('change, why', [
    (lambda c: c.update(schema='xz-uboot.contract/9'), 'a contract of xz-uboot.contract/9'),
    (lambda c: c['boot']['order'].pop(0), 'does not fetch its own boot file'),
    (lambda c: c['memory']['fit'].update(addr=0x60000000), 'fit region is outside its RAM'),
    (lambda c: c['nand'].update(oob=32), 'page sizes do not add up'),
    (lambda c: c['slots']['b'].update(offset=0xf00001), 'not a partition record'),
])
def test_a_contract_that_does_not_hold_together_is_refused(tmp_path, loader_build, contract, change, why):
    change(contract)
    with pytest.raises(Refused, match=why):
        loader.read(loader_build(tmp_path / 'b', contract))


def test_an_image_tree_must_have_the_loaders_partitions_where_it_has_them(contract):
    table = {label: (offset, size) for label, (_, offset, size) in TABLE.items()}
    loader.agrees(contract, table)
    with pytest.raises(Refused, match='the loader has env at 0x400000'):
        loader.agrees(contract, table | {'env': (0x400000, 0x80000)})
    with pytest.raises(Refused, match='no such partition'):
        loader.agrees(contract, {k: v for k, v in table.items() if k != 'kernel_a'})


def test_a_package_resolves_its_contract_in_the_store_by_build_and_hash(published):
    assert loader.of(published)['build_id'] == 'b1'
    with pytest.raises(Refused, match='not published'):
        loader.of(dict(published, build_id='b2'))
    with pytest.raises(Refused, match='another contract'):
        loader.of(dict(published, sha256='0' * 64))
    with pytest.raises(Refused, match='names no loader build'):
        loader.of(None)
