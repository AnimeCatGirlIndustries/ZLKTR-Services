# SPDX-License-Identifier: MIT
import json
import struct

from conftest import MODERN_MAP, spec_at
import pytest

from zlktr_services.delivery import kexec
from zlktr_services.image import fdt, package, payload, words
from zlktr_services.image.zimage import memory
from zlktr_services.util.errors import Refused
from zlktr_services.util.hashing import sha256


def test_package_roundtrip_and_policy_identity(tmp_path, loader):
    spec = spec_at(tmp_path)
    out = tmp_path / 'package'
    record = package.package(spec, out, build=loader)
    item, image_path = payload.read(out), out / "boot.itb"
    assert item.profile == 'recovery'
    assert item.bootargs == 'console=ttymxc0,115200 recovery rdinit=/init zlktr.image=' + item.image_id
    assert item.parts['kernel'] == (tmp_path / 'kernel.bin').read_bytes()
    assert record['inputs']['artifacts']['dtb']['sha256'] != item.components['dtb']['sha256']
    original = image_path.read_bytes()
    renamed = tmp_path / 'unrelated.json'
    renamed.write_bytes(original)
    assert payload.read(renamed).image_id == item.image_id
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
    # the command line is the tree's: refused only when not literal words, or carrying the identity xs adds
    for n, args in enumerate(('console=ttymxc0;reboot recovery rdinit=/init', 'console=ttymxc0,115200 recovery zlktr.image=123456789012 rdinit=/init')):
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
    for text in ('c0008000 T _text\n', 'c0020000 B _end\n', 'c0008000 T _stext\nc0020000 B _end\n',
                 'c0008000 T _text\nc0010000 T _text\nc0020000 B _end\n'):
        with pytest.raises(ValueError):
            memory(text)
    assert memory(MODERN_MAP.decode()) == 0x108000
    # and it must fit the loader's unpack room
    with pytest.raises(Refused, match='exceeds its reservation'):
        package.package(spec_at(tmp_path, system_map=b'c0008000 T _text\nc0008000 T _stext\nc3000000 B _end\n'), tmp_path / 'out', build=loader)


def controller(monkeypatch, *, mounts=(), deck=False, recovery=True, first='/sbin/supervisor'):
    mutations = []
    def text(command, **kwargs):
        values = {
            'cat /proc/cmdline': ('recovery ' if recovery else '') + 'dev isolcpus=3 rdinit=/bin/sh zlktr.image=old',
            'readlink /proc/1/exe': first,
            'cat /sys/fs/cgroup/rt/cgroup.freeze 2>/dev/null || true': '0',
            'cat /proc/sys/kernel/random/boot_id': 'before',
            'cat /proc/device-tree/model': 'Pioneer DJ XDJ-XZ',
            'cat /proc/mounts': '\n'.join(['rootfs / rootfs rw 0 0', 'tmpfs /tmp tmpfs rw 0 0', *mounts]),
            'pidof deck || true': '12' if deck else '',
            'cat /sys/kernel/kexec_loaded 2>/dev/null || echo absent': '0',
            'command -v kexec || echo absent': '/usr/sbin/kexec',
            'awk \'$2 == "/tmp" {print $3}\' /proc/mounts': 'tmpfs',
            "df -k /tmp | awk 'NR == 2 {print $4}'": '32768',
        }
        return values[command]
    reads = {'cat /proc/device-tree/aliases/ethernet0 2>/dev/null || true': b'/soc/bus@2100000/ethernet@2188000\0',
             'cat /proc/device-tree/soc/bus@2100000/ethernet@2188000/local-mac-address 2>/dev/null || true': bytes.fromhex('020000000001')}
    monkeypatch.setattr(kexec.unit, 'text', text)
    monkeypatch.setattr(kexec.unit, 'run', lambda *a, **kw: reads[a[0]] if a[0] in reads else mutations.append(a))
    return mutations


STICK, CONFIG, DATA = '/dev/sda1 /run/stick/1 vfat rw 0 0', 'ubi0:config /var/lib/config ubifs rw 0 0', 'ubi0:data /var/lib/data ubifs rw 0 0'


