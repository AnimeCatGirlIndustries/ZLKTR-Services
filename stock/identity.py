# SPDX-License-Identifier: GPL-3.0-only
"""The name a running image answers to: `xzii.image=<id>` on its kernel command line.

One function for every route an image takes to the unit (a TFTP boot of a bundle, a kexec
load), so the same kernel, tree and root give the same id. What records carry it:
docs/components/bench/spec/utility-image.md, "Which image is running".
"""
import hashlib
import json

WORD = 'xzii.image='
ROLES = ('kernel', 'tree', 'root')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def image_id(kernel, tree, root):
    """Twelve hex digits over the SHA256 of the kernel image, the device tree as built and the root image."""
    hashes = dict(zip(ROLES, (sha256(kernel), sha256(tree), sha256(root)), strict=True))
    return sha256(json.dumps(hashes, sort_keys=True).encode())[:12]
