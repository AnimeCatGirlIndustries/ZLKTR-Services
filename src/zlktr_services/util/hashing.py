# SPDX-License-Identifier: MIT
"""The one hash every record, check and comparison in xs uses: SHA-256, as lowercase hex."""
import hashlib


def sha256(data):
    """The hex SHA-256 of bytes in memory."""
    return hashlib.sha256(data).hexdigest()
