# SPDX-License-Identifier: MIT
"""The one way xs keeps a file that something later depends on: on the disk whole, or not there under its name. A save
of what is on the controller is kept so before anything is written over it."""
import errno
import fcntl
import os
from pathlib import Path


def _sync(fd):
    """The file's bytes on the disk itself: macOS's fsync leaves them in the drive's own memory, F_FULLFSYNC does not."""
    if hasattr(fcntl, 'F_FULLFSYNC'):
        try:
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except OSError as failure:                  # a filesystem without it: fsync is what there is
            if failure.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOTTY, errno.EINVAL):
                raise
    os.fsync(fd)


def names(directory):
    """The directory's names on the disk: a file made or replaced in it, or a directory made in it."""
    fd = os.open(directory, os.O_RDONLY)
    try:
        _sync(fd)
    finally:
        os.close(fd)


def whole(path, data, mode=None):
    """`data` (bytes) as the file `path`, replacing what is there only once all of it is on the disk. Returns when the
    name is there too."""
    path = Path(path)
    new = path.with_name(path.name + '.new')
    new.unlink(missing_ok=True)          # one a dead command left, perhaps read-only
    with open(new, 'wb') as file:
        file.write(data)
        file.flush()
        if mode is not None:
            os.fchmod(file.fileno(), mode)
        _sync(file.fileno())
    os.replace(new, path)
    names(path.parent)
    return path
