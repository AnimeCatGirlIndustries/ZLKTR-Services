# SPDX-License-Identifier: MIT
import json
import struct
import subprocess

import pytest
from test_zimage import zimage

from xzii_services.delivery import kexec
from xzii_services.image import fdt, package, payload, words
from xzii_services.image.zimage import memory
from xzii_services.util.errors import Refused
from xzii_services.util.hashing import sha256

MODERN_MAP = b'c0008000 T _text\nc00081c0 T _stext\nc0110000 B _end\n'
# the stock 3.0 kernel: its first byte is _stext, and _text follows the init sections
STOCK_MAP = b'80008000 T _stext\n800a9000 T _text\n80110000 B _end\n'
STOCK_ARGS = 'console=ttymxc0,115200 consoleblank=0 ti_tsc=1 jtag=on isolcpus=3 ip=none rootwait video=mxcfb0 xzii.profile=stock rdinit=/init'


def spec_at(path, args='console=ttymxc0,115200 recovery rdinit=/init', profile='recovery', system_map=MODERN_MAP, initrd=True):
    source = '/dts-v1/; / { compatible = "pioneerdj,xdj-xz", "fsl,imx6q"; chosen { bootargs = "' + args + '"; }; };'
    dtb = subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb'], input=source.encode(), capture_output=True, check=True).stdout
    parts = dict(kernel=zimage(), dtb=dtb, initrd=b'\x1f\x8b\x08' + bytes(40), system_map=system_map)
    if not initrd:
        del parts['initrd']
    text = f'schema = 2\nprofile = "{profile}"\ntarget = "hardware"\nkernel_release = "7.3.4"\nprovenance = "synthetic bounded inputs"\n'
    for name, data in parts.items():
        (path / (name + '.bin')).write_bytes(data)
        text += f'\n[inputs.{name}]\npath = "{name}.bin"\nsha256 = "{sha256(data)}"\n'
    spec = path / 'spec.toml'
    spec.write_text(text)
    return spec


def test_package_roundtrip_and_policy_identity(tmp_path, loader):
    spec = spec_at(tmp_path)
    out = tmp_path / 'package'
    record = package.package(spec, out, build=loader)
    item, image_path = payload.read(out)
    assert item.profile == 'recovery'
    assert item.bootargs == 'console=ttymxc0,115200 recovery rdinit=/init xzii.image=' + item.image_id
    assert item.parts['kernel'] == (tmp_path / 'kernel.bin').read_bytes()
    assert record['inputs']['artifacts']['dtb']['sha256'] != item.components['dtb']['sha256']
    original = image_path.read_bytes()
    renamed = tmp_path / 'unrelated.json'
    renamed.write_bytes(original)
    assert payload.read(renamed)[0].image_id == item.image_id
    assert package.package(spec, out, build=loader)['image'] == record['image']
    assert image_path.read_bytes() == original
    other = tmp_path / 'other'
    other.mkdir()
    changed = package.package(spec_at(other, args='console=ttymxc0,115200 recovery loglevel=8 rdinit=/init'), tmp_path / 'changed', build=loader)
    assert changed['image_id'] != record['image_id']
    image_path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    with pytest.raises(ValueError):
        payload.read(out)


def test_a_package_for_a_loader_build_takes_its_memory_and_tools(tmp_path, loader_build, contract, loader):
    spec = spec_at(tmp_path)
    same = package.package(spec, tmp_path / 'same', build=loader_build(tmp_path / 'b1'))
    assert same['loader']['build_id'] == 'b1' and same['boot_command'] == 'bootm 18000000#conf-xz'
    contract['memory']['fit'] = {'addr': 0x20000000, 'size': 0x100000}
    moved = package.package(spec, tmp_path / 'moved', build=loader_build(tmp_path / 'b2', contract))
    assert moved['boot_command'] == 'bootm 20000000#conf-xz' and moved['image']['load'] == 0x20000000
    contract['memory']['kernel'] = {'addr': 0x12000000, 'size': 0x100}
    with pytest.raises(Refused, match='kernel exceeds its load reservation'):
        package.package(spec, tmp_path / 'small', build=loader_build(tmp_path / 'b3', contract))
    with pytest.raises(Refused, match='not the one the manifest names'):
        package.package(spec, tmp_path / 'tampered', build=loader_build(tmp_path / 'b4', named='0' * 64))


