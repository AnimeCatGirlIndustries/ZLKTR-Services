# SPDX-License-Identifier: GPL-3.0-only
"""XDJ-XZ ROM/NAND geometry and control-page validation shared by delivery and emulation."""
import struct

from .fdt import require

PAGE = 2048
BOOT_SIZE = 0x300000
ENV_SIZE = 0x100000
RAW_PAGE = 2112
ERASE = 0x20000
COPY_STARTS = (0x100000, 0x200000)
COPY_SIZE = 0x100000
FCB_PAGES = (0, 64, 128, 192)


def physical(driver):
    """Reverse mainline GPMI's raw data/OOB separation and bad-marker swap."""
    require(len(driver) % RAW_PAGE == 0, 'raw input is not complete pages')
    out = bytearray(len(driver))
    for off in range(0, len(driver), RAW_PAGE):
        page = driver[off:off + RAW_PAGE]
        p = bytearray(RAW_PAGE)
        p[:10] = page[PAGE:PAGE + 10]
        for i in range(4):
            at = 10 + i * 525
            p[at:at + 512] = page[i * 512:(i + 1) * 512]
            p[at + 512:at + 525] = page[PAGE + 10 + i * 13:PAGE + 23 + i * 13]
        p[-2:] = page[-2:]
        p[0], p[PAGE] = p[PAGE], p[0]
        out[off:off + RAW_PAGE] = p
    return bytes(out)


def driver_view(physical_pages):
    """The raw bytes nandwrite --noecc --oob expects from mainline GPMI."""
    require(len(physical_pages) % RAW_PAGE == 0, 'physical input is not complete pages')
    out = bytearray()
    for off in range(0, len(physical_pages), RAW_PAGE):
        p = bytearray(physical_pages[off:off + RAW_PAGE])
        p[0], p[PAGE] = p[PAGE], p[0]
        data, parity = bytearray(), bytearray()
        for i in range(4):
            at = 10 + i * 525
            data.extend(p[at:at + 512])
            parity.extend(p[at + 512:at + 525])
        out.extend(data + p[:10] + parity + p[-2:])
    result = bytes(out)
    require(physical(result) == physical_pages, 'raw layout round trip failed')
    return result


def parity_13_8(byte):
    """FCB's per-byte Hamming parity, as upstream cmd_nandbcb.c specifies."""
    rows = ((6, 5, 3, 2), (7, 5, 4, 2, 1), (7, 6, 5, 1, 0),
            (7, 4, 3, 0), (6, 4, 3, 2, 1, 0))
    return sum((sum((byte >> bit) & 1 for bit in row) % 2) << i
               for i, row in enumerate(rows))


def check_fcb(page):
    require(len(page) == RAW_PAGE, "FCB input is not one physical NAND page")
    fcb = page[12:524]
    require(fcb[4:8] == b"FCB ", "missing FCB: mainline raw dumps must be converted to physical order")
    def word(offset):
        return struct.unpack_from("<I", fcb, offset)[0]
    require(word(0) == (~sum(fcb[4:]) & 0xffffffff), "FCB checksum mismatch")
    require(page[524:1036] == bytes(map(parity_13_8, fcb)), "FCB Hamming mismatch")
    for offset, expected in {8: 0x01000000, 20: PAGE, 24: RAW_PAGE, 28: 64,
                             44: 4, 48: 512, 52: 512, 56: 4, 60: 10, 64: 3,
                             104: 512, 108: 1024, 120: 256, 124: 1999,
                             128: 0, 132: PAGE}.items():
        require(word(offset) == expected, f"unsupported FCB field at {offset:#x}")
    return word(112), word(116)


def update_fcb(page, firmware_pages, secondary_pages=None):
    check_fcb(page)
    counts = (firmware_pages, firmware_pages if secondary_pages is None else secondary_pages)
    require(all(0 < count * PAGE <= COPY_SIZE for count in counts), "firmware exceeds copy span")
    page = bytearray(page)
    fcb = bytearray(page[12:524])
    struct.pack_into("<2I", fcb, 112, *counts)
    struct.pack_into("<I", fcb, 0, ~sum(fcb[4:]) & 0xffffffff)
    page[12:524] = fcb
    page[524:1036] = bytes(map(parity_13_8, fcb))
    require(check_fcb(page) == counts, "FCB regeneration failed")
    return bytes(page)


