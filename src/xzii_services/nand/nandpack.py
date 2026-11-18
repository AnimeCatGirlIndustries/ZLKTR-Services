# SPDX-License-Identifier: GPL-3.0-only
"""Error-corrected data into and out of a NAND image file, through the machine's
own BCH code (bch.c, from the machine model): nandpack.c built for the host and run. `pack` puts data where a partition
starts, as the deck's drivers would have written it; `unpack` reads a range back as they
would read it, and says what the code had to correct.

    uv run src/xzii_services/nand/nandpack.py pack <image> <offset> <file>
    uv run src/xzii_services/nand/nandpack.py unpack <image> <offset> <bytes> <file>
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = HERE
TOOL = os.path.join(os.path.abspath(os.path.join(HERE, "..", "..", "..")), ".cache", "nandpack")


def build():
    """Compile the tool if it is older than its sources. From the models' directory with
    relative names: the checkout's path may hold a space, which zig's cache dislikes."""
    sources = [os.path.join(HERE, "nandpack.c")] + [os.path.join(MODELS, f) for f in ("bch.c", "bch.h", "apbh.h")]
    if os.path.exists(TOOL) and os.path.getmtime(TOOL) >= max(map(os.path.getmtime, sources)):
        return TOOL
    os.makedirs(os.path.dirname(TOOL), exist_ok=True)
    subprocess.run(["zig", "cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2", "-DXZ_HOST_TEST", "-I", ".",
                    "bch.c", os.path.relpath(sources[0], MODELS), "-o", os.path.relpath(TOOL, MODELS)],
                   cwd=MODELS, check=True)
    return TOOL


def _counts(text):
    words = text.split()
    return dict(zip(words[0::2], map(int, words[1::2]), strict=True))


def pack(image, offset, data):
    """Write `data` (whole pages) error-corrected at data offset `offset`. Returns the
    counts: pages, and how many of them were blank and left unprogrammed."""
    r = subprocess.run([build(), "pack", image, str(offset)], input=data, capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode().strip())
    return _counts(r.stderr.decode())


def unpack(image, offset, length):
    """Read `length` data bytes at `offset` with error correction. Returns (data, counts);
    counts["uncorrectable-blocks"] says whether all of it could be trusted."""
    r = subprocess.run([build(), "unpack", image, str(offset), str(length)], capture_output=True)
    if r.returncode not in (0, 3):
        raise RuntimeError(r.stderr.decode().strip())
    return r.stdout, _counts(r.stderr.decode())


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) == 4 and a[0] == "pack":
        with open(a[3], "rb") as f:
            print(pack(a[1], int(a[2], 0), f.read()))
    elif len(a) == 5 and a[0] == "unpack":
        data, counts = unpack(a[1], int(a[2], 0), int(a[3], 0))
        with open(a[4], "wb") as f:
            f.write(data)
        print(counts)
    else:
        sys.exit(__doc__)
