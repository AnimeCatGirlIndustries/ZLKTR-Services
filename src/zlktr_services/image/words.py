# SPDX-License-Identifier: MIT
"""The kernel command line of an image: how it splits into words, and what xs reads from them. A line is always the
tree's own /chosen/bootargs, as its builder wrote it; xs judges none of it, adding only the identity (packaging) and
the source (delivery), and reading the words below as labels.

    emu                      the emulated machine's tree (hardware otherwise)
    recovery                 the recovery image
    dev                      the development plan: with an initramfs, a utility image; on a release from a root
                             device, the release run for development (SSH beside the deck); neither: release
    rdinit=/bin/sh           diagnostic: a utility image that starts a shell
    zlktr.profile=stock       the stock 3.0 kernel behind its shim
    rdinit=PATH              the image carries an initramfs and starts PATH in it
    init=PATH root=DEVICE    the image has no initramfs: it mounts DEVICE (a release from flash: ubi0:system)
"""
import re

from zlktr_services.util.errors import require

STOCK = 'zlktr.profile=stock'
IMAGE = 'zlktr.image'
SOURCE = 'zlktr.source'
PROFILES = ('recovery', 'utility', 'release', 'diagnostic', 'stock')


def key(word):
    return word.partition('=')[0]


def value(words, name):
    """The value of `name=` in `words`, or None."""
    found = [w.partition('=')[2] for w in words if key(w) == name]
    return found[0] if found else None


def split(text):
    """The words of a command line, refused only when it is not literal words: xs writes it into device-tree source
    and shell lines, where anything else would become syntax."""
    require(isinstance(text, str) and re.fullmatch(r'[a-zA-Z0-9_=/,.:+ -]+', text), 'bootargs must be literal words')
    return text.split()


def target(words):
    return 'emulator' if 'emu' in words else 'hardware'


def profile(words):
    """A label for the image, read from its words: never a refusal."""
    if STOCK in words:
        return 'stock'
    if value(words, 'rdinit') == '/bin/sh':
        return 'diagnostic'
    if 'recovery' in words:
        return 'recovery'
    # started from a root device with no initramfs: a release, dev or not (dev there is the development plan)
    return 'utility' if 'dev' in words and initramfs(words) else 'release'


def initramfs(words):
    """Whether the image carries an initramfs: exactly when its line starts init from one."""
    return value(words, 'rdinit') is not None


def tree_line(words):
    """Refused only when a tree's own line already carries the words xs adds: the identity and the source."""
    require(not any(key(w) in (IMAGE, SOURCE) for w in words), 'identity and delivery source are assigned by packaging/delivery, not the tree')


def identity(words):
    """The image's identity word's value, refused unless there is one, of 12 to 64 hex digits."""
    found = value(words, IMAGE)
    require(found is not None and re.fullmatch('[0-9a-f]{12,64}', found), 'payload needs one zlktr.image identity')
    return found
