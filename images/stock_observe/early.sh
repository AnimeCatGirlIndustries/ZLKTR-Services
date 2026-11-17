#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Called after factory udev/filesystem setup, before rc.local and the player.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mkdir -p /run
mount -t tmpfs -o size=128m,mode=0755 tmpfs /run
mkdir -p /run/observe /etc/dropbear /root/.ssh /sys/kernel/debug
mount -t debugfs debugfs /sys/kernel/debug
hostname xz-stock-observe
# A kernel with a flash device is the wrong observation profile. Fail before
# starting the factory application or any network-accessible service.
if [ "$(wc -l < /proc/mtd)" -ne 1 ]; then
    echo 'observe: refusing startup: physical MTD device is present' >/dev/console
    exit 1
fi
trace=/sys/kernel/debug/tracing
echo 0 > "$trace/tracing_on"
cat "$trace/trace" > /run/observe/kernel-initial.trace
# Changing the trace clock resets its buffer: retain early kernel events first.
echo global > "$trace/trace_clock"
echo 16384 > "$trace/buffer_size_kb"
echo 0 > "$trace/options/overwrite"
echo 1 > "$trace/events/xz_observe/enable"
echo 1 > "$trace/tracing_on"
cat /proc/cmdline > /run/observe/cmdline
uname -a > /run/observe/uname
cp /etc/observe/build-id /run/observe/build-id
touch /run/observe/trace-ready
echo 'observe: startup tracing ready; SSH deferred until startup capture ends' >/dev/console
