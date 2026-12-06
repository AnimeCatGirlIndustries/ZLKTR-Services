# SPDX-License-Identifier: MIT
"""The kernel command line of an image, one rule set: how it splits into words, what an image's own tree may and must
say, and what the words say about the image. A line is always the tree's own /chosen/bootargs; packaging adds only the
identity, delivery only the source.

    emu                      the emulated machine's tree (hardware otherwise)
    recovery                 the recovery image
    dev                      the development plan: with an initramfs, a utility image; on a release from a root
                             device, the release run for development (SSH beside the deck); neither: release
    rdinit=/bin/sh           diagnostic: a utility image that starts a shell
    xzii.profile=stock       the stock 3.0 kernel behind its shim
    rdinit=PATH              the image carries an initramfs and starts PATH in it
    init=PATH root=DEVICE    the image has no initramfs: it mounts DEVICE (a release from flash: ubi0:system)
"""
import re

from xzii_services.util.errors import require

STOCK = 'xzii.profile=stock'
IMAGE = 'xzii.image'
SOURCE = 'xzii.source'
PROFILES = ('recovery', 'utility', 'release', 'diagnostic', 'stock')


def key(word):
    return word.partition('=')[0]


def value(words, name):
    """The value of `name=` in `words`, or None."""
    found = [w.partition('=')[2] for w in words if key(w) == name]
    return found[0] if found else None


def split(text):
    """The words of a command line, refused unless it is literal words, each key once, with a console and a way to
    start: rdinit= (from an initramfs) or init= with root= (from a root device)."""
    require(isinstance(text, str) and re.fullmatch(r'[a-zA-Z0-9_=/,.:+ -]+', text), 'bootargs must be literal words')
    words = text.split()
    keys = [key(w) for w in words]
    require(len(set(keys)) == len(keys), 'duplicate boot argument')
    require(any(k == 'console' for k in keys), 'the command line names no console')
    require('rdinit' in keys or ('init' in keys and 'root' in keys),
            'the command line starts nothing: rdinit= with an initramfs, or init= and root= without one')
    require(not ('rdinit' in keys and 'root' in keys), 'the command line has both an initramfs (rdinit=) and a root device (root=)')
    # The kernel passes each bare word (no "=", not a kernel parameter) to init as an argument, and rdinit= or
    # init= discards those before it: a bare word after one is what init is started with (`/bin/sh dev`).
    first = next(i for i, w in enumerate(words) if key(w) in ('rdinit', 'init'))
    late = [w for w in words[first + 1:] if '=' not in w]
    require(not late, f'bare words after {key(words[first])}= would be passed to init as its arguments: '
                      f'{" ".join(late)}; put them before it')
    return words


def target(words):
    return 'emulator' if 'emu' in words else 'hardware'


def profile(words):
    """What the image is, from its words; refused when they mark more than one kind, or a shell in a non-development image."""
    marks = [word for word in (STOCK, 'recovery', 'dev') if word in words]
    require(len(marks) <= 1, f'the line marks more than one kind of image: {" ".join(marks)}')
    shell = value(words, 'rdinit') == '/bin/sh'
    require(not shell or 'dev' in words, 'a shell in place of /init is a development image\'s (diagnostic): its line needs dev')
    if STOCK in words:
        return 'stock'
    if shell:
        return 'diagnostic'
    if 'recovery' in words:
        return 'recovery'
    # started from a root device with no initramfs: a release, dev or not (dev there is the development plan)
    return 'utility' if 'dev' in words and initramfs(words) else 'release'


def initramfs(words):
    """Whether the image carries an initramfs: exactly when its line starts init from one."""
    return value(words, 'rdinit') is not None


def tree_line(words):
    """Refused unless a tree's own line leaves the identity and the source to packaging and delivery, and, with an
    initramfs, starts /init in it (a diagnostic image, /bin/sh)."""
    require(not any(key(w) in (IMAGE, SOURCE) for w in words), 'identity and delivery source are assigned by packaging/delivery, not the tree')
    if initramfs(words) and profile(words) != 'diagnostic':
        require(value(words, 'rdinit') == '/init', 'an image with an initramfs starts /init in it (rdinit=/init)')


def identity(words):
    """The image's identity word's value, refused unless there is one, of 12 to 64 hex digits."""
    found = value(words, IMAGE)
    require(found is not None and re.fullmatch('[0-9a-f]{12,64}', found), 'payload needs one xzii.image identity')
    return found
