#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Container inputs: /vendor (read-only vendor tree), /recipe (this directory),
# /out (an isolated output directory). The source is copied into container RAM/disk.
set -eu
test -f /vendor/Makefile
test ! -e /out/zImage
if [ "${RESUME:-0}" = 1 ]; then
    cd /work/linux
    cmp .config /out/kernel.config
    cmp include/trace/events/xz_observe.h /recipe/xz_observe.h
else
    mkdir -p /work/linux
    cp -a /vendor/. /work/linux/
    cd /work/linux
    cp .config /work/vendor.config
    make mrproper
    python3 /recipe/instrument.py /work/linux /out
    python3 /recipe/build_compat.py /work/linux /out
    cp /work/vendor.config .config
python3 - <<'PY'
from pathlib import Path
import re
p = Path('.config')
original = p.read_text()
for line in Path('/recipe/kernel.config').read_text().splitlines():
    m = re.match(r'(?:# )?(CONFIG_[A-Z0-9_]+)(?:=| is not set)', line)
    if m:
        original = re.sub(r'^(?:# )?' + m[1] + r'(?:=.*| is not set)$', '', original, flags=re.M)
        original += '\n' + line
p.write_text(original)
PY
fi
# oldconfig supplies defaults for any newly visible dependent options.
yes '' | make oldconfig
cp .config /out/kernel.config
exec sh /recipe/finish_kernel.sh
