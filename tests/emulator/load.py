#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the production load path against an already running emulator.

Only SSH routing is replaced: the QEMU forward substitutes for router DNS. Image admission,
RAM upload/readback, kexec and boot identity verification are the production implementation.
The caller owns QEMU and its NAND baseline.
"""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from zlktr_services import unit
from zlktr_services.delivery import kexec, remote
from zlktr_services.image import payload
from zlktr_services.util.hashing import sha256

# Of the host's time, for an image to answer after its load: kexec.py's own limit is for the controller, and an
# emulated one is slower the more runs beside it
START_SECONDS = 900


def loads(port, images):
    """Load each image in turn on the emulated machine at `port` with the production path; each must come back as a
    recovery image with a new boot id and a clean runtime. Returns one record per load."""
    ssh = ['ssh', '-S', 'none', '-p', str(port), *unit.OPTIONS, 'root@127.0.0.1']
    results = []
    with patch.object(unit, 'ssh', lambda named=False, fresh=False: ssh), patch.object(kexec, 'START_SECONDS', START_SECONDS):
        if remote.target() != 'emulator':
            raise ValueError('load regression requires the QEMU XDJ-XZ model')
        for path in images:
            image = payload.read(path)
            before = unit.text('cat /proc/sys/kernel/random/boot_id')
            review = kexec.plan(image.data)
            known = kexec.address()
            if not review['ready']:
                raise ValueError(review['blockers'])
            command_line = kexec.load(image.data)
            after = unit.text('cat /proc/sys/kernel/random/boot_id')
            if before == after or 'recovery' not in command_line.split():
                raise ValueError('recovery did not restart')
            unclean = [] if kexec.supervised() else kexec.clean_runtime()
            if unclean:
                raise ValueError(f'target recovery is not clean: {"; ".join(unclean)}')
            # the unit's address reached the new kernel through its tree, where its FEC driver reads it
            carried = kexec.in_tree()
            if known is not None and carried != known:
                raise ValueError('the new kernel\'s tree does not carry the unit\'s address')
            invalid = unit.text("dmesg 2>/dev/null | grep -c 'Invalid MAC address'; true")
            results.append(dict(sha256=sha256(image.data), image_id=image.image_id, boot_id_changed=True, clean_runtime=True,
                                hand_over=review['hand_over'], command_line=command_line, address_in_tree=carried is not None and carried == known,
                                invalid_mac_lines=invalid, addr_assign_type=unit.text('cat /sys/class/net/eth0/addr_assign_type 2>/dev/null; true')))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('images', nargs='+', type=Path)
    args = parser.parse_args()
    results = loads(args.port, args.images)
    args.out.write_text(json.dumps(dict(status='passed', transport='QEMU SSH forward; router DNS not tested', loads=results), indent=2) + '\n')


if __name__ == '__main__':
    main()
