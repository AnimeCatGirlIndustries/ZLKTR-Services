# SPDX-License-Identifier: GPL-3.0-only
"""The canonical spec-driven Linux packager. Consumers provide built files, never source imports."""
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import tomllib

from xzii_services.util.errors import require
from xzii_services.util.hashing import sha256

from . import fdt, loader, payload, words, zimage

# Where each FIT component is loaded: the loader contract's region for it
REGIONS = dict(kernel='kernel', dtb='fdt', initrd='ramdisk')


def load_spec(path, contract):
    path = Path(path).resolve()
    data = tomllib.loads(path.read_text())
    require('bootargs' not in data, "the command line is the input tree's /chosen/bootargs, its one home: remove bootargs from the spec")
    require('format' not in data, 'every package is a FIT: remove format from the spec')
    require(set(data) == {'schema', 'profile', 'target', 'kernel_release', 'inputs', 'provenance'}, 'unknown/missing package spec keys')
    require(data['schema'] == 2 and data['target'] in ('emulator', 'hardware'), 'unsupported package schema/target')
    require(data['profile'] in words.PROFILES, 'unknown profile')
    require(isinstance(data['provenance'], str) and data['provenance'], 'describe input build provenance')
    require(isinstance(data['kernel_release'], str) and re.fullmatch('[A-Za-z0-9_.+-]+', data['kernel_release']), 'invalid kernel release')
    require(set(data['inputs']) - {'initrd'} == {'kernel', 'dtb', 'system_map'}, 'spec needs kernel, dtb and system_map, and an initrd when the tree starts from one')
    artifacts, records = {}, {}
    for name, record in data['inputs'].items():
        require(set(record) == {'path', 'sha256'}, f'invalid input fields: {name}')
        require(re.fullmatch('[0-9a-f]{64}', record['sha256']), f'invalid SHA-256: {name}')
        source = (path.parent / record['path']).resolve()
        require(source.is_file(), f'input missing: {name}: {source}')
        contents = source.read_bytes()
        require(sha256(contents) == record['sha256'], f'input hash differs: {name}')
        artifacts[name] = source
        records[name] = dict(path=str(source), sha256=record['sha256'], bytes=len(contents))
    kernel = artifacts['kernel'].read_bytes()
    require(len(kernel) >= 48 and struct.unpack_from('<I', kernel, 0x24)[0] == 0x016f2818, 'expected ARM zImage')
    start, end = struct.unpack_from('<2I', kernel, 0x28)
    require(end - start == len(kernel), 'zImage length differs; supply standalone image')
    tree = fdt.Tree(artifacts['dtb'].read_bytes())
    require('pioneerdj,xdj-xz' in tree.strings('/', 'compatible'), 'DTB is not for XDJ-XZ')
    emu = any(b'virtio,mmio\0' in tree.get(n, p) for n, p in tree.props if p == 'compatible')
    require(emu == (data['target'] == 'emulator'), 'DTB target disagrees with spec')
    # The command line is the tree's own; the same rules hold for it as for any image.
    bootargs = tree.string('/chosen', 'bootargs')
    line = words.split(bootargs)
    words.tree_line(line)
    require(words.target(line) == data['target'], "the tree's emu word disagrees with the target")
    require(words.profile(line) == data['profile'], f"the tree's line is a {words.profile(line)} image's, not {data['profile']}")
    require(words.initramfs(line) == ('initrd' in artifacts), 'an initrd is given exactly when the tree starts from one (rdinit=)')
    require('initrd' not in artifacts or artifacts['initrd'].read_bytes().startswith(b'\x1f\x8b\x08'), 'expected gzip initramfs')
    require('initrd' in artifacts or contract['boot']['ramdisk'] == 'optional', 'this loader build boots no FIT without an initramfs')
    # Identity covers content AND boot policy; it is computed before inserting itself in the DTB.
    identity = {key: data[key] for key in ('profile', 'target', 'kernel_release')} | {'bootargs': bootargs}
    identity['inputs'] = {key: value['sha256'] for key, value in records.items()}
    image_id = sha256(json.dumps(identity, sort_keys=True).encode())[:12]
    memory = zimage.memory(artifacts['system_map'].read_text())
    require(memory <= loader.region(contract, 'unpack')[1], 'kernel including BSS exceeds its reservation')
    unpacked, bss, _ = zimage.sizes(kernel)
    require(unpacked + bss == memory, 'System.map does not match the zImage memory size')
    args = bootargs + f' {words.IMAGE}=' + image_id
    return artifacts, dict(spec=str(path), spec_sha256=sha256(path.read_bytes()), target=data['target'],
                          profile=data['profile'], image_id=image_id, bootargs=args,
                          kernel_release=data['kernel_release'], provenance=data['provenance'],
                          kernel_memory_bytes=memory, artifacts=records)


