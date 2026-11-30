# SPDX-License-Identifier: GPL-3.0-only
"""The one hash every record, check and comparison in xs uses: SHA-256, as lowercase hex."""
import hashlib


def sha256(data):
    """The hex SHA-256 of bytes in memory."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    """The hex SHA-256 of a file, read in pieces so a partition image is never held whole."""
    digest = hashlib.sha256()
    with open(path, 'rb') as source:
        while block := source.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()
