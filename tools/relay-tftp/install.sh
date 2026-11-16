#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Install a prepared directory on the relay; docs/components/bench/spec/tftp-server.md.
set -eu
STAGE=$(cd "${1:?usage: install.sh PREPARED_DIRECTORY}" && pwd)
test "$(id -u)" = 0 || { echo 'root required' >&2; exit 1; }
ROOT=$(sed -n 's/^tftp-root=//p' "$STAGE/dnsmasq.conf")
test "$ROOT" = /srv/xdj-tftp || { echo 'unexpected TFTP root' >&2; exit 1; }
/usr/sbin/dnsmasq --test --conf-file="$STAGE/dnsmasq.conf"
cd "$STAGE/root"
sha256sum -c "$STAGE/SHA256SUMS"
# Existing service files must be identical. A different service/configuration needs an
# explicit review, rather than being replaced by an image publication.
for pair in 'dnsmasq.conf:/etc/xdj-tftp.conf' 'xdj-tftp.init:/etc/init.d/xdj-tftp'; do
    source=${pair%%:*}
    target=${pair#*:}
    if test -e "$target" && ! cmp -s "$STAGE/$source" "$target"; then
        echo "refusing to replace different $target" >&2
        exit 1
    fi
done
for source in xdj/*; do
    if test -e "$ROOT/$source" && ! cmp -s "$source" "$ROOT/$source"; then
        echo "refusing to replace different $ROOT/$source" >&2
        exit 1
    fi
done
mkdir -p "$ROOT/xdj"
chmod 0755 "$ROOT" "$ROOT/xdj"
# A file already there with these bytes is left alone. A new one is written beside its name and
# renamed, so the served name never holds a part of a file, and flushed before the next: a relay
# that restarts mid-copy (2026-11-16) otherwise keeps a truncated file under a published name.
for source in xdj/*; do
    if test -e "$ROOT/$source"; then continue; fi
    rm -f "$ROOT/$source.new"
    cp "$source" "$ROOT/$source.new"
    chown dnsmasq:dnsmasq "$ROOT/$source.new"
    chmod 0444 "$ROOT/$source.new"
    sync
    mv "$ROOT/$source.new" "$ROOT/$source"
done
sync
cmp -s "$STAGE/dnsmasq.conf" /etc/xdj-tftp.conf || cp "$STAGE/dnsmasq.conf" /etc/xdj-tftp.conf
cmp -s "$STAGE/xdj-tftp.init" /etc/init.d/xdj-tftp || cp "$STAGE/xdj-tftp.init" /etc/init.d/xdj-tftp
chmod 0644 /etc/xdj-tftp.conf
chmod 0755 /etc/init.d/xdj-tftp
/etc/init.d/xdj-tftp enable
/etc/init.d/xdj-tftp start
echo 'Installed xdj-tftp; check service status, sockets and a hash-verified transfer.'
