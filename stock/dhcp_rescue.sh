#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# The capture root's DHCP rescue, started by early.sh after dropbear, in the background.
#
# The stock program asks DHCP for eth0's address once; if that fails it takes a link-local address
# (169.254.0.0/16) for good and never asks again. The vendor 3.0 FEC driver can lose the DHCP offers
# in a race at link-up (its receive poll and its restart share no lock), and then the image comes up
# where nothing finds it. This step waits for the stock program's own DHCP to end. If eth0 then has an
# address outside 169.254.0.0/16 it does nothing. If it has only a link-local one, it asks DHCP itself,
# every 10 s until a lease, and puts the lease beside the stock program's address on eth0:9 (an alias far
# from the first ones AutoIP takes), removing nothing: the stock program keeps the address it chose, and SSH gains a way in. It sends the hostname
# xdj-xz, by which xs finds the controller.
#
# The same file is udhcpc's script (-s): called with an event as its argument, it does only that.
# Each try and event is logged to /run/capture-dhcp.log.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
LOG=/run/capture-dhcp.log
CONSOLE=/dev/console
SELF=/usr/sbin/capture-dhcp-rescue
IFACE=eth0
ALIAS=eth0:9

note() {
    echo "$(cut -d' ' -f1 /proc/uptime) $*" >> "$LOG"
}

# eth0's IPv4 addresses, its aliases' included, one a line
addresses() {
    ifconfig 2>/dev/null | awk -v ifc="$IFACE" '
        /^[^ \t]/ { split($1, part, ":"); on = (part[1] == ifc) }
        on && /inet addr:/ { sub(/.*inet addr:/, ""); print $1 }'
}

case "${1:-}" in
bound|renew)
    # $ip, $subnet and $router come from udhcpc
    ifconfig "$ALIAS" "$ip" netmask "${subnet:-255.255.255.0}" up
    note "udhcpc $1: $ip netmask ${subnet:-255.255.255.0} on $ALIAS"
    gateway=${router%% *}
    if [ -n "$gateway" ] && ! route -n | awk '$1 == "0.0.0.0" { found = 1 } END { exit !found }'; then
        route add default gw "$gateway"
        note "default route via $gateway"
    fi
    exit 0
    ;;
deconfig|leasefail|nak)
    # nothing removed: the stock program's address stays as it is
    note "udhcpc $1"
    exit 0
    ;;
esac

# The stock program's DHCP has ended when eth0 has an address, its lease or a link-local one.
found=$(addresses)
while [ -z "$found" ]; do
    sleep 2
    found=$(addresses)
done
if echo "$found" | grep -v -q '^169\.254\.'; then
    echo 'capture: dhcp rescue not needed' > "$CONSOLE"
    note "not needed: the stock program has its address"
    exit 0
fi
link=$(echo "$found" | head -n 1)
echo "capture: the factory took $link, asking DHCP myself" > "$CONSOLE"
note "the stock program took $link; udhcpc on $IFACE, a try every 10 s until a lease"
exec udhcpc -f -i "$IFACE" -s "$SELF" -x hostname:xdj-xz -t 1 -T 3 -A 7 >> "$LOG" 2>&1
