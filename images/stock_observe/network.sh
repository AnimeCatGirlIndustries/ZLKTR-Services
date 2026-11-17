#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Print the bench address and mask from either supported boot entry.
set -eu
address= netmask= utility=
for word in ${1:?kernel command line required}; do
    case "$word" in
        xzii.observe.address=*) address=${word#*=} ;;
        xzii.observe.netmask=*) netmask=${word#*=} ;;
        xzii.utility.address=*) utility=${word#*=} ;;
    esac
done
if [ -z "$address$netmask" ]; then
    case "$utility" in
        */*) address=${utility%/*}; prefix=${utility##*/} ;;
        *) echo 'observe: missing bench address' >&2; exit 1 ;;
    esac
    case "$prefix" in ''|*[!0-9]*) exit 1 ;; esac
    [ "$prefix" -le 32 ] || exit 1
    remaining=$prefix
    for octet in 1 2 3 4; do
        if [ "$remaining" -ge 8 ]; then
            value=255; remaining=$((remaining - 8))
        else
            value=$((256 - (1 << (8 - remaining)))); remaining=0
        fi
        netmask=${netmask:+$netmask.}$value
    done
fi
for value in "$address" "$netmask"; do
    case "$value" in ''|*[!0-9.]*|.*|*.|*..*) exit 1 ;; esac
    saved_ifs=$IFS; IFS=.; set -- $value; IFS=$saved_ifs
    [ "$#" -eq 4 ] || exit 1
    for octet do [ "$octet" -le 255 ] || exit 1; done
done
printf '%s %s\n' "$address" "$netmask"
