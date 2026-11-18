# SPDX-License-Identifier: GPL-3.0-only
"""The controller's NAND as a file: its geometry, and data packed into it with the controller's own error correction."""
PAGE_DATA = 2048
PAGE_SPARE = 64
PAGE_RAW = PAGE_DATA + PAGE_SPARE
PAGES_PER_BLOCK = 64
BLOCKS = 2048
SIZE = BLOCKS * PAGES_PER_BLOCK * PAGE_RAW
