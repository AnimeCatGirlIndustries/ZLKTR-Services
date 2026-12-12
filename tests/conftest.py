# SPDX-License-Identifier: MIT
"""Keep concurrent checkouts independent. Only failures need temporary files after a test."""
import copy
import json
import os
from pathlib import Path

from loaderkit import CONTRACT, make_loader
import pytest

ROOT = Path(__file__).resolve().parents[1] / '.cache' / 'pytest-tmp'
ROOT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault('PYTEST_DEBUG_TEMPROOT', str(ROOT))


@pytest.fixture
def loader(tmp_path):
    """A loader build with loader 4422dbd0's contract, for packaging."""
    return make_loader(tmp_path / 'loader-build')


@pytest.fixture
def contract():
    """A loader contract with loader 4422dbd0's values, to change."""
    return copy.deepcopy(CONTRACT)


@pytest.fixture
def loader_build():
    """make_loader, for a test that makes builds of its own."""
    return make_loader


@pytest.fixture
def published(tmp_path, monkeypatch, contract):
    """A loader store holding build b1 (loader 4422dbd0's contract); returns the record a package names it by."""
    from xzii_services.image import loader
    monkeypatch.setattr(loader, 'STORE', tmp_path / 'loader-store')
    built = make_loader(tmp_path / 'loader-store' / 'b1', contract)
    return {'build_id': 'b1', 'sha256': json.loads((built / 'manifest.json').read_text())['contract']['sha256']}
