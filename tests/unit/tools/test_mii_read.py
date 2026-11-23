# SPDX-License-Identifier: GPL-3.0-only
"""mii-read's argument parsing, compiled for this machine and called; and that its source cannot write.

The executable itself runs only on ARM: build.sh makes it, and what it reads needs the unit's driver.
"""
import ctypes
from pathlib import Path
import shutil
import subprocess

import pytest

SOURCE = Path(__file__).resolve().parents[3] / 'tools/mii_read/mii_read.c'


@pytest.fixture(scope='module')
def lib(tmp_path_factory):
    compiler = shutil.which('cc')
    assert compiler, "mii-read's host test needs a C compiler (cc)"
    library = tmp_path_factory.mktemp('mii') / 'mii.so'
    subprocess.run([compiler, '-shared', '-fPIC', '-DMII_READ_HOST', '-Wall', '-Wextra', '-Werror',
                    '-o', str(library), str(SOURCE)], check=True)
    loaded = ctypes.CDLL(str(library))
    loaded.mii_number.argtypes = [ctypes.c_char_p]
    loaded.mii_number.restype = ctypes.c_int
    return loaded


@pytest.mark.parametrize('text, value', [
    ('0', 0), ('2', 2), ('31', 31), ('0x0', 0), ('0x1f', 31), ('0X1F', 31), ('007', 7),
    ('32', -1), ('0x20', -1), ('', -1), ('0x', -1), ('-1', -1), ('1a', -1), ('x', -1), ('99999999999', -1),
])
def test_numbers(lib, text, value):
    assert lib.mii_number(text.encode()) == value


def test_the_source_has_no_write():
    text = SOURCE.read_text()
    assert 'SIOCSMIIREG' not in text and '0x8949' not in text.lower()
    assert 'NR_IOCTL' in text and text.count('SIOCGMII') >= 2
