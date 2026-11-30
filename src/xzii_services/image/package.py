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

from . import fdt, loader, payload, zimage

# Where each FIT component is loaded: the loader contract's region for it
REGIONS = dict(kernel='kernel', dtb='fdt', initrd='ramdisk')
# TEMPORARY: what xs packages for when it is given no loader build (--loader). It is loader 4422dbd0's contract as xs
# stated it before contracts existed. Removed, with the --mkimage and --dtc flags, by this project's session once
# xz-uboot's session reports that xzboot/fit.py passes --loader.
CURRENT = dict(boot=dict(fit_config='conf-xz'), memory=dict(
    unpack=dict(addr=0x10008000, size=0x1ff8000), kernel=dict(addr=0x12000000, size=0x1000000),
    fdt=dict(addr=0x13000000, size=0x100000), ramdisk=dict(addr=0x14000000, size=0x2000000),
    fit=dict(addr=0x18000000, size=0x8000000)))


def kernel_memory_size(path, limit):
    """From the kernel's first byte to _end, no more than `limit` (the loader's unpack region). The first byte is the lower of _text and _stext: _text on
    the modern kernels, _stext on the stock 3.0 one, whose _text follows its init sections."""
    symbols = {}
    for line in Path(path).read_text().splitlines():
        words = line.split()
        if len(words) == 3 and words[2] in ('_text', '_stext', '_end'):
            require(words[2] not in symbols, 'duplicate kernel boundary symbol')
            symbols[words[2]] = int(words[0], 16)
    require(set(symbols) == {'_text', '_stext', '_end'}, 'System.map lacks _text/_stext/_end')
    size = symbols['_end'] - min(symbols['_text'], symbols['_stext'])
    require(0 < size <= limit, 'kernel including BSS exceeds its reservation')
    return size


def load_spec(path, contract=CURRENT):
    path = Path(path).resolve()
    data = tomllib.loads(path.read_text())
    require('bootargs' not in data, "the command line is the input tree's /chosen/bootargs, its one home: remove bootargs from the spec")
    require('format' not in data, 'every package is a FIT: remove format from the spec')
    require(set(data) == {'schema', 'profile', 'target', 'kernel_release', 'inputs', 'provenance'}, 'unknown/missing package spec keys')
    require(data['schema'] == 2 and data['target'] in ('emulator', 'hardware'), 'unsupported package schema/target')
    require(data['profile'] in ('recovery', 'utility', 'release', 'diagnostic', 'stock'), 'unknown profile')
    require(isinstance(data['provenance'], str) and data['provenance'], 'describe input build provenance')
    require(isinstance(data['kernel_release'], str) and re.fullmatch('[A-Za-z0-9_.+-]+', data['kernel_release']), 'invalid kernel release')
    require(set(data['inputs']) == {'kernel', 'dtb', 'initrd', 'system_map'}, 'spec needs kernel, dtb, initrd and system_map')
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
    words = payload.boot_words(bootargs)
    require(not any(w.startswith(('xzii.image=', 'xzii.source=')) for w in words), 'identity and delivery source are assigned by packaging/delivery, not the tree')
    require(('emu' in words) == (data['target'] == 'emulator'), "the tree's emu word disagrees with the target")
    require(('recovery' in words) == (data['profile'] == 'recovery'), "the tree's recovery word disagrees with the profile")
    require(('dev' in words) == (data['profile'] in ('utility', 'diagnostic')), "the tree's dev word disagrees with the profile")
    require(('rdinit=/bin/sh' in words) == (data['profile'] == 'diagnostic'), 'the diagnostic profile needs a tree with rdinit=/bin/sh')
    require((payload.STOCK in words) == (data['profile'] == 'stock'), f"the tree's {payload.STOCK} word disagrees with the profile")
    if data['profile'] != 'diagnostic':
        require('rdinit=/init' in words, 'normal profiles need a tree with rdinit=/init')
    require(artifacts['initrd'].read_bytes().startswith(b'\x1f\x8b\x08'), 'expected gzip initramfs')
    # Identity covers content AND boot policy; it is computed before inserting itself in the DTB.
    identity = {key: data[key] for key in ('profile', 'target', 'kernel_release')} | {'bootargs': bootargs}
    identity['inputs'] = {key: value['sha256'] for key, value in records.items()}
    image_id = sha256(json.dumps(identity, sort_keys=True).encode())[:12]
    memory = kernel_memory_size(artifacts['system_map'], loader.region(contract, 'unpack')[1])
    unpacked, bss, _ = zimage.sizes(kernel)
    require(unpacked + bss == memory, 'System.map does not match the zImage memory size')
    args = bootargs + ' xzii.image=' + image_id
    return artifacts, dict(spec=str(path), spec_sha256=sha256(path.read_bytes()), target=data['target'],
                          profile=data['profile'], image_id=image_id, bootargs=args,
                          kernel_release=data['kernel_release'], provenance=data['provenance'],
                          kernel_memory_bytes=memory, artifacts=records)


