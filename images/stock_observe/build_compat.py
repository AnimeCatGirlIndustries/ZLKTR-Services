#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Host-tool compatibility only; leave the vendor GPU implementation unchanged."""
from pathlib import Path
import difflib
import sys

tree, out = map(Path, sys.argv[1:])
patch = []
changes = {
    'drivers/mxc/gpu-viv/Kbuild': lambda text: text.replace(
        'EXTRA_CFLAGS += -Werror\n',
        'EXTRA_CFLAGS += -Werror -Wno-error=maybe-uninitialized\n'),
    # GNU make 4.x otherwise reads an unescaped # as a .cmd-file comment and
    # rebuilds every C object. Use the current kernel's make-cmd escaping.
    'scripts/Kbuild.include': lambda text: '\n'.join(
        ('pound := \\#\nmake-cmd = $(call escsq,$(subst $(pound),$$(pound),$(subst $$,$$$$,$(cmd_$(1)))))'
         if line.startswith('make-cmd = ') else line) for line in text.split('\n')),
}
for name, change in changes.items():
    path = tree / name
    before = path.read_text()
    after = change(before)
    if before == after:
        raise SystemExit('compatibility edit did not apply: ' + name)
    path.write_text(after)
    patch.extend(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                     fromfile='a/' + name, tofile='b/' + name))
(out / 'build-compat.patch').write_text(''.join(patch))