def test_hashes_targets_and_spec_fields_are_admission_boundaries(tmp_path, contract):
    spec = spec_at(tmp_path)
    original = spec.read_text()
    for text in (original.replace('hardware', 'emulator'), original.replace('schema = 2', 'schema = 2\nunknown = 1'),
                 original.replace('schema = 2', 'schema = 2\nbootargs = "console=ttymxc0,115200 recovery rdinit=/init"')):
        spec.write_text(text)
        with pytest.raises(ValueError):
            package.load_spec(spec, contract)
    spec.write_text(original.replace('schema = 2', 'schema = 2\nformat = "fit"'))
    with pytest.raises(ValueError, match='every package is a FIT'):
        package.load_spec(spec, contract)
    spec.write_text(original)
    # the command line is the tree's: the same rules hold for it
    for n, args in enumerate(('console=ttymxc0;reboot recovery rdinit=/init', 'console=ttymxc0,115200 recovery xzii.image=123456789012 rdinit=/init',
                              'console=ttymxc0,115200 rdinit=/init', 'console=ttymxc0,115200 recovery dev rdinit=/init',
                              'console=ttymxc0,115200 recovery emu rdinit=/init', 'console=ttymxc0,115200 recovery',
                              'console=ttymxc0,115200 rdinit=/init recovery')):
        bad = tmp_path / f'bad-{n}'
        bad.mkdir()
        with pytest.raises(ValueError):
            package.load_spec(spec_at(bad, args=args), contract)
    (tmp_path / 'kernel.bin').write_bytes(b'changed')
    with pytest.raises(ValueError, match='hash differs'):
        package.load_spec(spec, contract)


