#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# The first thing /init runs, before the factory's init. Loader B starts the SoC's watchdog before
# it jumps (60 s), and our kernel leaves it running at a kexec (128 s); once started it cannot be
# stopped. The 3.0 driver services it only while its device is open, and nothing in the factory
# software opens it: without this the unit resets within a minute of either start. BusyBox's
# watchdog holds the device and services it; when it is killed at shutdown, or the root hangs, the
# reset comes and the unit is back at stock loader A.
#
# After stock loader A the watchdog is off and stays off: opening the device would start it. The
# routes that leave it running are the ones that name themselves on the command line
# (xzii.source=, from loader B and from `xs load`); loader A's line has no such word.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mount -t proc proc /proc || exit 0
line=" $(cat /proc/cmdline) "
umount /proc
case "$line" in
    *' xzii.source='*) ;;
    *) exit 0 ;;
esac
# /dev is the root's static directory until udev runs.
[ -e /dev/watchdog ] || mknod /dev/watchdog c 10 130
exec watchdog -T 60 -t 10 /dev/watchdog
