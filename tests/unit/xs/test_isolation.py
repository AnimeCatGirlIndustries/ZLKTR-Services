# SPDX-License-Identifier: MIT
"""A unit test and its subprocesses must never use the developer's stores."""
import os


def test_test_environment(tmp_path):
    assert os.environ['XS_STORE'] == str(tmp_path / 'store')
    assert os.environ['ZLKTR_BUILD_DIR'] == str(tmp_path / 'build')
