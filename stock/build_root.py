#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build a private RAM root from the unit's ECC-corrected software captures.

Run in the legacy compiler container. /backup, /inputs and /recipe are read-only;
/out contains the matching kernel/modules. No device or network is accessed.
"""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import zlib

# ROOT_PROFILE=base: SSH before the factory application, the factory's own start of it, no tracing gates.
# ROOT_PROFILE=stock: the base profile's root for the SHIPPED kernel binary: the factory's own modules stay,
# and the application starts although that kernel has the flash driver (nothing in this root mounts or attaches it).
stock = os.environ.get('ROOT_PROFILE') == 'stock'
base = stock or os.environ.get('ROOT_PROFILE') == 'base'
root = Path('/work/observe-root')
recipe = Path('/recipe')
out = Path('/out')
inputs = {}


def read(path):
    data = Path(path).read_bytes()
    inputs[path] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    return data


def unpack_nand_gzip(path, destination):
    packed = read(path)
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    data = decoder.decompress(packed) + decoder.flush()
    if not decoder.eof or set(decoder.unused_data) - {0xff}:
        raise ValueError(f'{path}: incomplete gzip or non-erased trailing bytes')
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(destination)


def install(name, data, mode=0o755):
    target = root / name.lstrip('/')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    target.write_bytes(data)
    target.chmod(mode)


if root.exists():
    raise SystemExit('root destination must be new')
if not stock:
    config = (out / 'kernel.config').read_text()
    assert '# CONFIG_MTD_NAND_GPMI_NAND is not set' in config
cramfs = read('/backup/mtd5.data')
size = struct.unpack_from('<I', cramfs, 4)[0]
assert struct.unpack_from('<I', cramfs)[0] == 0x28cd3d45 and 76 < size <= len(cramfs)
assert not (set(cramfs[size:]) - {0xff})
Path('/work/rootfs.cramfs').write_bytes(cramfs[:size])
subprocess.run(['fsck.cramfs', '--extract=' + str(root), '/work/rootfs.cramfs'], check=True)
unpack_nand_gzip('/backup/mtd7.data', root / 'root')
unpack_nand_gzip('/backup/mtd9.data', root / 'root/gui')
(root / 'root/settings').mkdir(exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(read('/inputs/settings.tar'))) as archive:
    archive.extractall(root / 'root/settings')
# Matching modules only. Never force-load the factory release's modules.
if stock:
    # the shipped kernel takes the factory's modules, as shipped
    (out / 'kernel-release').write_text(''.join(sorted(p.name + '\n' for p in (root / 'lib/modules').iterdir())))
    install('/etc/observe/shipped-kernel', b'the flash driver is expected\n', 0o644)
else:
    shutil.rmtree(root / 'lib/modules')
    shutil.copytree(out / 'modules/lib/modules', root / 'lib/modules', symlinks=True)
    for link in (root / 'lib/modules').glob('*/build'):
        link.unlink(missing_ok=True)
    for link in (root / 'lib/modules').glob('*/source'):
        link.unlink(missing_ok=True)
install('/usr/sbin/dropbear', read('/inputs/dropbear'))
install('/usr/bin/strace-observe', read('/inputs/strace'))
install('/root/.ssh/authorized_keys', read('/inputs/authorized_keys'), 0o600)
(root / 'root/.ssh').chmod(0o700)
(root / 'root').chmod(0o700)
install('/etc/observe/environment', read('/inputs/environment.txt'), 0o600)
for name in ('/sbin/fw_printenv', '/usr/sbin/fw_printenv'):
    install(name, (recipe / 'fw_printenv.sh').read_bytes())
for name in ('/sbin/fw_setenv', '/usr/sbin/fw_setenv', '/sbin/fw_initenv', '/usr/sbin/fw_initenv'):
    install(name, b'#!/bin/sh\necho "observe: environment writes disabled" >&2\nexit 1\n')
install('/etc/rc.d/init.d/observe-early', (recipe / ('early-base.sh' if base else 'early.sh')).read_bytes())
# before anything else in every profile: the watchdog a modern loader or kexec left running (watchdog.sh)
install('/usr/sbin/observe-watchdog', (recipe / 'watchdog.sh').read_bytes())
if base:
    # as the factory's built-in initramfs starts it: init, and so everything it starts, on core 0
    # The factory's loading bar (its built-in initramfs runs `progressbar 10000 &` before anything
    # else): with it, the bar on the panel is the first sign that the kernel reached user space.
    if Path('/inputs/progressbar').exists():
        install('/usr/bin/progressbar', read('/inputs/progressbar'))
    # /dev is the root's own static directory until udev runs, and it has no framebuffer node (the
    # factory's built-in initramfs carries one): without it progressbar fails with "open :2".
    install('/init', b'#!/bin/sh\n/usr/sbin/observe-watchdog\n[ -e /dev/fb0 ] || mknod /dev/fb0 c 29 0\n'
                     b'[ -x /usr/bin/progressbar ] && /usr/bin/progressbar 10000 &\n'
                     b'exec /usr/bin/taskset 0x00000001 /sbin/init\n')
else:
    install('/usr/sbin/observe-start', (recipe / 'start.sh').read_bytes())
    install('/usr/sbin/observe-ssh', (recipe / 'ssh.sh').read_bytes())
    install('/init', b'#!/bin/sh\n/usr/sbin/observe-watchdog\nexec /sbin/init\n')
# The factory app keeps its userspace/driver ABI and startup sequence. Only its
# storage/update helpers are replaced: all content is already in this RAM root.
install('/root/pdj/sd_update.sh', b'#!/bin/sh\nsd_update() { return 0; }\n')
install('/root/pdj/ubifs_funcs.sh', b'''#!/bin/sh
initialize_ubifs() { return 0; }
mount_ubifs() {
    case "$1:$2:$3" in
        settings:6:/root/settings|gui:10:/root/gui) return 0 ;;
        *) echo "observe: unexpected storage request" >&2; return 1 ;;
    esac
}
''')
conf = root / 'etc/rc.d/rc.conf'
text = conf.read_text()
# rc.conf names the phrase twice: in all_services, which nothing runs, and in cfg_services, the
# list rcS runs. The step must land in the list that runs.
lines = text.split('\n')
runs = [i for i, line in enumerate(lines) if line.startswith('cfg_services=')]
assert len(runs) == 1 and lines[runs[0]].count('filesystems syslog') == 1
lines[runs[0]] = lines[runs[0]].replace('filesystems syslog', 'filesystems observe-early syslog')
text = '\n'.join(lines)
assert 'observe-early' in text.split('cfg_services="')[1].split('"')[0]
conf.write_text(text)
local = root / 'etc/rc.d/rc.local'
text = local.read_text()
assert text.count('/root/pdj/apl_start &') == 1
if not base:
    local.write_text(text.replace('/root/pdj/apl_start &', '/usr/sbin/observe-start &'))
# watchdog.sh execs BusyBox's watchdog. A root without the applet would be reset a minute into every
# start that left the watchdog running, which would look like a boot fault: refuse to build it.
applets = [root / directory / 'watchdog' for directory in ('usr/sbin', 'usr/bin', 'sbin', 'bin')]
applet = next((path for path in applets if path.is_symlink() or path.exists()), None)
if applet is None:
    raise SystemExit('the root has no watchdog command for watchdog.sh')
target = os.readlink(applet) if applet.is_symlink() else None
binary = applet if target is None else (root / target.lstrip('/') if target.startswith('/') else applet.parent / target)
if b'\0watchdog\0' not in binary.read_bytes():
    raise SystemExit(f'{applet.relative_to(root)} leads to {binary.name}, which has no watchdog applet')
# The snapshot is not an instruction to publish its historical bootcmd. The
# observation environment exposes no usable flash-write tool or NAND device.
for path in ('/root/pdj/rbp', '/lib/libc.so.6', '/sbin/init'):
    subprocess.run(['file', str(root / path.lstrip('/'))], check=True)
for path in ('/init', '/usr/sbin/observe-watchdog', '/etc/rc.d/init.d/observe-early', '/sbin/fw_printenv') + (
        () if base else ('/usr/sbin/observe-start', '/usr/sbin/observe-ssh')):
    subprocess.run(['sh', '-n', str(root / path.lstrip('/'))], check=True)
(out / 'root-inputs.json').write_text(json.dumps(inputs, indent=2) + '\n')
identity = {'inputs': inputs,
            'kernel_sha256': hashlib.sha256((out / 'zImage').read_bytes()).hexdigest(),
            'recipe': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in sorted(recipe.iterdir()) if p.is_file()}}
build_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:12]
install('/etc/observe/build-id', (build_id + '\n').encode(), 0o644)
(out / 'root-build-id').write_text(build_id + '\n')
# Keep exact factory modes and device nodes; archive is private and ignored.
with (out / 'initramfs.cpio.gz').open('wb') as target:
    with gzip.GzipFile(fileobj=target, mode='wb', mtime=0) as compressed:
        result = subprocess.run(['sh', '-c', 'find . -print0 | LC_ALL=C sort -z | cpio --null -o -H newc --owner=0:0'],
                                cwd=root, stdout=subprocess.PIPE, check=True)
        compressed.write(result.stdout)
print('RAM root:', out / 'initramfs.cpio.gz')
