#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Start SSH only after factory startup and capture. The address is the factory program's, by DHCP.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
test -f /run/observe/startup-complete
test -f /run/observe/frozen
test "$(wc -l < /proc/mtd)" -eq 1
ifconfig lo 127.0.0.1 up
# Password auth and forwarding switches are absent from this static binary.
dropbear -R -E -m -p 22 -P /run/dropbear.pid -D /root/.ssh -K 30 -T 3 2>/run/observe/ssh.log
touch /run/observe/ready
echo 'observe: factory startup and capture ended; SSH ready' >/dev/console