@pytest.mark.parametrize('running, why', [
    (dict(mounts=['/dev/sda1 /mnt vfat ro 0 0']), 'does not let go: /mnt'),
    (dict(mounts=['/dev/sda1 /mnt vfat rw 0 0'], recovery=False), 'does not let go: /mnt'),
    (dict(mounts=['/dev/sda1 /run/sticks vfat rw 0 0']), 'does not let go: /run/sticks'),
    (dict(mounts=[STICK, CONFIG, DATA]), 'does not let go: /var/lib/config, /var/lib/data'),       # recovery mounts neither
    (dict(mounts=['ubi0:config /mnt ubifs rw 0 0'], recovery=False), 'does not let go: /mnt'),
    # each volume is unmounted once, so what lies under another mount at its place stays
    (dict(mounts=[DATA, '/dev/sda1 /var/lib/data vfat rw 0 0'], recovery=False), 'does not let go: /var/lib/data, /var/lib/data'),
    (dict(mounts=[DATA, 'tmpfs /var/lib/data tmpfs rw 0 0'], recovery=False), 'does not let go: /var/lib/data'),
    # the supervisor unmounts a stick by its place as /proc/mounts writes it, where a space is \\040
    (dict(mounts=['/dev/sda1 /run/stick/my\\040stick vfat rw 0 0']), 'does not let go: /run/stick/my'),
    (dict(first='/bin/busybox'), 'the first program is not /sbin/supervisor')])
def test_a_load_the_supervisor_cannot_hand_over_cleanly_is_refused_before_any_mutation(tmp_path, monkeypatch, running, why, loader):
    out = tmp_path / 'out'
    package.package(spec_at(tmp_path), out, build=loader)
    data = (out / 'boot.itb').read_bytes()
    mutations = controller(monkeypatch, **running)
    review = kexec.plan(data)
    assert not review['ready'] and len(review['blockers']) == 1 and why in review['blockers'][0]
    with pytest.raises(Refused, match=why):
        kexec.load(data)
    assert not mutations


@pytest.mark.parametrize('running', [
    dict(mounts=[STICK]), dict(mounts=[STICK, CONFIG, DATA], deck=True, recovery=False),
    dict(mounts=['ubi0:system / ubifs ro 0 0', CONFIG, DATA], deck=True, recovery=False),            # as a release mounts
    dict(mounts=['ubi0:config /mnt ubifs ro 0 0'])])
def test_what_the_supervisor_lets_go_and_read_only_volumes_are_no_reason_to_refuse_a_load(tmp_path, monkeypatch, running, loader):
    package.package(spec_at(tmp_path), tmp_path / 'out', build=loader)
    mutations = controller(monkeypatch, **running)
    review = kexec.plan((tmp_path / 'out/boot.itb').read_bytes())
    assert review['ready'] and not review['blockers'] and not mutations


def test_ready_plan_is_read_only_and_discards_source_policy(tmp_path, monkeypatch, loader):
    package.package(spec_at(tmp_path), tmp_path / 'out', build=loader)
    data = (tmp_path / 'out/boot.itb').read_bytes()
    mutations = controller(monkeypatch)
    result = kexec.plan(data)
    assert result['ready'] and not mutations
    assert 'dev' not in result['command_line'].split() and 'isolcpus=3' not in result['command_line']
    assert result['ethernet_address'] and not any('mac' in word for word in result['command_line'].split())


def test_map_from_another_kernel_is_refused(tmp_path, contract):
    spec = spec_at(tmp_path)
    data = b'c0008000 T _text\nc00081c0 T _stext\nc0208000 B _end\n'
    old = sha256((tmp_path / 'system_map.bin').read_bytes())
    (tmp_path / 'system_map.bin').write_bytes(data)
    spec.write_text(spec.read_text().replace(old, sha256(data)))
    with pytest.raises(ValueError, match='does not match'):
        package.load_spec(spec, contract)


