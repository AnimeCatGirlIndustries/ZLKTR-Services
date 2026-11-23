#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# mii-read built in the stock container (the stock image's compiler, GCC 4.9.4, no C library):
# /src is this directory, /out takes mii-read and build.txt. A static ARM executable with no
# interpreter and no dynamic section.
set -eu
test ! -e /out/mii-read
arm-linux-gnueabi-gcc -march=armv7-a -marm -msoft-float -Os -static -nostdlib -ffreestanding \
    -fno-builtin -fno-stack-protector -fno-pie -Wall -Wextra -Werror -Wl,--build-id=none -Wl,-e,_start \
    -o /out/mii-read /src/mii_read.c
arm-linux-gnueabi-strip /out/mii-read
if arm-linux-gnueabi-readelf -l /out/mii-read | grep -q -E 'INTERP|DYNAMIC'; then
    echo 'mii-read is not a static executable' >&2
    exit 1
fi
{
    arm-linux-gnueabi-gcc --version | head -1
    arm-linux-gnueabi-readelf -h /out/mii-read | grep -E 'Class|Machine|Type|Entry'
} > /out/build.txt
