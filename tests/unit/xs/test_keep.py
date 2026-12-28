# SPDX-License-Identifier: MIT
"""A kept file is on the disk whole before its name says so, and an earlier one stands until then."""
import errno
import os

import pytest

from zlktr_services.util import keep

SYNC = keep._sync             # the real one: the tests' own store does without


def test_the_bytes_then_the_name_then_the_directory_reach_the_disk(tmp_path, monkeypatch):
    path, seen = tmp_path / 'save.bin', []
    monkeypatch.setattr(keep, '_sync', lambda fd: seen.append(('sync', 'directory' if os.path.isdir(f'/dev/fd/{fd}') else os.fstat(fd).st_size)))
    replace = os.replace
    monkeypatch.setattr(os, 'replace', lambda a, b: (seen.append(('name', b.name)), replace(a, b)))
    assert keep.whole(path, b'x' * 5000) == path
    assert seen == [('sync', 5000), ('name', 'save.bin'), ('sync', 'directory')] and path.read_bytes() == b'x' * 5000
    assert not path.with_name('save.bin.new').exists()


def test_a_disk_that_fails_leaves_the_earlier_file(tmp_path, monkeypatch):
    path = tmp_path / 'record.json'
    keep.whole(path, b'earlier')

    def fails(fd):
        raise OSError('the disk is full')
    monkeypatch.setattr(keep, '_sync', fails)
    with pytest.raises(OSError, match='full'):
        keep.whole(path, b'later')
    assert path.read_bytes() == b'earlier'


def test_a_kept_file_is_replaced_and_takes_its_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(keep, '_sync', SYNC)
    path = tmp_path / 'entry'
    keep.whole(path, b'one', 0o444)
    assert path.stat().st_mode & 0o777 == 0o444
    keep.whole(path, b'two')
    assert path.read_bytes() == b'two'


def test_a_read_only_file_a_dead_command_left_is_no_obstacle(tmp_path):
    left = tmp_path / 'save.bin.new'
    left.write_bytes(b'half')
    left.chmod(0o444)
    assert keep.whole(tmp_path / 'save.bin', b'all of it').read_bytes() == b'all of it'


def test_a_disk_error_is_not_taken_for_a_filesystem_without_the_full_sync(tmp_path, monkeypatch):
    def fails(number):
        def call(fd, what):
            raise OSError(number, os.strerror(number))
        return call
    monkeypatch.setattr(keep, '_sync', SYNC)
    monkeypatch.setattr(keep.fcntl, 'F_FULLFSYNC', 51, raising=False)
    monkeypatch.setattr(keep.fcntl, 'fcntl', fails(errno.EIO))
    with pytest.raises(OSError, match=os.strerror(errno.EIO)):
        keep.whole(tmp_path / 'a', b'x')
    monkeypatch.setattr(keep.fcntl, 'fcntl', fails(errno.ENOTSUP))
    keep.whole(tmp_path / 'a', b'x')
