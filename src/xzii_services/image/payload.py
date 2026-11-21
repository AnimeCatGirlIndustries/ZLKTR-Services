# SPDX-License-Identifier: GPL-3.0-only
"""One admitted Linux payload for TFTP, inspection and kexec, independent of its envelope."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import struct

from . import fdt, uimage
from .fdt import require

# The word a stock 3.0 image's tree marks itself with (stock/carrier.dts). It has a value: a bare word
# would be handed to the stock init as an argument.
STOCK = 'xzii.profile=stock'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def boot_words(text):
    require(isinstance(text, str) and re.fullmatch(r'[a-zA-Z0-9_=/,.:+ -]+', text), 'bootargs must be literal words')
    words = text.split()
    keys = [w.partition('=')[0] for w in words]
    require(len(set(keys)) == len(keys), 'duplicate boot argument')
    require(any(w.startswith('console=') for w in words) and any(w.startswith('rdinit=') for w in words),
            'payload must specify console and rdinit')
    # The kernel passes each bare word (no "=", not a kernel parameter) to init as an argument, and rdinit= or
    # init= discards those before it: a bare word after one is what init is started with (`/bin/sh dev`).
    first = next(i for i, w in enumerate(words) if w.startswith(('rdinit=', 'init=')))
    late = [w for w in words[first + 1:] if '=' not in w]
    require(not late, f'bare words after {words[first].split("=")[0]}= would be passed to init as its arguments: '
                      f'{" ".join(late)}; put them before it')
    return words


@dataclass
class Payload:
    data: bytes
    format: str
    parts: dict
    components: dict
    bootargs: str
    target: str
    profile: str
    image_id: str

    def record(self):
        return dict(kind='linux', format=self.format, target=self.target, profile=self.profile,
                    image_id=self.image_id, bootargs=self.bootargs,
                    bytes=len(self.data), sha256=digest(self.data), components=self.components)


def inspect(data):
    components = {}
    if data[:4] == struct.pack('>I', fdt.MAGIC):
        tree = fdt.Tree(data)
        config = tree.string('/configurations', 'default')
        require('/' not in config, 'invalid FIT configuration')
        config = '/configurations/' + config
        parts = {}
        for role, prop, kind in [('kernel', 'kernel', 'kernel'), ('dtb', 'fdt', 'flat_dt'), ('initrd', 'ramdisk', 'ramdisk')]:
            name = tree.string(config, prop)
            require('/' not in name, 'invalid FIT image name')
            node = '/images/' + name
            require(tree.string(node, 'type') == kind and tree.string(node, 'arch') == 'arm'
                    and tree.string(node, 'compression') == 'none', f'unsupported FIT {role} type/arch/compression')
            if role != 'dtb':
                require(tree.string(node, 'os') == 'linux', f'FIT {role} is not Linux')
            part = tree.get(node, 'data')
            hashes = tree.children(node)
            require(bool(hashes), f'FIT {role} has no hash')
            for child in hashes:
                require(tree.string(child, 'algo') == 'sha256', f'unsupported FIT hash: {child}')
                require(tree.get(child, 'value') == hashlib.sha256(part).digest(), f'FIT {role} hash mismatch')
            parts[role] = part
            load = tree.get(node, 'load')
            require(len(load) == 4, 'FIT needs 32-bit load addresses')
            components[role] = dict(bytes=len(part), sha256=digest(part), offset=tree.props[node, 'data'][0], type=kind, load=struct.unpack('>I', load)[0])
            if role == 'kernel':
                require(tree.get(node, 'entry') == load, 'FIT kernel entry differs from load')
        format_ = 'fit'
    else:
        kernel, dtb, initrd = uimage.parts(data)
        parts = dict(kernel=kernel, dtb=dtb, initrd=initrd)
        components = {name: dict(bytes=len(part), sha256=digest(part)) for name, part in parts.items()}
        format_ = 'legacy'
    kernel = parts['kernel']
    require(len(kernel) >= 48 and struct.unpack_from('<I', kernel, 0x24)[0] == uimage.ZIMAGE_MAGIC, 'expected ARM zImage')
    start, end = struct.unpack_from('<2I', kernel, 0x28)
    require(end - start == len(kernel), 'zImage size mismatch')
    require(parts['initrd'].startswith(b'\x1f\x8b\x08'), 'expected gzip initramfs')
    board = fdt.Tree(parts['dtb'])
    require('pioneerdj,xdj-xz' in board.strings('/', 'compatible'), 'payload is not for XDJ-XZ')
    args = board.string('/chosen', 'bootargs')
    words = boot_words(args)
    target = 'emulator' if any(b'virtio,mmio\0' in board.get(n, p) for n, p in board.props if p == 'compatible') else 'hardware'
    require(('emu' in words) == (target == 'emulator'), 'DTB and bootargs targets differ')
    profile = ('stock' if STOCK in words else 'diagnostic' if 'rdinit=/bin/sh' in words else 'recovery' if 'recovery' in words
               else 'utility' if 'dev' in words else 'release')
    ids = [w.partition('=')[2] for w in words if w.startswith('xzii.image=')]
    require(len(ids) == 1 and re.fullmatch('[0-9a-f]{12,64}', ids[0]), 'payload needs one xzii.image identity')
    return Payload(data, format_, parts, components, args, target, profile, ids[0])


def read(path):
    """Accept a boot file, package directory or its manifest; never trust sidecar claims alone."""
    path = Path(path).resolve()
    if path.is_dir():
        path /= 'manifest.json'
    data = path.read_bytes()
    if data[:4] in (struct.pack('>I', fdt.MAGIC), struct.pack('>I', uimage.MAGIC)):
        return inspect(data), path
    try:
        manifest = json.loads(data)
    except (ValueError, UnicodeError) as error:
        raise fdt.Invalid('not a FIT, legacy image or JSON payload manifest') from error
    require(isinstance(manifest, dict) and {'schema', 'kind', 'image', 'format', 'target', 'profile', 'image_id', 'bootargs'} <= manifest.keys(), 'incomplete payload manifest')
    require(manifest.get('schema') == 1 and manifest.get('kind') == 'linux', 'unsupported payload manifest')
    record = manifest['image']
    require(isinstance(record, dict) and {'file', 'sha256', 'bytes', 'components'} <= record.keys(), 'incomplete manifest image record')
    require(isinstance(record['file'], str), 'manifest image path must be a string')
    image = (path.parent / record['file']).resolve()
    require(image.parent == path.parent, 'manifest image must be inside its package directory')
    payload = inspect(image.read_bytes())
    require(record['sha256'] == digest(payload.data) and record['bytes'] == len(payload.data), 'manifest image hash/size mismatch')
    for key in ('format', 'target', 'profile', 'image_id', 'bootargs'):
        require(manifest[key] == payload.record()[key], f'manifest {key} differs from payload')
    require(record['components'] == payload.components, 'manifest component records differ')
    return payload, image
