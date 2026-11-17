#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Enter the private stock observation image from our running utility kernel.

No boot environment or relay selection is changed. Without --load this only
checks inputs and reads the utility. The physical NAND driver is absent from
the destination. A failed handoff requires the owner's physical power cycle.
"""
import argparse
import ipaddress
import json
from pathlib import Path
import re
import shlex
import time

from images.identity import image_id
from images.stock_observe.package import board_entry, kernel_reservation, legacy_atags, sha
from tools.bench import hosts, kexec_load


def command_line(running, image, address, netmask, app):
    ipaddress.IPv4Interface(f'{address}/{netmask}')
    if not re.fullmatch('[0-9a-f]{12}', image):
        raise ValueError('invalid image identity')
    # Only board identity survives. In particular do not inherit mainline DT
    # policy, root/UBI arguments, utility init, or a one-shot boot trial marker.
    board = []
    for name in ('console', 'fec_mac', 'ti_tsc', 'jtag'):
        words = [word for word in running.split() if word.startswith(name + '=')]
        if len(words) != 1:
            raise ValueError(f'expected exactly one running {name}= argument')
        board.extend(words)
    words = board + ['consoleblank=0', 'isolcpus=3', 'ip=none', 'video=mxcfb0',
                     'mem=1024M@0x10000000', 'rdinit=/init',
                     'trace_event=xz_observe:*', 'trace_buf_size=16384K',
                     'xzii.observe.address=' + address, 'xzii.observe.netmask=' + netmask,
                     'xzii.observe.app=' + str(int(app)), 'xzii.image=' + image,
                     'xzii.source=kexec']
    line = ' '.join(words)
    if len(line.encode()) >= 1024:
        raise ValueError('legacy ARM command line exceeds 1023 bytes')
    return line


def inputs(build):
    manifest = json.loads((build / 'stock-manifest.json').read_text())
    if manifest['profile'] != 'xz-stock-observe-v1' or manifest['physical_nand'] is not False:
        raise ValueError('wrong stock image profile')
    files = {}
    for name in ('zImage', 'kexec-zImage', 'boot-atags.bin', 'initramfs.cpio.gz', 'kernel.config', 'vmlinux'):
        data = (build / name).read_bytes()
        entry = manifest['files'][name]
        if entry != {'bytes': len(data), 'sha256': sha(data)}:
            raise ValueError(f'{name} differs from its manifest')
        files[name] = data
    if files['kexec-zImage'] != board_entry(files['zImage']):
        raise ValueError('invalid board entry adapter')
    span, reserved = kernel_reservation(files.pop('vmlinux'))
    if (manifest['elf_memory_bytes'], manifest['kernel_memory_bytes']) != (span, reserved):
        raise ValueError('kernel reservation differs from ELF memory extent')
    if '# CONFIG_MTD_NAND_GPMI_NAND is not set' not in files['kernel.config'].decode().splitlines():
        raise ValueError('physical NAND driver must be absent')
    if files['boot-atags.bin'] != legacy_atags(manifest['system_revision'], manifest['system_serial']):
        raise ValueError('legacy board tags differ from the captured identity')
    if manifest['image'] != image_id(files['kexec-zImage'], files['boot-atags.bin'], files['initramfs.cpio.gz']):
        raise ValueError('image identity differs from the manifest')
    if (manifest['board_id'], manifest['memory_base'], manifest['memory_bytes']) != (3980, 0x10000000, 0x40000000):
        raise ValueError('wrong board or RAM layout')
    return manifest, files


def validate_placement(loader, reservation, root_bytes):
    kernel = re.search(r'Kernel: address=(0x[0-9a-f]+) size=(0x[0-9a-f]+)', loader)
    root = re.search(r'Initrd: address=(0x[0-9a-f]+) size=(0x[0-9a-f]+)', loader)
    if not kernel or not root:
        raise ValueError('loader did not report its memory placement')
    kaddr, ksize = (int(s, 16) for s in kernel.groups())
    raddr, rsize = (int(s, 16) for s in root.groups())
    if kaddr != 0x10008000 or ksize != reservation or rsize != root_bytes:
        raise ValueError('unexpected kernel/initrd placement or size')
    if raddr < kaddr + reservation or raddr + rsize > 0x50000000:
        raise ValueError('initrd overlaps the reserved kernel extent or exceeds RAM')
    return {'kernel': kaddr, 'reserved_end': kaddr + reservation, 'initrd': raddr, 'initrd_end': raddr + rsize}


def run(target, build, out, bench, do_load=False, app=False):
    manifest, files = inputs(build)
    (out / 'input-manifest.json').write_bytes((build / 'stock-manifest.json').read_bytes())
    record = {'image': manifest['image'], 'started': False, 'passed': False,
              'manifest_sha256': sha((build / 'stock-manifest.json').read_bytes())}
    try:
        before = kexec_load.survey(target)
        record['before'] = before
        if before['refusals'] or before['kexec_loaded'] != '0':
            raise RuntimeError('utility is not available for this load: ' + repr(before['refusals']))
        # The DT kernel has no legacy revision tag. This identifies the XZ's
        # wiring, so do not use kexec-tools' generic ATAG fallback.
        target.run('unshare -m true')
        memory = target.run('od -An -tx1 /proc/device-tree/memory@10000000/reg')
        if ''.join(memory.split()) != '1000000040000000':
            raise RuntimeError('unexpected physical RAM bank: ' + memory)
        line = command_line(before['cmdline'], manifest['image'], bench['BENCH_TFTP_CLIENT'],
                            bench['BENCH_TFTP_NETMASK'], app)
        record['command_line'] = kexec_load.redact(line)
        need = sum(len(files[name]) for name in ('kexec-zImage', 'initramfs.cpio.gz')) // 1024 + 64
        if need > before['scratch_free_kb']:
            raise RuntimeError('insufficient RAM staging space')
        if not do_load:
            record['passed'] = True
            return record
        stage = '/tmp/xzii-stock-' + manifest['image']
        target.run('mkdir -m 700 ' + stage)
        for name in ('kexec-zImage', 'initramfs.cpio.gz'):
            target.run('cat > ' + stage + '/' + name, files[name], timeout=180)
            if target.run('sha256sum ' + stage + '/' + name).split()[0] != sha(files[name]):
                raise RuntimeError('transfer hash mismatch: ' + name)
        target.run('mkdir -m 700 ' + stage + '/proc')
        target.run('cat > ' + stage + '/proc/atags', files['boot-atags.bin'])
        if target.run('sha256sum ' + stage + '/proc/atags').split()[0] != sha(files['boot-atags.bin']):
            raise RuntimeError('ATAG transfer hash mismatch')
        for name in ('iomem', 'cpuinfo', 'cmdline'):
            target.run(f'cat /proc/{name} > {stage}/proc/{name}')
        if target.run('cat /proc/sys/kernel/random/boot_id') != before['boot_id']:
            raise RuntimeError('unit changed during preparation')
        load = (f'kexec -d -l {stage}/kexec-zImage --atags --initrd={stage}/initramfs.cpio.gz '
                f'--image-size={manifest["kernel_memory_bytes"]} --command-line={shlex.quote(line)}')
        # kexec-tools already reads /proc/atags. Give only that loader a private
        # proc view; make the namespace private before the bind, so the unit's
        # original /proc and all other processes remain unaffected.
        isolated = f'mount --make-rprivate / && mount --bind {stage}/proc /proc && exec ' + load
        answer = target.run('unshare -m sh -c ' + shlex.quote(isolated), check=False)
        record['loader'] = kexec_load.redact((answer.stdout + answer.stderr).decode(errors='replace'))
        if answer.returncode or target.run('cat /sys/kernel/kexec_loaded') != '1':
            raise RuntimeError('kexec load failed; old kernel is still running')
        try:
            record['placement'] = validate_placement(record['loader'], manifest['kernel_memory_bytes'],
                                                     len(files['initramfs.cpio.gz']))
        except ValueError:
            target.run('kexec -u')
            raise
        if target.run('cat /proc/sys/kernel/random/boot_id') != before['boot_id']:
            raise RuntimeError('running /proc or boot identity changed during loading; not starting')
        target.run("nohup sh -c 'sleep 1; kexec -e' >/dev/null 2>&1 &")
        record['started'] = True
        (out / 'load.json').write_text(kexec_load.redact(json.dumps(record, indent=2)) + '\n')
        target.boot += 1
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            time.sleep(2)
            target.forget_host()
            answer = target.run('cat /proc/sys/kernel/random/boot_id /proc/cmdline', check=False, timeout=8)
            if answer.returncode == 0 and kexec_load.started_by_this_load(
                    answer.stdout.decode(), manifest['image'], before['boot_id']):
                record['after'] = {'uname': target.run('uname -a'),
                                   'boot_id': target.run('cat /proc/sys/kernel/random/boot_id'),
                                   'mtd': target.run('cat /proc/mtd'),
                                   'revision': target.run("awk '/^Revision/ {print $3}' /proc/cpuinfo"),
                                   'ready': target.run('test -f /run/observe/ready && echo yes'),
                                   'cpus': target.run('cat /sys/devices/system/cpu/online')}
                record['passed'] = (record['after']['uname'].split()[2] == manifest['kernel_release']
                                    and record['after']['cpus'] == '0-3'
                                    and int(record['after']['revision'], 16) == manifest['system_revision'])
                return record
        raise RuntimeError('no SSH from the new stock kernel within 180 s; physical power cycle recovers saved TFTP selection')
    except Exception as error:
        record['error'] = kexec_load.redact(str(error))
        return record
    finally:
        if 'before' in record:
            record['before']['cmdline'] = kexec_load.redact(record['before']['cmdline'])
        (out / 'load.json').write_text(json.dumps(record, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--load', action='store_true')
    parser.add_argument('--app', action='store_true', help='start the factory application and capture its first 30 seconds')
    args = parser.parse_args()
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    bench = hosts.load()
    record = run(kexec_load.unit_target(bench, args.out), args.build, args.out, bench, args.load, args.app)
    print(json.dumps({key: record[key] for key in ('image', 'started', 'passed', 'error') if key in record}))
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
