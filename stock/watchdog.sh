#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# The first thing /init runs, before the factory's init. Loader B starts the SoC's watchdog before
# it jumps (60 s), and a kernel of ours that had it open leaves it running at a kexec (128 s); once
# started it cannot be stopped. The 3.0 driver services it only while its device is open, and
# nothing in the factory software opens it: without this the unit resets within a minute of such a
# start. BusyBox's watchdog holds the device and services it; when it is killed at shutdown, or the
# root hangs, the reset comes and the unit is back at stock loader A.
#
# Whether it runs is the shim's to say: it reads the watchdog's control register before it enters
# the kernel and adds xzii.watchdog=1 to the command line when it is running (shim.c). After stock
# loader A there is no shim and no such word, whatever else its line carries: the watchdog is off
# there and stays off, since opening the device would start it.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mount -t proc proc /proc || exit 0
line=" $(cat /proc/cmdline) "
umount /proc
case "$line" in
    *' xzii.watchdog=1 '*) ;;
    *) exit 0 ;;
esac
# /dev is the root's static directory until udev runs.
[ -e /dev/watchdog ] || mknod /dev/watchdog c 10 130
exec watchdog -T 60 -t 10 /dev/watchdog
