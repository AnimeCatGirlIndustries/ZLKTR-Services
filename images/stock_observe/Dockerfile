# SPDX-License-Identifier: GPL-3.0-only
# Separate from the mainline build. GCC 4.x is required by this vendor tree.
# docker build --platform linux/amd64 -t xzii-stock-kbuild images/stock_observe
ARG BASE=debian:bookworm-slim
FROM ${BASE}
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
    gcc libc6-dev make binutils perl bc cpio rsync python3 file kmod \
    util-linux curl ca-certificates xz-utils bzip2 patch \
    && rm -rf /var/lib/apt/lists/*
ARG GCC_URL=https://mirrors.edge.kernel.org/pub/tools/crosstool/files/bin/x86_64/4.9.4/x86_64-gcc-4.9.4-nolibc-arm-linux-gnueabi.tar.xz
ARG GCC_SHA256=df4bbafb808f6d55dbcb983904193a54a90825153a355e74717fff9a30161630
RUN curl -fsSL "$GCC_URL" -o /tmp/gcc.tar.xz \
    && echo "$GCC_SHA256  /tmp/gcc.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/gcc.tar.xz -C /opt && rm /tmp/gcc.tar.xz
ENV PATH=/opt/gcc-4.9.4-nolibc/arm-linux-gnueabi/bin:$PATH
ENV ARCH=arm CROSS_COMPILE=arm-linux-gnueabi-
RUN curl -fsSL https://archive.debian.org/debian/pool/main/m/mpfr4/libmpfr4_3.1.5-1_amd64.deb -o /tmp/libmpfr4.deb \
    && echo '95730a4709b898ffaf677f9b3ab6f6ebef5a96866589a8cf5f775448b3413a98  /tmp/libmpfr4.deb' | sha256sum -c - \
    && dpkg -i /tmp/libmpfr4.deb && rm /tmp/libmpfr4.deb \
    && echo 'int kernel_compiler_check;' | arm-linux-gnueabi-gcc -x c -c -o /tmp/compiler-check.o - \
    && rm /tmp/compiler-check.o
WORKDIR /work
