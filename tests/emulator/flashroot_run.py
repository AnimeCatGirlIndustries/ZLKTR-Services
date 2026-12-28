#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""An update of the flash root that fails half written, and its way back, on an emulated controller started from here.

    uv run tests/emulator/flashroot_run.py --emulator TAG --kernel DIR --initrd ROOT --chip CELLS --out RESULT IMAGE

DIR is a kernel store entry's recovery variant, ROOT a recovery root's initramfs, CELLS a laid-out chip (its cells, or
a chip entry's image.gz; copied, never written), IMAGE a system-volume entry other than the chip's own.

The production code writes and restores. Only the volume's write is cut: UBI is told the image's whole length and given
half of it, so the volume is left as an interrupted update leaves it. Twice, on one chip:
- `cut`: the controller still answers; the restore runs on it as it is, with no restart;
- `lost`: the machine stops there, as when the power goes; the restore runs on another one started on the same chip.
After each, every volume must read byte for byte as before the update, read apart from the restore's own checks. The
saves go to a store of the run's own. Nothing here is timed.
"""
import argparse
import gzip
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine  # noqa: E402

from zlktr_services import unit  # noqa: E402
from zlktr_services.delivery import device, flashroot, remote  # noqa: E402
from zlktr_services.util import store  # noqa: E402
from zlktr_services.util.errors import Refused, require  # noqa: E402
from zlktr_services.util.render import shell  # noqa: E402


CUT = 'the write was cut half way'


def volumes(names):
    """{name: sha256} of the flash root's volumes, or None for one an interrupted update left unreadable."""
    found, use = device.running(located=True)['ubi'], flashroot.tools()
    unit.run(shell(use['ubiattach'], '-m', found.number, '-d', 0), timeout=300)
    try:
        return {name: None if unit.text(f'cat /sys/class/ubi/ubi0_{i}/upd_marker') == '1' else flashroot.volume_hash(f'/dev/ubi0_{i}')
                for i, name in enumerate(names)}
    finally:
        unit.run(shell(use['ubidetach'], '-m', found.number), timeout=120)


def fail(entry, then):
    """Update from `entry`, its volume's write cut half way and `then()` called there. The save's directory."""
    whole = unit.run

    def run(command, *args, **options):
        words = command.split()
        if not (words[0].endswith('/ubiupdatevol') and words[1:2] == ['/dev/ubi0_0']):
            return whole(command, *args, **options)
        tool, node, image = words
        size = int(unit.text('wc -c < ' + shell(image)))
        whole(f'head -c {size // 2} {shell(image)} | {shell(tool, node, "-s", size, "-")}', timeout=600, check=False)
        require(unit.text('cat /sys/class/ubi/ubi0_0/upd_marker') == '1', 'the write was not left half done')
        then()
        raise unit.Unreachable(CUT)
    with patch.object(unit, 'run', run):
        try:
            flashroot.update(entry)
        except Refused as failed:
            require(CUT in str(failed), f'the update failed before its cut: {failed}')
            print(f'the update failed as it should: {failed}', flush=True)
            saved = max((store.store() / 'flashroot').iterdir())
            require(f'xs flashroot restore {saved}' in str(failed), 'the failure does not name its way back')
            image = flashroot.system_volume(entry)[0]
            require((saved / 'system.bin').read_bytes()[:len(image)] != image, 'the chip already held the image: name another')
            return saved
    raise SystemExit('the update passed although its write was cut')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--initrd', type=Path, required=True)
    parser.add_argument('--chip', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--wait', type=int, default=600, help='seconds to wait for a place on the emulator')
    parser.add_argument('--emulator', metavar='TAG', help="the build store's emulator/TAG (else ZLKTR_EMU, its executable)")
    parser.add_argument('image', type=Path)
    args = parser.parse_args()
    names = [v['name'] for v in flashroot.system_volume(args.image)[2]['volumes']]
    command, results = machine.emulator(args.emulator), {}
    with tempfile.TemporaryDirectory(prefix='xs-flashroot.') as directory:
        chip, own = Path(directory) / 'chip.cells', Path(directory) / 'store'
        own.mkdir()
        with (gzip.open if args.chip.suffix == '.gz' else open)(args.chip, 'rb') as cells, open(chip, 'wb') as copy:
            shutil.copyfileobj(cells, copy)

        def on(name, work):
            """`work(stop)` on a machine started on the chip."""
            console = args.out.with_name(f'{args.out.name}.{name}.console.log')
            with machine.started(command, args.kernel, args.initrd, console, chip, args.wait) as (port, stop):
                # the launcher took its place in this machine's store; the saves are the run's own
                with patch.object(unit, 'ssh', lambda named=False, fresh=False: machine.ssh(port)), \
                        patch.dict(os.environ, {store.STORE_VARIABLE: str(own)}):
                    require(remote.target() == 'emulator', 'the run writes a chip: only an emulated one')
                    return work(stop)

        def restored(case, before, saved):
            flashroot.restore(saved)
            after = volumes(names)
            require(after == before, f'{case}: the volumes are {after}, not {before}')
            results[case] = dict(before=before, after=after)
            print(f'{case}: every volume reads as before the update', flush=True)

        def first(stop):
            before = volumes(names)
            require(None not in before.values(), 'the chip starts with an interrupted update')
            require(unit.text('command -v pidof || true'), 'the recovery image has no pidof: a restore could not see a write left running')
            saved = fail(args.image, lambda: None)
            broken = volumes(names)
            require(broken == before | {names[0]: None}, f'after the cut the volumes are {broken}')
            restored('cut', before, saved)
            return before, fail(args.image, stop)
        before, saved = on('first', first)
        on('second', lambda stop: restored('lost', before, saved))
    args.out.write_text(json.dumps(dict(status='passed', emulator=args.emulator, kernel=str(args.kernel), initrd=str(args.initrd),
                                        chip=str(args.chip), image=str(args.image), cases=results), indent=2) + '\n')
    print('passed: both failed updates undone byte for byte')


if __name__ == '__main__':
    main()
