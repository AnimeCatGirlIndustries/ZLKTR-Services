# SPDX-License-Identifier: GPL-3.0-only
"""A device-bound XDJ-XZ loader-B update: one snapshot, one expected raw result.

The producer supplies BCH-encoded firmware pages after validating its ROM image.
This module owns control-page changes, partition bounds and update ordering.
"""
import json
from pathlib import Path
import struct
import tomllib

from .fdt import require
from .nand import (
    BOOT_SIZE,
    COPY_SIZE,
    COPY_STARTS,
    ENV_SIZE,
    ERASE,
    FCB_PAGES,
    PAGE,
    RAW_PAGE,
    check_fcb,
    driver_view,
    physical,
    update_fcb,
)
from .payload import digest

RAW_BLOCK = ERASE // PAGE * RAW_PAGE
RAW_BOOT = BOOT_SIZE // PAGE * RAW_PAGE
FILES = {'before': 'boot-before.raw', 'after': 'boot-after.raw', 'env': 'env-before.raw', 'firmware': 'firmware.raw'}


# Pages of each erase block that carry the factory bad-block marker: Linux and U-Boot read the marker
# byte (physical byte PAGE of the page) and treat the block as bad unless it is 0xFF.
MARKER_PAGES = (0, 1)


def data_pages(view):
    """The data bytes of driver-view raw pages: what a read through ECC gives for them."""
    require(len(view) % RAW_PAGE == 0, 'raw input is not complete pages')
    return b''.join(view[off:off + PAGE] for off in range(0, len(view), RAW_PAGE))


