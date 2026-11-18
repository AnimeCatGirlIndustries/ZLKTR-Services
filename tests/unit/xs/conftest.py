# SPDX-License-Identifier: GPL-3.0-only
"""Every test of the package runs against a store of its own, never this machine's."""
from pathlib import Path
import sys

import pytest

XS = [sys.executable, '-m', 'xzii_services.cli']


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    path = tmp_path / 'store'
    monkeypatch.setenv('XS_STORE', str(path))
    monkeypatch.delenv('XZII_HOLDER', raising=False)
    return Path(path)
