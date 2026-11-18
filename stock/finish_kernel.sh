#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
set -eu
cd /work/linux
export KBUILD_BUILD_USER=xzii KBUILD_BUILD_HOST=stock-observe
export KBUILD_BUILD_TIMESTAMP='Mon Nov 16 00:00:00 UTC 2026' KBUILD_BUILD_VERSION=1
arm-linux-gnueabi-gcc --version > /out/compiler.txt
make -j"${JOBS:-8}" zImage modules
make INSTALL_MOD_STRIP=1 INSTALL_MOD_PATH=/out/modules modules_install
cp arch/arm/boot/zImage vmlinux System.map Module.symvers /out/
arm-linux-gnueabi-size vmlinux > /out/kernel-size.txt
arm-linux-gnueabi-readelf -h vmlinux > /out/kernel-elf.txt
