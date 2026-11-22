# SPDX-License-Identifier: GPL-3.0-only
"""pytest's temporary directories go on the PMD volume beside the other caches, not the internal disk: the loader
and slot tests build whole-partition fakes, and pytest keeps its last three runs (about 1 GB each)."""
import os
from pathlib import Path

CACHES = Path('/Volumes/PMD/.cache')
if CACHES.is_dir():
    (CACHES / 'pytest-tmp').mkdir(exist_ok=True)
    os.environ.setdefault('PYTEST_DEBUG_TEMPROOT', str(CACHES / 'pytest-tmp'))