def test_all_fit_component_hashes_and_bounds_are_checked(tmp_path, loader):
    record = package.package(spec_at(tmp_path), tmp_path / 'out', build=loader)
    data = (tmp_path / 'out/boot.itb').read_bytes()
    for part in record['image']['components'].values():
        wrong = bytearray(data)
        wrong[part['offset'] + part['bytes'] // 2] ^= 1
        with pytest.raises(ValueError, match='hash mismatch'):
            payload.inspect(bytes(wrong))
    for cut in (0, 39, 40, len(data) // 2):
        with pytest.raises(ValueError):
            payload.inspect(data[:cut])
    bad = bytearray(data)
    struct.pack_into('>I', bad, 8, len(data) + 4)
    with pytest.raises(ValueError, match='bounds'):
        fdt.Tree(bad)


def test_manifest_cannot_redirect_or_contradict_payload(tmp_path, loader):
    out = tmp_path / 'out'
    record = package.package(spec_at(tmp_path), out, build=loader)
    manifest = out / 'manifest.json'
    record['image']['file'] = '../outside.itb'
    manifest.write_text(json.dumps(record))
    with pytest.raises(ValueError, match='inside'):
        payload.read(out)
    record['image']['file'] = 'boot.itb'
    record['bootargs'] = 'bad sidecar policy'
    manifest.write_text(json.dumps(record))
    with pytest.raises(ValueError, match='differs'):
        payload.read(out)


def test_missing_duplicate_and_oversized_kernel_boundaries(tmp_path, loader):
    for text in ('c0008000 T _text\n', 'c0008000 T _text\nc0020000 B _end\n', 'c0008000 T _stext\nc0020000 B _end\n',
                 'c0008000 T _text\nc0008000 T _stext\nc0010000 T _text\nc0020000 B _end\n'):
        with pytest.raises(ValueError):
            memory(text)
    # the kernel's first byte is the lower of the two, whichever kernel it is
    assert memory(MODERN_MAP.decode()) == memory(STOCK_MAP.decode()) == 0x108000
    # and it must fit the loader's unpack room
    with pytest.raises(Refused, match='exceeds its reservation'):
        package.package(spec_at(tmp_path, system_map=b'c0008000 T _text\nc0008000 T _stext\nc3000000 B _end\n'), tmp_path / 'out', build=loader)


def test_stock_profile_is_its_word_in_the_tree_and_a_fit(tmp_path, loader, contract):
    spec = spec_at(tmp_path, args=STOCK_ARGS, profile='stock', system_map=STOCK_MAP)
    record = package.package(spec, tmp_path / 'package', build=loader)
    item, _ = payload.read(tmp_path / 'package')
    assert item.profile == record['profile'] == 'stock' and item.target == 'hardware'
    assert item.bootargs == STOCK_ARGS + ' xzii.image=' + item.image_id
    # over a kexec the address is told and the source named, as for any image
    line = kexec.command_line(item.bootargs.split(), '02:11:22:33:44:55')
    assert line == item.bootargs + ' xzii.utility.mac=02:11:22:33:44:55 xzii.source=kexec'
    for n, (args, profile) in enumerate([
            (STOCK_ARGS, 'recovery'),                                      # the word without the profile
            (STOCK_ARGS.replace(' xzii.profile=stock', ''), 'stock'),      # the profile without the word
            (STOCK_ARGS.replace('isolcpus=3', 'dev'), 'stock'),            # a supervisor's word
            (STOCK_ARGS.replace('rdinit=/init', 'rdinit=/bin/sh'), 'stock')]):
        bad = tmp_path / f'bad-{n}'
        bad.mkdir()
        with pytest.raises(ValueError):
            package.load_spec(spec_at(bad, args=args, profile=profile, system_map=STOCK_MAP), contract)


def controller(monkeypatch, *, mounted=False, deck=False, source_recovery=True):
    mutations = []
    def text(command, **kwargs):
        values = {
            'cat /proc/cmdline': ('recovery ' if source_recovery else '') + 'dev isolcpus=3 rdinit=/bin/sh xzii.image=old',
            'readlink /proc/1/exe': '/sbin/supervisor',
            'cat /sys/class/net/eth0/address 2>/dev/null || true': '02:00:00:00:00:01',
            'cat /sys/fs/cgroup/rt/cgroup.freeze 2>/dev/null || true': '0',
            'cat /proc/sys/kernel/random/boot_id': 'before',
            'cat /proc/device-tree/model': 'Pioneer DJ XDJ-XZ',
            'cat /proc/mounts': 'rootfs / rootfs rw 0 0\ntmpfs /tmp tmpfs rw 0 0\n' + ('/dev/sda1 /run/stick/sda1 vfat rw 0 0' if mounted else ''),
            'pidof deck || true': '12' if deck else '',
            'cat /sys/kernel/kexec_loaded 2>/dev/null || echo absent': '0',
            'command -v kexec || echo absent': '/usr/sbin/kexec',
            'awk \'$2 == "/tmp" {print $3}\' /proc/mounts': 'tmpfs',
            "df -k /tmp | awk 'NR == 2 {print $4}'": '32768',
        }
        return values[command]
    monkeypatch.setattr(kexec.unit, 'text', text)
    monkeypatch.setattr(kexec.unit, 'run', lambda *a, **kw: mutations.append(a))
    return mutations


@pytest.mark.parametrize('mounted,deck', [(True, False), (False, True), (True, True)])
def test_unclean_handoff_is_refused_before_any_mutation(tmp_path, monkeypatch, mounted, deck, loader):
    out = tmp_path / 'out'
    package.package(spec_at(tmp_path), out, build=loader)
    data = (out / 'boot.itb').read_bytes()
    mutations = controller(monkeypatch, mounted=mounted, deck=deck)
    review = kexec.plan(data)
    assert not review['ready'] and review['blockers'] and not mutations
    with pytest.raises(Refused):
        kexec.load(data)
    assert not mutations


def test_ready_plan_is_read_only_and_discards_source_policy(tmp_path, monkeypatch, loader):
    package.package(spec_at(tmp_path), tmp_path / 'out', build=loader)
    data = (tmp_path / 'out/boot.itb').read_bytes()
    mutations = controller(monkeypatch)
    result = kexec.plan(data)
    assert result['ready'] and not mutations
    assert 'dev' not in result['command_line'].split() and 'isolcpus=3' not in result['command_line']
    assert 'xzii.utility.mac=02:00:00:00:00:01' in result['command_line'].split()


def test_map_from_another_kernel_is_refused(tmp_path, contract):
    spec = spec_at(tmp_path)
    data = b'c0008000 T _text\nc00081c0 T _stext\nc0208000 B _end\n'
    old = sha256((tmp_path / 'system_map.bin').read_bytes())
    (tmp_path / 'system_map.bin').write_bytes(data)
    spec.write_text(spec.read_text().replace(old, sha256(data)))
    with pytest.raises(ValueError, match='does not match'):
        package.load_spec(spec, contract)


def test_supervisor_restart_race_is_refused_even_when_deck_is_absent(tmp_path, monkeypatch, loader):
    package.package(spec_at(tmp_path), tmp_path / 'out', build=loader)
    mutations = controller(monkeypatch, source_recovery=False)
    result = kexec.plan((tmp_path / 'out/boot.itb').read_bytes())
    assert not result['ready'] and not mutations
    assert any('restart the deck' in problem for problem in result['blockers'])


def test_cli_accepts_manifest_and_plans_without_check_override_or_lease(tmp_path, monkeypatch, capsys, loader):
    from xzii_services import catalog, cli
    out = tmp_path / 'package'
    package.package(spec_at(tmp_path), out, build=loader)
    assert cli.main(['image', 'add', 'recovery', str(out)]) == 0
    assert catalog.read()['selected'] == {}
    seen = []
    monkeypatch.setattr(cli.kexec, 'plan', lambda data, **kwargs: seen.append(data) or {'ready': True, 'blockers': []})
    def unexpected(*args, **kwargs):
        raise AssertionError('a read-only plan must not take a mutation lease or load')
    monkeypatch.setattr(cli.lease, 'taken', unexpected)
    monkeypatch.setattr(cli.kexec, 'load', unexpected)
    assert cli.main(['load', 'recovery', '--plan']) == 0
    assert cli.main(['load', str(out / 'manifest.json'), '--plan']) == 0
    assert seen == [(out / 'boot.itb').read_bytes()] * 2
    assert 'true' in capsys.readouterr().out


def test_late_storage_mount_unloads_without_executing_kexec(tmp_path, monkeypatch, loader):
    out = tmp_path / 'out'
    package.package(spec_at(tmp_path), out, build=loader)
    item, _ = payload.read(out)
    monkeypatch.setattr(kexec, 'plan', lambda image, **kwargs: dict(ready=True, blockers=[], boot_before='old', command_line=item.bootargs))
    commands, sent = [], {}
    def run(command, data=None, **kwargs):
        commands.append(command)
        if data is not None:
            sent[command.split('/')[-1]] = data
    def text(command, **kwargs):
        if command.startswith('sha256sum '):
            return sha256(sent[command.split('/')[-1]]) + ' file'
        assert command == 'cat /sys/kernel/kexec_loaded'
        return '1'
    monkeypatch.setattr(kexec.unit, 'run', run)
    monkeypatch.setattr(kexec.unit, 'text', text)
    monkeypatch.setattr(kexec, 'clean_runtime', lambda: ['storage became mounted'])
    with pytest.raises(Refused, match='became mounted'):
        kexec.load(item.data, say=lambda text: None)
    assert any(command.startswith('kexec -l ') for command in commands)
    assert commands[-1] == 'kexec -u'
    assert not any('kexec -e' in command for command in commands)


def test_words_with_a_value_may_follow_rdinit_but_bare_words_may_not():
    assert words.split('console=ttymxc0,115200 dev rdinit=/bin/sh loglevel=7')
    with pytest.raises(ValueError, match='passed to init'):
        words.split('console=ttymxc0,115200 rdinit=/bin/sh dev')
    with pytest.raises(ValueError, match='passed to init'):
        words.split('console=ttymxc0,115200 init=/sbin/init rdinit=/init emu')


RELEASE_ARGS = 'console=ttymxc0,115200 irqaffinity=0-1 ubi.mtd=ubi root=ubi0:system rootfstype=ubifs ro rootwait init=/sbin/supervisor'


def test_a_release_from_flash_is_a_fit_without_an_initramfs(tmp_path, loader, loader_build, contract):
    """Its tree mounts ubi0:system and starts the supervisor: kernel and tree only, for a loader that boots that."""
    spec = spec_at(tmp_path, args=RELEASE_ARGS, profile='release', initrd=False)
    record = package.package(spec, tmp_path / 'out', build=loader)
    item, _ = payload.read(tmp_path / 'out')
    assert item.profile == 'release' and set(item.parts) == {'kernel', 'dtb'} and 'initrd' not in record['image']['components']
    contract['boot']['ramdisk'] = 'required'
    with pytest.raises(Refused, match='boots no FIT without an initramfs'):
        package.package(spec, tmp_path / 'other', build=loader_build(tmp_path / 'b2', contract))


@pytest.mark.parametrize('args, initrd, why', [
    (RELEASE_ARGS, True, 'an initrd is given exactly when the tree starts from one'),
    ('console=ttymxc0,115200 recovery rdinit=/init', False, 'an initrd is given exactly when the tree starts from one'),
    ('console=ttymxc0,115200 init=/sbin/supervisor', False, 'starts nothing'),
    ('console=ttymxc0,115200 root=ubi0:system rdinit=/init', True, 'both an initramfs'),
])
def test_an_initramfs_is_there_exactly_when_the_line_starts_from_one(tmp_path, contract, args, initrd, why):
    with pytest.raises(Refused, match=why):
        package.load_spec(spec_at(tmp_path, args=args, profile='release' if 'recovery' not in args else 'recovery', initrd=initrd), contract)


@pytest.mark.parametrize('release', [False, True])
def test_kexec_stages_an_initramfs_only_for_an_image_that_has_one(tmp_path, monkeypatch, loader, release):
    spec = spec_at(tmp_path, args=RELEASE_ARGS, profile='release', initrd=False) if release else spec_at(tmp_path)
    package.package(spec, tmp_path / 'out', build=loader)
    item, _ = payload.read(tmp_path / 'out')
    monkeypatch.setattr(kexec, 'plan', lambda image, **kwargs: dict(ready=True, blockers=[], boot_before='old', command_line=item.bootargs))
    commands, sent = [], {}
    def run(command, data=None, **kwargs):
        commands.append(command)
        if data is not None:
            sent[command.split('/')[-1]] = data
    def text(command, **kwargs):
        if command.startswith('sha256sum '):
            return sha256(sent[command.split()[1].split('/')[-1]]) + ' file'
        return '1'
    monkeypatch.setattr(kexec.unit, 'run', run)
    monkeypatch.setattr(kexec.unit, 'text', text)
    monkeypatch.setattr(kexec, 'clean_runtime', lambda: ['stop here'])
    with pytest.raises(Refused, match='stop here'):
        kexec.load(item.data, say=lambda text: None)
    loaded = next(command for command in commands if command.startswith('kexec -l '))
    assert ('--initrd=' in loaded) == (not release) and ('root' in sent) == (not release)


def test_a_line_from_a_root_device_is_a_release_with_or_without_dev():
    release = 'console=ttymxc0,115200 dev ubi.mtd=ubi root=ubi0:system rootfstype=ubifs ro rootwait init=/sbin/supervisor'.split()
    assert words.profile(release) == 'release'
    assert words.profile([w for w in release if w != 'dev']) == 'release'
    assert words.profile('console=ttymxc0 dev rdinit=/init'.split()) == 'utility'
    assert words.profile('console=ttymxc0 recovery rdinit=/init'.split()) == 'recovery'
