#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Read-only snapshot of the captured environment. Never accesses a flash device.
only_value=0
if [ "${1:-}" = -n ]; then only_value=1; shift; fi
if [ "$#" -eq 0 ]; then cat /etc/observe/environment; exit 0; fi
for name do
    case "$name" in ''|*[!a-zA-Z0-9_]*) exit 1 ;; esac
    awk -v name="$name" -v only="$only_value" '
        index($0, name "=") == 1 {
            if (only) print substr($0, length(name) + 2); else print;
            found=1
        }
        END {if (!found) exit 1}
    ' /etc/observe/environment || exit 1
done
