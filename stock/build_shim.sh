#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# The shim (shim.S, shim.c) built in the stock container: /recipe is this directory, /out takes
# shim.bin. Linked at two addresses; the two images must be the same bytes, or something in it
# depends on where it runs.
set -eu
test ! -e /out/shim.bin
work=$(mktemp -d)
flags='-march=armv7-a -marm -msoft-float -mno-unaligned-access -Os -fpie -fvisibility=hidden
       -ffreestanding -fno-builtin -fno-common -fno-stack-protector -fno-tree-loop-distribute-patterns
       -Wall -Wextra -Werror -DSHIM_TARGET'
for base in 0x0 0x12340000; do
    arm-linux-gnueabi-gcc $flags -nostdlib -Wl,--build-id=none -Wl,-T,/recipe/shim.lds \
        -Wl,--defsym=BASE=$base -o "$work/shim-$base.elf" /recipe/shim.S /recipe/shim.c
    arm-linux-gnueabi-objcopy -O binary -j .shim "$work/shim-$base.elf" "$work/shim-$base.bin"
done
cmp "$work/shim-0x0.bin" "$work/shim-0x12340000.bin"
test "$(wc -c < "$work/shim-0x0.bin")" -eq 8192
# No relocation may be left for a loader that does not exist.
if arm-linux-gnueabi-readelf -r "$work/shim-0x0.elf" | grep -q R_ARM; then
    echo 'the shim has relocations' >&2
    exit 1
fi
cp "$work/shim-0x0.bin" /out/shim.bin
