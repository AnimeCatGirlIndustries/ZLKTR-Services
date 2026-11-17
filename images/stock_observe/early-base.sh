#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# The base profile's one added step, after the factory "filesystems" step and before rc.local
# starts the factory application: bring the network up as the factory's own initramfs does,
# add the bench address, and start key-only SSH. Every step stands alone: a failure of one
# does not stop the next, and nothing here gates the application.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mkdir -p /run /etc/dropbear /root/.ssh
mount -t tmpfs -o size=16m,mode=0755 tmpfs /run
hostname xz-stock-base
cat /proc/cmdline > /run/base-cmdline
uname -a > /run/base-uname
# A kernel built with the observation hooks (kernel.config): record the bus events from here, before
# the application's first exchange. The buffer does not overwrite: a full one keeps the first
# exchanges, and a capture over SSH empties it between steps. A kernel without them has no such directory.
# the kernel log with its times, so the dmesg beside a capture can be laid against the trace (USB hub messages)
[ -w /sys/module/printk/parameters/time ] && echo Y > /sys/module/printk/parameters/time
mkdir -p /sys/kernel/debug
mount -t debugfs debugfs /sys/kernel/debug 2>/dev/null
trace=/sys/kernel/debug/tracing
if [ -d "$trace/events/xz_observe" ]; then
    echo 0 > "$trace/tracing_on"
    echo global > "$trace/trace_clock"
    echo 65536 > "$trace/buffer_size_kb"
    echo 0 > "$trace/options/overwrite"
    echo 1 > "$trace/events/xz_observe/enable"
    # During the start two repeating kinds are left out, or the drain below falls behind (measured on
    # the unit: it kept up with a third of everything): the application's own copy of each frame it
    # sends (kind 2; the frame is recorded again on the wire) and the two ioctls made around every
    # transfer (0x80017006, 0x40107000). Every other ioctl, the set-up ones, is kept. capture.py
    # removes both filters for the captures after the start.
    echo 'kind != 2' > "$trace/events/xz_observe/xz_bus/filter"
    echo 'cmd != 2147577862 && cmd != 1074819072' > "$trace/events/xz_observe/xz_config/filter"
    echo 1 > "$trace/tracing_on"
    echo 'early step: bus tracing on' > "$trace/trace_marker"
    echo 'base: bus tracing on before the factory application' >/dev/console
    # The start, whole: the buses carry about 12,000 events a second, which fills any buffer the
    # RAM allows before the application has loaded. So the trace is drained as it is made, to the
    # RAM disk, by the fourth core (idle, and kept from the application by isolcpus), until
    # START_UNTIL seconds of uptime; then recording stops with the buffer empty, for capture.py.
    START_UNTIL=120
    d=/dev/shm/capture
    mkdir -p $d
    (
        taskset 0x8 sh -c "echo \$\$ > $d/start.pid; exec cat $trace/trace_pipe" | taskset 0x4 nice -n 19 gzip -1 > $d/start.body.gz &
        while [ "$(cut -d. -f1 /proc/uptime)" -lt $START_UNTIL ]; do sleep 1; done
        echo 'start end: drained to the RAM disk' > "$trace/trace_marker"
        sleep 1
        echo 0 > "$trace/tracing_on"
        # what is still in the buffer is part of the start: drain it all before stopping the reader
        waited=0
        while [ $waited -lt 600 ]; do
            left=0
            for c in $trace/per_cpu/cpu*; do left=$((left + $(awk '/^entries:/ {print $2}' $c/stats))); done
            [ "$left" -eq 0 ] && break
            sleep 2; waited=$((waited + 2))
        done
        sleep 2
        kill "$(cat $d/start.pid)"
        wait
        {
            echo "# label: start"
            echo "# what was done: power on, nothing touched; drained from the early step to $START_UNTIL s of uptime"
            echo "# buffer: $(cat $trace/buffer_size_kb) kB a core, drained as it filled, not overwritten when full; $left entries undrained after ${waited} s"
            echo "# left out during the start: xz_bus kind 2, xz_config cmd 0x80017006 and 0x40107000"
            echo "# image: $(cat /etc/observe/build-id)  kernel: $(uname -r)  uptime: $(cut -d' ' -f1 /proc/uptime)"
            echo "# clock: $(cat $trace/trace_clock)  (the bracketed one; seconds.microseconds)"
            echo "# bytes: as the driver handed them to the SPI core, before the reversal of each four bytes"
            echo "# devices: $(ls /dev | grep subucom | tr '\n' ' ')"
            for c in $trace/per_cpu/cpu*; do echo "# $(basename $c): $(tr '\n' ' ' < $c/stats)"; done
        } | gzip -1 > $d/start.head.gz
        cat $d/start.head.gz $d/start.body.gz > $d/start.trace.gz
        rm -f $d/start.head.gz $d/start.body.gz $d/start.pid
        dmesg | gzip -1 > $d/start.dmesg.gz
        echo > "$trace/trace"
        echo 0 > "$trace/events/xz_observe/xz_bus/filter"
        echo 0 > "$trace/events/xz_observe/xz_config/filter"
        touch $d/start.done
        echo 'base: the start capture is on the RAM disk' >/dev/console
    ) >/dev/null 2>&1 &
fi
ifconfig lo 127.0.0.1 up
ifconfig eth0 up
network=$(/usr/libexec/observe-network "$(cat /proc/cmdline)") && {
    set -- $network
    ifconfig eth0:99 "$1" netmask "$2" up
    # the factory program manages the primary address; the bench alias is put back if it goes
    ( while :; do ifconfig eth0:99 "$1" netmask "$2" up; sleep 2; done ) >/dev/null 2>&1 &
}
dropbear -R -E -m -p 22 -P /run/dropbear.pid -D /root/.ssh -K 30 -T 3 2>/run/base-ssh.log
if [ "$(wc -l < /proc/mtd)" -ne 1 ] && [ ! -e /etc/observe/shipped-kernel ]; then
    # a rebuilt kernel with a flash device is the wrong profile: SSH stays, the application does not start.
    # The stock profile (the shipped kernel binary) has the driver and says so with this file
    chmod -x /root/pdj/apl_start
    echo 'base: physical MTD device present; application not started' >/dev/console
fi
echo 'base: SSH started before the factory application' >/dev/console
# what the network and the SSH server look like, on the console, for a boot nobody can log in to
( sleep 4
  { echo 'base: state after 4 s'; ifconfig eth0 2>&1 | head -3; ifconfig eth0:99 2>&1 | head -2
    ps | grep '[d]ropbear'; cat /run/base-ssh.log 2>/dev/null | tail -5; cat /proc/sys/kernel/random/entropy_avail
  } >/dev/console 2>&1
  sleep 50
  { echo 'base: state after a minute'; ifconfig eth0 2>&1 | grep -E 'RX packets|TX packets'; ifconfig eth0:99 2>&1 | grep inet
    ps | grep '[d]ropbear'; cat /run/base-ssh.log 2>/dev/null | tail -8; cat /proc/sys/kernel/random/entropy_avail
    grep -E 'fec|eth' /proc/interrupts | head -3
  } >/dev/console 2>&1 ) &
