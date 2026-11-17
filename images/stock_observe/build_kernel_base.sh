#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# The base profile's kernel: the vendor tree and configuration, the host-tool compatibility edits
# (build_compat.py) and kernel-base.config; no instrumentation patch. Inputs as build_kernel.sh.
set -eu
test -f /vendor/Makefile
test ! -e /out/zImage
mkdir -p /work/linux
cp -a /vendor/. /work/linux/
cd /work/linux
cp .config /work/vendor.config
make mrproper
python3 /recipe/build_compat.py /work/linux /out
cp /work/vendor.config .config
python3 - <<'PY'
from pathlib import Path
import re
p = Path('.config')
original = p.read_text()
for line in Path('/recipe/kernel-base.config').read_text().splitlines():
    m = re.match(r'(?:# )?(CONFIG_[A-Z0-9_]+)(?:=| is not set)', line)
    if m:
        original = re.sub(r'^(?:# )?' + m[1] + r'(?:=.*| is not set)$', '', original, flags=re.M)
        original += '\n' + line
p.write_text(original)
PY
yes '' | make oldconfig
cp .config /out/kernel.config
exec sh /recipe/finish_kernel.sh