def fit_source(target, contract, names):
    """The FIT's source for the components `names` (kernel, dtb and, when the image has one, initrd)."""
    images = []
    for name, kind in [(n, k) for n, k in (('kernel', 'kernel'), ('initrd', 'ramdisk'), ('dtb', 'flat_dt')) if n in names]:
        address = loader.region(contract, REGIONS[name])[0]
        extra = 'os = "linux";' if name != 'dtb' else ''
        if name == 'kernel':
            extra += f' entry = <{address:#x}>;'
        images.append(f'''{name} {{ description = "XZ {target} {name}";
            data = /incbin/("{name}.bin"); type = "{kind}"; arch = "arm";
            compression = "none"; load = <{address:#x}>; {extra}
            hash-1 {{ algo = "sha256"; }}; }};''')
    config, ramdisk = contract['boot']['fit_config'], 'ramdisk = "initrd"; ' if 'initrd' in names else ''
    return '/dts-v1/;\n/ { description = "XDJ-XZ"; #address-cells = <1>; images {\n' + '\n'.join(images) + f'''
    }}; configurations {{ default = "{config}"; {config} {{ kernel = "kernel"; {ramdisk}fdt = "dtb"; }}; }}; }};
'''


def package(spec, out, *, build, fdtput='fdtput', epoch=0):
    """Package `spec` into `out` for the loader build in directory `build`: its contract's memory and FIT configuration,
    its mkimage and dtc."""
    contract = loader.read(build)
    mkimage, dtc = loader.tool(build, 'tools/mkimage'), loader.tool(build, 'scripts/dtc/dtc')
    artifacts, inputs = load_spec(spec, contract)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    tools = {name: str(Path(shutil.which(path) or path).resolve()) for name, path in dict(dtc=dtc, fdtput=fdtput, mkimage=mkimage).items()}
    require(all(Path(path).is_file() for path in tools.values()), 'packaging needs dtc, fdtput and mkimage')
    env = dict(os.environ, SOURCE_DATE_EPOCH=str(epoch), PATH=str(Path(tools['dtc']).parent) + os.pathsep + os.environ.get('PATH', ''))
    with tempfile.TemporaryDirectory(prefix='.package-', dir=out) as temporary:
        stage = Path(temporary)
        names = [name for name in ('kernel', 'dtb', 'initrd') if name in artifacts]
        for name in names:
            contents = artifacts[name].read_bytes()
            require(sha256(contents) == inputs['artifacts'][name]['sha256'], f'input changed: {name}')
            (stage / f'{name}.bin').write_bytes(contents)
        subprocess.run([tools['fdtput'], '-t', 's', str(stage / 'dtb.bin'), '/chosen', 'bootargs', inputs['bootargs']], check=True, capture_output=True)
        (stage / 'boot.its').write_text(fit_source(inputs['target'], contract, names))
        for name in ('boot.itb', 'repeat.itb'):
            subprocess.run([tools['mkimage'], '-f', 'boot.its', name], cwd=stage, env=env, check=True, capture_output=True)
        require((stage / 'boot.itb').read_bytes() == (stage / 'repeat.itb').read_bytes(), 'FIT generation is not reproducible')
        config, (address, room) = contract['boot']['fit_config'], loader.region(contract, 'fit')
        filename, command = 'boot.itb', f'bootm {address:x}#{config}'
        admitted = payload.inspect((stage / filename).read_bytes())
        # Diagnostic uses the utility kernel/root but explicitly selects its shell.
        require(admitted.profile == inputs['profile'], 'profile and payload differ')
        for name, part in admitted.parts.items():
            require(len(part) <= loader.region(contract, REGIONS[name])[1], f'{name} exceeds its load reservation')
        require(len(admitted.data) <= room, 'FIT exceeds load reservation')
        manifest = dict(schema=1, **admitted.record(), inputs=inputs, source_date_epoch=epoch,
                        tools_sha256={name: sha256(Path(path).read_bytes()) for name, path in tools.items()},
                        packager_sha256={p.name: sha256(p.read_bytes()) for p in Path(__file__).parent.glob('*.py')},
                        reproducible=True, boot_command=command,
                        loader=dict(build_id=contract['build_id'], contract_sha256=sha256((Path(build) / 'contract.json').read_bytes())),
                        image=dict(file=filename, bytes=len(admitted.data), sha256=sha256(admitted.data),
                                   load=address, configuration=config,
                                   components=admitted.components))
        (stage / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        files = [filename, 'manifest.json', 'boot.its']
        for name in files:
            (stage / name).replace(out / name)
    return manifest
