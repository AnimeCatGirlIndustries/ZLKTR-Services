#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
set -eu
test -e /run/observe/trace-ready
if [ "${1:-}" != --run ]; then
    case " $(cat /proc/cmdline) " in
        *' xzii.observe.app=0 '*)
            echo 'observe: explicitly held; player and SSH remain off'; exit 0 ;;
    esac
fi
mkdir /run/observe/started 2>/dev/null || exit 1
trace=/sys/kernel/debug/tracing
echo 0 > "$trace/tracing_on"
cat "$trace/trace" > /run/observe/before-player.trace
echo > "$trace/trace"
echo 1 > "$trace/tracing_on"
echo 'factory apl_start begins' > "$trace/trace_marker"
if [ -r /sys/kernel/debug/usb/usbmon/0u ]; then
    head -c 16777216 /sys/kernel/debug/usb/usbmon/0u > /run/observe/usbmon.txt &
    echo $! > /run/observe/usbmon.pid
fi
# Keep a bounded opening window; a full CPU buffer stops recording instead of
# overwriting the first exchanges. Per-CPU statistics expose dropped records.
(
    sleep 30
    echo 0 > "$trace/tracing_on"
    for cpu in "$trace"/per_cpu/cpu*; do
        cat "$cpu/stats" > "/run/observe/$(basename "$cpu")-stats"
    done
    if [ -f /run/observe/usbmon.pid ]; then
        kill "$(cat /run/observe/usbmon.pid)" 2>/dev/null || true
    fi
    dmesg > /run/observe/dmesg
    touch /run/observe/frozen
) &
capture_pid=$!
# Factory script and rbp binary stay distinct: it configures the hub after
# launching rbp, so tracing must begin before the script, not at rbp attach.
status=0
/root/pdj/apl_start > /run/observe/application.log 2>&1 || status=$?
echo "$status" > /run/observe/startup-status
touch /run/observe/startup-complete
wait "$capture_pid"
/usr/sbin/observe-ssh > /run/observe/late-ssh.log 2>&1
