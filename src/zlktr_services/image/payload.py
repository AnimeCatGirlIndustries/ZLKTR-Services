# SPDX-License-Identifier: MIT
"""One admitted Linux payload for TFTP, inspection and kexec, independent of its envelope."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct

from zlktr_services.util.errors import Refused, require
from zlktr_services.util.hashing import sha256

from . import fdt, words, zimage


@dataclass
class Payload:
    data: bytes
    parts: dict
    components: dict
    bootargs: str
    target: str
    profile: str
    image_id: str
    # the bytes of the package manifest it was read through, when it was
    manifest: bytes = None

    def record(self):
        return dict(kind='linux', target=self.target, profile=self.profile,
                    image_id=self.image_id, bootargs=self.bootargs,
                    bytes=len(self.data), sha256=sha256(self.data), components=self.components)


def inspect(data):
    components = {}
    require(data[:4] == struct.pack('>I', fdt.MAGIC), 'not a FIT')
    tree = fdt.Tree(data)
    require(tree.total == len(data), 'bytes after the end of the FIT')
    config = tree.string('/configurations', 'default')
    require('/' not in config, 'invalid FIT configuration')
    config = '/configurations/' + config
    parts = {}
    for role, prop, kind in [('kernel', 'kernel', 'kernel'), ('dtb', 'fdt', 'flat_dt'), ('initrd', 'ramdisk', 'ramdisk')]:
        if role == 'initrd' and (config, prop) not in tree.props:
            continue                # an image that mounts its root from a device has no initramfs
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
        components[role] = dict(bytes=len(part), sha256=sha256(part), offset=tree.props[node, 'data'][0], type=kind, load=struct.unpack('>I', load)[0])
        if role == 'kernel':
            require(tree.get(node, 'entry') == load, 'FIT kernel entry differs from load')
    kernel = parts['kernel']
    require(len(kernel) >= 48 and struct.unpack_from('<I', kernel, 0x24)[0] == zimage.MAGIC, 'expected ARM zImage')
    start, end = struct.unpack_from('<2I', kernel, 0x28)
    require(end - start == len(kernel), 'zImage size mismatch')
    require('initrd' not in parts or parts['initrd'].startswith(b'\x1f\x8b\x08'), 'expected gzip initramfs')
    board = fdt.Tree(parts['dtb'])
    require('pioneerdj,xdj-xz' in board.strings('/', 'compatible'), 'payload is not for XDJ-XZ')
    args = board.string('/chosen', 'bootargs')
    line = words.split(args)
    target = 'emulator' if any(b'virtio,mmio\0' in board.get(n, p) for n, p in board.props if p == 'compatible') else 'hardware'
    require(words.target(line) == target, 'DTB and bootargs targets differ')
    return Payload(data, parts, components, args, target, words.profile(line), words.identity(line))


def read(path):
    """The payload a boot file, a package directory or its manifest holds; never trust sidecar claims alone.
    Through a manifest, the payload carries the manifest's bytes too."""
    path = Path(path).resolve()
    if path.is_dir():
        path /= 'manifest.json'
    require(path.is_file(), f'{path} is not a file')
    data = path.read_bytes()
    if data[:4] == struct.pack('>I', fdt.MAGIC):
        return inspect(data)
    try:
        manifest = json.loads(data)
    except (ValueError, UnicodeError) as error:
        raise Refused('not a FIT or JSON payload manifest') from error
    require(isinstance(manifest, dict) and {'schema', 'kind', 'image', 'target', 'profile', 'image_id', 'bootargs'} <= manifest.keys(), 'incomplete payload manifest')
    require(manifest.get('schema') == 1 and manifest.get('kind') == 'linux', 'unsupported payload manifest')
    record = manifest['image']
    require(isinstance(record, dict) and {'file', 'sha256', 'bytes', 'components'} <= record.keys(), 'incomplete manifest image record')
    require(isinstance(record['file'], str), 'manifest image path must be a string')
    image = (path.parent / record['file']).resolve()
    require(image.parent == path.parent, 'manifest image must be inside its package directory')
    require(image.is_file(), f'{image} is not a file')
    payload = inspect(image.read_bytes())
    require(record['sha256'] == sha256(payload.data) and record['bytes'] == len(payload.data), 'manifest image hash/size mismatch')
    for key in ('target', 'image_id', 'bootargs'):
        require(manifest[key] == payload.record()[key], f'manifest {key} differs from payload')
    require(record['components'] == payload.components, 'manifest component records differ')
    payload.manifest = data
    return payload
