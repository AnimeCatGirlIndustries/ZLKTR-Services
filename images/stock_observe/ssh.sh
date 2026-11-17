#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Enable the bench interface and SSH only after factory startup and capture.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
test -f /run/observe/startup-complete
test -f /run/observe/frozen
test "$(wc -l < /proc/mtd)" -eq 1
network=$(/usr/libexec/observe-network "$(cat /proc/cmdline)")
set -- $network
address=$1
netmask=$2
ifconfig lo 127.0.0.1 up
ifconfig eth0 up
ifconfig eth0:99 "$address" netmask "$netmask" up
# Factory DHCP/AutoIP keeps the primary address. The bench alias begins only
# after the observation window, and survives later primary-address changes.
(
    while :; do
        ifconfig eth0:99 "$address" netmask "$netmask" up
        sleep 2
    done
) >/run/observe/network.log 2>&1 &
# Password auth and forwarding switches are absent from this static binary.
dropbear -R -E -m -p 22 -P /run/dropbear.pid -D /root/.ssh -K 30 -T 3 2>/run/observe/ssh.log
touch /run/observe/ready
echo 'observe: factory startup and capture ended; SSH ready' >/dev/console