def fit_source(target, contract):
    images = []
    for name, kind in [('kernel', 'kernel'), ('initrd', 'ramdisk'), ('dtb', 'flat_dt')]:
        address = loader.region(contract, REGIONS[name])[0]
        extra = 'os = "linux";' if name != 'dtb' else ''
        if name == 'kernel':
            extra += f' entry = <{address:#x}>;'
        images.append(f'''{name} {{ description = "XZ {target} {name}";
            data = /incbin/("{name}.bin"); type = "{kind}"; arch = "arm";
            compression = "none"; load = <{address:#x}>; {extra}
            hash-1 {{ algo = "sha256"; }}; }};''')
    config = contract['boot']['fit_config']
    return '/dts-v1/;\n/ { description = "XDJ-XZ"; #address-cells = <1>; images {\n' + '\n'.join(images) + f'''
    }}; configurations {{ default = "{config}"; {config} {{ kernel = "kernel"; ramdisk = "initrd"; fdt = "dtb"; }}; }}; }};
'''


def package(spec, out, *, build=None, mkimage='mkimage', dtc='dtc', fdtput='fdtput', epoch=0):
    """Package `spec` into `out` for the loader build in directory `build`: its contract's memory and FIT configuration,
    its mkimage and dtc."""
    contract = loader.read(build) if build else CURRENT
    if build:
        mkimage, dtc = loader.tool(build, 'tools/mkimage'), loader.tool(build, 'scripts/dtc/dtc')
    artifacts, inputs = load_spec(spec, contract)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    tools = {name: str(Path(shutil.which(path) or path).resolve()) for name, path in dict(dtc=dtc, fdtput=fdtput, mkimage=mkimage).items()}
    require(all(Path(path).is_file() for path in tools.values()), 'packaging needs dtc, fdtput and mkimage')
    env = dict(os.environ, SOURCE_DATE_EPOCH=str(epoch), PATH=str(Path(tools['dtc']).parent) + os.pathsep + os.environ.get('PATH', ''))
    with tempfile.TemporaryDirectory(prefix='.package-', dir=out) as temporary:
        stage = Path(temporary)
        for name in ('kernel', 'dtb', 'initrd'):
            contents = artifacts[name].read_bytes()
            require(sha256(contents) == inputs['artifacts'][name]['sha256'], f'input changed: {name}')
            (stage / f'{name}.bin').write_bytes(contents)
        subprocess.run([tools['fdtput'], '-t', 's', str(stage / 'dtb.bin'), '/chosen', 'bootargs', inputs['bootargs']], check=True, capture_output=True)
        (stage / 'boot.its').write_text(fit_source(inputs['target'], contract))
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
                        loader=dict(build_id=contract['build_id'], contract_sha256=sha256((Path(build) / 'contract.json').read_bytes()))
                        if build else None,
                        image=dict(file=filename, bytes=len(admitted.data), sha256=sha256(admitted.data),
                                   load=address, configuration=config,
                                   components=admitted.components))
        (stage / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        (stage / 'boot.txt').write_text(f"setenv verify yes\nsetenv bootargs {inputs['bootargs']}\n{command}\n")
        files = [filename, 'manifest.json', 'boot.txt', 'boot.its']
        for name in files:
            (stage / name).replace(out / name)
    return manifest