def firmware_pages(raw):
    require(0 < len(raw) <= COPY_SIZE // PAGE * RAW_PAGE and len(raw) % RAW_PAGE == 0, 'firmware exceeds B or has a partial page')
    pages_per_block = ERASE // PAGE
    for page in range(0, len(raw) // RAW_PAGE):
        if page % pages_per_block in MARKER_PAGES:
            require(raw[page * RAW_PAGE + PAGE] == 0xff,
                    f'firmware page {page} has a bad-block marker: its block would be taken as bad')
    view = driver_view(raw)
    data = data_pages(view)
    require(len(data) >= 0x42c, 'firmware has no complete plugin IVT')
    require(data[:0x400] == b'\xff' * 0x400, 'firmware lacks NAND prefix')
    require(struct.unpack_from('<I', data, 0x400)[0] == 0x402000d1 and struct.unpack_from('<I', data, 0x428)[0] == 1, 'firmware lacks plugin IVT')
    second = []
    for off in range(0x42c, min(len(data) - 44, 0x4000), 4):
        tag, entry, _, dcd, boot, own, csf, _ = struct.unpack_from('<8I', data, off)
        if tag != 0x402000d1:
            continue
        start, size, plugin = struct.unpack_from('<3I', data, off + 32)
        if plugin == 0 and own == start + off and boot == own + 32 and entry == 0x17800000 and not dcd and not csf:
            second.append(size)
    require(second == [len(data)], 'firmware second IVT/declared extent differs from raw pages')
    return len(data) // PAGE


def expected(before, firmware):
    require(len(before) == RAW_BOOT, 'snapshot must contain the complete boot partition')
    original = physical(before)
    after = bytearray(original)
    pages = firmware_pages(firmware)
    counts = [check_fcb(original[p * RAW_PAGE:(p + 1) * RAW_PAGE]) for p in FCB_PAGES]
    require(len(set(counts)) == 1 and all(0 < c * PAGE <= COPY_SIZE for c in counts[0]), 'snapshot FCB copies disagree')
    for p in FCB_PAGES:
        off = p * RAW_PAGE
        after[off:off + RAW_PAGE] = update_fcb(original[off:off + RAW_PAGE], counts[0][0], pages)
    start = COPY_STARTS[1] // PAGE * RAW_PAGE
    after[start:start + COPY_SIZE // PAGE * RAW_PAGE] = firmware.ljust(COPY_SIZE // PAGE * RAW_PAGE, b'\xff')
    return driver_view(after)


def actions(before, after):
    # B must be complete and verified before touching shared metadata. Keep FCB
    # copy zero until last; any interrupted single-copy update leaves others.
    offsets = list(range(COPY_STARTS[1], BOOT_SIZE, ERASE)) + [p * PAGE for p in reversed(FCB_PAGES)]
    result = []
    for offset in offsets:
        at = offset // PAGE * RAW_PAGE
        old, new = before[at:at + RAW_BLOCK], after[at:at + RAW_BLOCK]
        if old != new:
            result.append(dict(offset=offset, bytes=ERASE, metadata=offset < COPY_STARTS[0],
                               before_sha256=digest(old), after_sha256=digest(new)))
    return result


def load_spec(path):
    path = Path(path).resolve()
    spec = tomllib.loads(path.read_text())
    require(set(spec) == {'schema', 'format', 'target', 'provenance', 'inputs'}, 'invalid bootloader spec fields')
    require(spec['schema'] == 2 and spec['format'] == 'nand-loader' and spec['target'] in ('hardware', 'emulator'), 'invalid bootloader spec type/target')
    require(isinstance(spec['provenance'], str) and spec['provenance'], 'bootloader provenance is required')
    require(set(spec['inputs']) == {'boot_raw', 'env_raw', 'firmware_raw', 'writer', 'reboot'}, 'bootloader needs snapshots, firmware_raw and both recovery tools')
    inputs, blobs = {}, {}
    for name, entry in spec['inputs'].items():
        require(set(entry) == {'path', 'sha256'}, 'invalid input record')
        source = (path.parent / entry['path']).resolve()
        data = source.read_bytes()
        require(digest(data) == entry['sha256'], f'input hash differs: {name}')
        inputs[name] = dict(path=str(source), bytes=len(data), sha256=digest(data))
        blobs[name] = data
    require(len(blobs['env_raw']) == ENV_SIZE // PAGE * RAW_PAGE, 'environment snapshot length differs')
    after = expected(blobs['boot_raw'], blobs['firmware_raw'])
    record = dict(kind='bootloader', format='nand-loader', target=spec['target'], platform='pioneerdj,xdj-xz',
                  spec=str(path), spec_sha256=digest(path.read_bytes()), provenance=spec['provenance'], inputs=inputs,
                  tools_sha256={name: inputs[name]['sha256'] for name in ('writer', 'reboot')},
                  firmware_pages=firmware_pages(blobs['firmware_raw']), actions=actions(blobs['boot_raw'], after))
    return dict(before=blobs['boot_raw'], after=after, env=blobs['env_raw'], firmware=blobs['firmware_raw']), record


def package(spec, out):
    blobs, record = load_spec(spec)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for name, data in blobs.items():
        (out / FILES[name]).write_bytes(data)
    manifest = dict(schema=1, **record, files={name: dict(file=FILES[name], bytes=len(data), sha256=digest(data)) for name, data in blobs.items()},
                    packager_sha256={p.name: digest(p.read_bytes()) for p in Path(__file__).parent.glob('*.py')})
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    read(out)
    return manifest


def read(path):
    path = Path(path).resolve()
    if path.is_dir():
        path /= 'manifest.json'
    manifest = json.loads(path.read_text())
    require(manifest['schema'] == 1 and manifest['kind'] == 'bootloader' and manifest['format'] == 'nand-loader'
            and manifest['platform'] == 'pioneerdj,xdj-xz' and manifest['target'] in ('hardware', 'emulator'), 'not an XZ loader update')
    require(set(manifest['files']) == set(FILES), 'missing/extra loader files')
    blobs = {}
    for name, record in manifest['files'].items():
        require(record['file'] == FILES[name], 'unexpected loader file path')
        p = path.parent / record['file']
        require(p.resolve().parent == path.parent, 'loader file outside package')
        data = p.read_bytes()
        require(len(data) == record['bytes'] and digest(data) == record['sha256'], f'loader bytes differ: {name}')
        blobs[name] = data
    require(blobs['after'] == expected(blobs['before'], blobs['firmware']), 'loader update modifies protected bytes or disagrees with firmware')
    require(len(blobs['env']) == ENV_SIZE // PAGE * RAW_PAGE, 'invalid environment snapshot')
    require(manifest['actions'] == actions(blobs['before'], blobs['after']), 'loader action list differs')
    require(manifest['firmware_pages'] == firmware_pages(blobs['firmware']), 'loader page count differs')
    require(manifest['tools_sha256'] == {name: manifest['inputs'][name]['sha256'] for name in ('writer', 'reboot')}, 'recovery tool fingerprints differ')
    return blobs, manifest
