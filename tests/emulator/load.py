#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the production load path against an already leased, running emulator.

Only SSH routing is replaced: the QEMU forward substitutes for router DNS. Image admission,
RAM upload/readback, kexec and boot identity verification are the production implementation.
The caller owns QEMU, its NAND baseline and the emulator lease.
"""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from xzii_services import unit
from xzii_services.delivery import kexec, remote
from xzii_services.image import payload
from xzii_services.util.hashing import sha256


def loads(port, images, stop_deck=False):
    """Load each image in turn on the emulated machine at `port` with the production path; each must come back as a
    recovery image with a new boot id and a clean runtime. Returns one record per load."""
    ssh = ['ssh', '-S', 'none', '-p', str(port), *unit.OPTIONS, 'root@127.0.0.1']
    results = []
    with patch.object(unit, 'ssh', lambda named=False, fresh=False: ssh):
        if remote.target() != 'emulator':
            raise ValueError('load regression requires the QEMU XDJ-XZ model')
        for index, path in enumerate(images):
            image = payload.read(path)[0]
            before = unit.text('cat /proc/sys/kernel/random/boot_id')
            stop = stop_deck and index == 0
            review = kexec.plan(image.data, stop_deck=stop)
            known = kexec.address()
            if not review['ready']:
                raise ValueError(review['blockers'])
            command_line = kexec.load(image.data, stop_deck=stop)
            after = unit.text('cat /proc/sys/kernel/random/boot_id')
            if before == after or 'recovery' not in command_line.split():
                raise ValueError('recovery did not restart')
            if kexec.clean_runtime() or unit.text('pidof deck || true'):
                raise ValueError('target recovery is not clean')
            # the unit's address reached the new kernel through its tree, where its FEC driver reads it
            carried = kexec.in_tree()
            if known is not None and carried != known:
                raise ValueError('the new kernel\'s tree does not carry the unit\'s address')
            invalid = unit.text("dmesg 2>/dev/null | grep -c 'Invalid MAC address'; true")
            results.append(dict(sha256=sha256(image.data), image_id=image.image_id, boot_id_changed=True, clean_runtime=True,
                                stopped_deck=stop, command_line=command_line, address_in_tree=carried is not None and carried == known,
                                invalid_mac_lines=invalid, addr_assign_type=unit.text('cat /sys/class/net/eth0/addr_assign_type 2>/dev/null; true')))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stop-deck', action='store_true', help='quiesce an initial utility guest with disconnected storage')
    parser.add_argument('images', nargs='+', type=Path)
    args = parser.parse_args()
    results = loads(args.port, args.images, args.stop_deck)
    args.out.write_text(json.dumps(dict(status='passed', transport='QEMU SSH forward; router DNS not tested', loads=results), indent=2) + '\n')


if __name__ == '__main__':
    main()
