# SPDX-License-Identifier: GPL-3.0-only
"""A loader build's contract: what the boot loader xz-uboot built does, as xz-uboot states it (contract.json, named
with its SHA-256 in the build's manifest.json). Everything xs needs of the loader is read from here: the boot file it
fetches, the FIT configuration it starts, the memory a FIT is loaded into, the NAND geometry and the boot partition's
layout, and the environment and kernel slots by label."""
import json
from pathlib import Path

from xzii_services.util.errors import Refused, require
from xzii_services.util.hashing import sha256

SCHEMA = 'xz-uboot.contract/1'
REGIONS = ('ram', 'unpack', 'kernel', 'fdt', 'ramdisk', 'scratch', 'fit')


def read(directory):
    """The contract of the loader build in `directory`, checked against its manifest and itself."""
    directory = Path(directory)
    manifest = json.loads((directory / 'manifest.json').read_text())
    named = manifest.get('contract') or {}
    require(named.get('path') == 'contract.json', f'{directory}: the manifest names no contract')
    data = (directory / 'contract.json').read_bytes()
    require(sha256(data) == named.get('sha256'), f'{directory}: contract.json is not the one the manifest names')
    contract = json.loads(data)
    require(contract.get('schema') == SCHEMA, f'{directory}: a contract of {contract.get("schema")}, not {SCHEMA}')
    require(contract.get('build_id') == manifest.get('build_id'), f'{directory}: the contract is of another build')
    check(contract)
    return contract


def check(contract):
    """Refused unless the contract holds what xs reads, consistently."""
    boot, memory, nand, slots = (contract.get(key) or {} for key in ('boot', 'memory', 'nand', 'slots'))
    require(isinstance(boot.get('file'), str) and boot.get('fit_config') and boot.get('ramdisk') in ('required', 'optional'),
            'the contract does not say what the loader fetches and starts')
    require(any(step.get('source') == 'tftp' and step.get('file') == boot['file'] for step in boot.get('order', ())),
            'the contract\'s boot order does not fetch its own boot file')
    for name in REGIONS:
        region = memory.get(name) or {}
        require(isinstance(region.get('addr'), int) and isinstance(region.get('size'), int) and region['size'] > 0,
                f'the contract has no {name} region')
        if name != 'ram':
            require(memory['ram']['addr'] <= region['addr'] and region['addr'] + region['size'] <= memory['ram']['addr'] + memory['ram']['size'],
                    f'the contract\'s {name} region is outside its RAM')
    for key in ('page', 'raw_page', 'erase'):
        require(isinstance(nand.get(key), int) and nand[key] > 0, f'the contract has no NAND {key}')
    require(nand['raw_page'] == nand['page'] + nand.get('oob', -1), 'the contract\'s NAND page sizes do not add up')
    for record in [nand.get('boot'), nand.get('env'), *(slots.get(letter) for letter in ('a', 'b'))]:
        require(isinstance(record, dict) and record.get('label') and record.get('offset', -1) % nand['erase'] == 0
                and record.get('size', 0) % nand['erase'] == 0 and record['size'] > 0, f'not a partition record: {record}')


def tool(directory, relative):
    """The path of a tool the loader build provides (tools/mkimage, scripts/dtc/dtc), checked against its manifest."""
    directory = Path(directory)
    record = json.loads((directory / 'manifest.json').read_text()).get('artifacts', {}).get(relative) or {}
    path = directory / relative
    require(path.is_file() and sha256(path.read_bytes()) == record.get('sha256'), f'{path} is not the {relative} its build names')
    return str(path.resolve())


def partitions(contract):
    """{label: (offset, size)} of the partitions the loader has compiled in: boot, env and both slots."""
    records = [contract['nand']['boot'], contract['nand']['env'], *contract['slots'].values()]
    return {record['label']: (record['offset'], record['size']) for record in records}


def region(contract, name):
    """(addr, size) of a memory region the loader uses."""
    found = contract['memory'][name]
    return found['addr'], found['size']


def agrees(contract, declared):
    """Refused unless an image tree's partitions ({label: (offset, size)}) have the loader's compiled-in ones where the
    loader has them: a loader reads its environment and starts slots at fixed places."""
    for label, place in partitions(contract).items():
        if tuple(declared.get(label, ())) != place:
            raise Refused(f'the loader has {label} at {place[0]:#x}, {place[1]:#x} bytes; the image\'s tree has '
                          + (f'{declared[label][0]:#x}, {declared[label][1]:#x} bytes' if label in declared else 'no such partition'))
