// SPDX-License-Identifier: GPL-3.0-only
// Error-corrected pages into and out of a NAND image file (images/nand/nandimg.py), with the
// machine's own BCH code (emulator/machine/bch.c) and the page layout every client uses on
// the deck's chip: 10 metadata bytes, four blocks of 512 data bytes each with 13 parity
// bytes, and the bad-block mark swapped with data byte 1999 as the drivers swap it. A host
// tool: images/nand/nandpack.py builds and runs it.
//
//   nandpack pack <image> <byte offset>             data on stdin, a whole number of pages
//   nandpack unpack <image> <byte offset> <bytes>   data on stdout
//
// The offset and length are in data bytes, as a partition table gives them: multiples of
// 2048. Pack leaves a page that is all ones unprogrammed, and programs as a chip does:
// it only clears bits, so packing over pages that are not erased gives what the chip
// would hold, not what was asked for. Both print one line of counts on stderr; unpack
// exits 3 if a page could not be corrected (the data is still written, as it was read).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bch.h"

enum {
    PAGE = 2048,
    RAW = 2112,
    META = 10,
    MARK_IN_DATA = 1999,
    BLOCKS = 4,
    // where the BCH block is told its buffers are
    PAYLOAD = 0x1000,
    AUXILIARY = 0x2000,
    // the status bytes follow the metadata at the next multiple of four
    STATUS = 12,
};

static unsigned char mem[0x3000];

static bool mem_read(void *opaque, uint32_t address, void *buffer, uint32_t length)
{
    (void)opaque;
    if (address > sizeof(mem) || length > sizeof(mem) - address) {
        return false;
    }
    memcpy(buffer, mem + address, length);
    return true;
}

static bool mem_write(void *opaque, uint32_t address, const void *buffer, uint32_t length)
{
    (void)opaque;
    if (address > sizeof(mem) || length > sizeof(mem) - address) {
        return false;
    }
    memcpy(mem + address, buffer, length);
    return true;
}

static const ApbhMemory memory = { mem_read, mem_write };
static Bch bch;

static int fail(const char *what)
{
    fprintf(stderr, "nandpack: %s\n", what);
    return 2;
}

static bool all_ones(const unsigned char *p, size_t n)
{
    for (size_t i = 0; i < n; i++) {
        if (p[i] != 0xff) {
            return false;
        }
    }
    return true;
}

int main(int argc, char **argv)
{
    bool pack = argc == 4 && !strcmp(argv[1], "pack");
    bool unpack = argc == 5 && !strcmp(argv[1], "unpack");
    unsigned char raw[RAW], stream[BCH_STREAM_MAX];
    unsigned long pages = 0, skipped = 0, erased = 0, corrected = 0, worst = 0, uncorrectable = 0;
    long long offset, length = 0;
    FILE *image;

    if (!pack && !unpack) {
        return fail("usage: nandpack pack <image> <offset> | nandpack unpack <image> <offset> <bytes>");
    }
    offset = atoll(argv[3]);
    if (unpack) {
        length = atoll(argv[4]);
    }
    if (offset < 0 || offset % PAGE || length < 0 || length % PAGE) {
        return fail("offset and length are multiples of 2048");
    }
    image = fopen(argv[2], pack ? "r+b" : "rb");
    if (!image) {
        return fail("cannot open the image");
    }
    bch_init(&bch, &memory, NULL);
    bch_write(&bch, BCH_CTRL + 0x8, BCH_CTRL_SFTRST | BCH_CTRL_CLKGATE);
    bch_write(&bch, BCH_FLASH0LAYOUT0, 0x030a2080);
    bch_write(&bch, BCH_FLASH0LAYOUT1, 0x08402080);
    bch_write(&bch, BCH_LAYOUTSELECT, 0);

    for (long long row = offset / PAGE;; row++) {
        if (pack) {
            uint32_t bytes = 0;
            size_t got = fread(mem + PAYLOAD, 1, PAGE, stdin);

            if (got == 0) {
                break;
            }
            if (got != PAGE) {
                return fail("the data is not a whole number of pages");
            }
            pages++;
            if (all_ones(mem + PAYLOAD, PAGE)) {
                skipped++;
                continue;
            }
            memset(mem + AUXILIARY, 0xff, META);
            mem[AUXILIARY] = mem[PAYLOAD + MARK_IN_DATA];
            mem[PAYLOAD + MARK_IN_DATA] = 0xff;
            bch_write(&bch, BCH_CTRL + 0x8, BCH_CTRL_COMPLETE_IRQ);
            if (!bch_encode(&bch, 0, 0, stream, &bytes, PAYLOAD, AUXILIARY) || bytes > RAW) {
                return fail("the BCH model refused to encode");
            }
            if (fseeko(image, (off_t)row * RAW, SEEK_SET) || fread(raw, 1, RAW, image) != RAW) {
                return fail("the image ends before the data does");
            }
            for (uint32_t i = 0; i < bytes; i++) {
                raw[i] &= stream[i];
            }
            if (fseeko(image, (off_t)row * RAW, SEEK_SET) || fwrite(raw, 1, RAW, image) != RAW) {
                return fail("cannot write the image");
            }
        } else {
            if (pages * PAGE == (unsigned long long)length) {
                break;
            }
            if (fseeko(image, (off_t)row * RAW, SEEK_SET) || fread(raw, 1, RAW, image) != RAW) {
                return fail("the image ends before the range does");
            }
            pages++;
            bch_write(&bch, BCH_CTRL + 0x8, BCH_CTRL_COMPLETE_IRQ);
            if (!bch_decode(&bch, 0, 0, raw, RAW, PAYLOAD, AUXILIARY)) {
                return fail("the BCH model refused to decode");
            }
            for (int k = 0; k < BLOCKS; k++) {
                unsigned char status = mem[AUXILIARY + STATUS + k];

                if (status == BCH_STATUS_ERASED) {
                    erased++;
                } else if (status == BCH_STATUS_UNCORRECTABLE) {
                    uncorrectable++;
                } else {
                    corrected += status;
                    worst = status > worst ? status : worst;
                }
            }
            mem[PAYLOAD + MARK_IN_DATA] = mem[AUXILIARY];
            if (fwrite(mem + PAYLOAD, 1, PAGE, stdout) != PAGE) {
                return fail("cannot write the data");
            }
        }
    }
    if (fclose(image) || fflush(stdout)) {
        return fail("cannot finish writing");
    }
    if (pack) {
        fprintf(stderr, "pages %lu blank %lu\n", pages, skipped);
    } else {
        fprintf(stderr, "pages %lu erased-blocks %lu corrected-bits %lu worst-block %lu uncorrectable-blocks %lu\n",
                pages, erased, corrected, worst, uncorrectable);
    }
    return uncorrectable ? 3 : 0;
}