def test_cli_accepts_manifest_and_plans_without_check_override_or_hold(tmp_path, monkeypatch, capsys, loader):
    from zlktr_services import catalog, cli
    out = tmp_path / 'package'
    package.package(spec_at(tmp_path), out, build=loader)
    assert cli.main(['image', 'add', 'recovery', str(out)]) == 0
    assert catalog.read()['selected'] == {}
    seen = []
    monkeypatch.setattr(cli.kexec, 'plan', lambda data, **kwargs: seen.append(data) or {'ready': True, 'blockers': []})
    def unexpected(*args, **kwargs):
        raise AssertionError('a read-only plan must neither hold the controller nor load')
    monkeypatch.setattr(cli.holding, 'changing', unexpected)
    monkeypatch.setattr(cli.kexec, 'load', unexpected)
    assert cli.main(['load', 'recovery', '--plan']) == 0
    assert cli.main(['load', str(out / 'manifest.json'), '--plan']) == 0
    assert seen == [(out / 'boot.itb').read_bytes()] * 2
    assert 'true' in capsys.readouterr().out


def test_late_storage_mount_unloads_without_asking_for_the_restart(tmp_path, monkeypatch, loader):
    out = tmp_path / 'out'
    package.package(spec_at(tmp_path), out, build=loader)
    item = payload.read(out)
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
    monkeypatch.setattr(kexec, 'running', lambda device: 'another image')
    monkeypatch.setattr(kexec.remote, 'target', lambda: 'hardware')
    monkeypatch.setattr(kexec, 'crossing', lambda: ['storage became mounted'])
    monkeypatch.setattr(kexec, 'address', lambda: bytes.fromhex('020000000001'))
    with pytest.raises(Refused, match='became mounted'):
        kexec.load(item.data, say=lambda text: None)
    assert any(command.startswith('kexec -l ') for command in commands)
    assert commands[-1] == 'kexec -u'
    assert not any('kill' in command for command in commands)
    # the tree staged for the new kernel carries the unit's address where its ethernet0 alias points
    staged = fdt.Tree(sent['tree'])
    if ('/aliases', 'ethernet0') in staged.props:
        assert staged.get(staged.string('/aliases', 'ethernet0'), 'local-mac-address') == bytes.fromhex('020000000001')
    else:
        assert sent['tree'] == item.parts['dtb']                    # no alias: the tree as it is


RELEASE_ARGS = 'console=ttymxc0,115200 irqaffinity=0-1 ubi.mtd=ubi root=ubi0:system rootfstype=ubifs ro rootwait init=/sbin/supervisor'


def test_a_release_from_flash_is_a_fit_without_an_initramfs(tmp_path, loader, loader_build, contract):
    """Its tree mounts ubi0:system and starts the supervisor: kernel and tree only, for a loader that boots that."""
    spec = spec_at(tmp_path, args=RELEASE_ARGS, profile='release', initrd=False)
    record = package.package(spec, tmp_path / 'out', build=loader)
    item = payload.read(tmp_path / 'out')
    assert item.profile == 'release' and set(item.parts) == {'kernel', 'dtb'} and 'initrd' not in record['image']['components']
    contract['boot']['ramdisk'] = 'required'
    with pytest.raises(Refused, match='boots no FIT without an initramfs'):
        package.package(spec, tmp_path / 'other', build=loader_build(tmp_path / 'b2', contract))


@pytest.mark.parametrize('release', [False, True])
def test_kexec_stages_an_initramfs_only_for_an_image_that_has_one(tmp_path, monkeypatch, loader, release):
    spec = spec_at(tmp_path, args=RELEASE_ARGS, profile='release', initrd=False) if release else spec_at(tmp_path)
    package.package(spec, tmp_path / 'out', build=loader)
    item = payload.read(tmp_path / 'out')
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
    monkeypatch.setattr(kexec, 'address', lambda: None)
    monkeypatch.setattr(kexec, 'running', lambda device: 'another image')
    monkeypatch.setattr(kexec.remote, 'target', lambda: 'hardware')
    monkeypatch.setattr(kexec, 'crossing', lambda: ['stop here'])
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
