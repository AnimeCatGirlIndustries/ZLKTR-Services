# SPDX-License-Identifier: GPL-3.0-only
"""pytest's temporary directories go on the PMD volume beside the other caches, not the internal disk: the loader
and slot tests build whole-partition fakes, and pytest keeps its last three runs (about 1 GB each)."""
import copy
import json
import os
from pathlib import Path

from loaderkit import CONTRACT, make_loader
import pytest

CACHES = Path('/Volumes/PMD/.cache')
if CACHES.is_dir():
    (CACHES / 'pytest-tmp').mkdir(exist_ok=True)
    os.environ.setdefault('PYTEST_DEBUG_TEMPROOT', str(CACHES / 'pytest-tmp'))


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
def published(tmp_path, monkeypatch):
    """A loader store holding build b1 (loader 4422dbd0's contract); returns the record a package names it by."""
    from xzii_services.image import loader
    monkeypatch.setattr(loader, 'STORE', tmp_path / 'loader-store')
    built = make_loader(tmp_path / 'loader-store' / 'b1')
    return {'build_id': 'b1', 'sha256': json.loads((built / 'manifest.json').read_text())['contract']['sha256']}
