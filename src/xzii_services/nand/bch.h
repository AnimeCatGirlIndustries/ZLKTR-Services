/*
 * The i.MX6's BCH block: error correction for the NAND controller.
 *
 * Its register window, and the code itself: a page on the chip is a stream of metadata,
 * data blocks and their parities, bit-packed in that order as the layout registers
 * describe; decoding corrects each block and writes the data, the metadata and one status
 * byte per block to memory; encoding makes the stream from memory.
 *
 * It knows nothing of QEMU. State is one structure and nothing is allocated. What the
 * model does not implement is refused and counted: see BchCount.
 *
 * The code is binary BCH over GF(2^13) with the primitive polynomial 0x201b, each byte
 * taken least significant bit first: the convention of the tools that write boot control
 * blocks for this hardware, checked against the Linux kernel's lib/bch.c and against raw
 * pages read off a unit (docs/components/emulator/notes/nand-plan.md, "Against the unit's
 * raw pages").
 *
 * Sources: i.MX 6Dual/6Quad Reference Manual rev. 2, chapter 17, and the three drivers,
 * as digested in docs/components/emulator/reference/nand/.
 *
 * Copyright (c) the xzii authors
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#ifndef HW_ARM_XDJ_XZ_BCH_H
#define HW_ARM_XDJ_XZ_BCH_H

#include "apbh.h"

enum {
    BCH_REGION = 0x2000,
    /* registers are 0x10 apart; the last is at 0x160 */
    BCH_REGISTERS = 23,
    BCH_LAYOUTS = 4,
    /* the field: 2^13 - 1 nonzero elements */
    BCH_FIELD_BITS = 13,
    BCH_FIELD_ORDER = 8191,
    /* the strongest code the block has: ECC40 */
    BCH_STRENGTH_MAX = 40,
    BCH_PARITY_BITS_MAX = BCH_FIELD_BITS * BCH_STRENGTH_MAX,
    BCH_PARITY_WORDS = (BCH_PARITY_BITS_MAX + 31) / 32,
    /* the longest block the model takes: the manual says "no larger than about 1900
     * bytes"; with its parity it must fit the field */
    BCH_BLOCK_BYTES_MAX = 960,
    /* the longest page stream: the largest page the block's registers describe here */
    BCH_STREAM_MAX = 4352,
    /* blocks a page may have beyond the first */
    BCH_NBLOCKS_MAX = 16,
};

enum {
    BCH_CTRL = 0x000,
    BCH_STATUS0 = 0x010,
    BCH_MODE = 0x020,
    BCH_ENCODEPTR = 0x030,
    BCH_DATAPTR = 0x040,
    BCH_METAPTR = 0x050,
    BCH_LAYOUTSELECT = 0x070,
    BCH_FLASH0LAYOUT0 = 0x080,
    BCH_FLASH0LAYOUT1 = 0x090,
    BCH_DEBUG0 = 0x100,
    BCH_BLOCKNAME = 0x150,
    BCH_VERSION = 0x160,
};

#define BCH_CTRL_SFTRST (1u << 31)
#define BCH_CTRL_CLKGATE (1u << 30)
#define BCH_CTRL_M2M_ENABLE (1u << 16)
#define BCH_CTRL_COMPLETE_IRQ_EN (1u << 8)
#define BCH_CTRL_BM_ERROR_IRQ (1u << 3)
#define BCH_CTRL_COMPLETE_IRQ (1u << 0)

#define BCH_STATUS0_ALLONES (1u << 4)
#define BCH_STATUS0_CORRECTED (1u << 3)
#define BCH_STATUS0_UNCORRECTABLE (1u << 2)

/* A block's status byte in the auxiliary buffer: these, or the count of bits corrected. */
enum {
    BCH_STATUS_CLEAN = 0x00,
    BCH_STATUS_UNCORRECTABLE = 0xfe,
    BCH_STATUS_ERASED = 0xff,
};

typedef enum {
    /* read as 0, write dropped: an offset with no register */
    BCH_COUNT_NO_REGISTER,
    /* dropped: a write to a read-only register */
    BCH_COUNT_READ_ONLY,
    /* dropped: a memory-to-memory operation, which no client starts */
    BCH_COUNT_MEMORY_TO_MEMORY,
    /* operation refused: a layout the model has none of (GF(2^14), a block or a page too
     * long, more blocks than BCH_NBLOCKS_MAX, a strength beyond 40) */
    BCH_COUNT_LAYOUT_REFUSED,
    /* operation refused: the block is held in reset or clock-gated */
    BCH_COUNT_RUN_WHILE_HELD,
    /* operation refused: fewer bytes from the chip than the layout's page has */
    BCH_COUNT_SHORT_PAGE,
    /* operation failed, bus-error status raised: a buffer outside memory */
    BCH_COUNT_BUS_ERROR,
    /* noted: an operation completed while the completion status of the one before was
     * still set; the hardware would hold the new result back until it is cleared */
    BCH_COUNT_COMPLETION_PENDING,
    BCH_COUNT_KINDS,
} BchCount;

extern const char *const bch_count_name[BCH_COUNT_KINDS];

/* What the model counts of its own work: not refusals. */
typedef enum {
    BCH_STAT_PAGES_DECODED,
    BCH_STAT_PAGES_ENCODED,
    BCH_STAT_BLOCKS_CLEAN,
    BCH_STAT_BLOCKS_CORRECTED,
    BCH_STAT_BITS_CORRECTED,
    BCH_STAT_BLOCKS_UNCORRECTABLE,
    BCH_STAT_BLOCKS_ERASED,
    BCH_STAT_KINDS,
} BchStat;

extern const char *const bch_stat_name[BCH_STAT_KINDS];

/* A page layout, as one pair of layout registers gives it. */
typedef struct BchLayout {
    /* blocks after the first */
    uint16_t nblocks;
    /* metadata bytes, at the start of the first block */
    uint16_t meta;
    /* data bytes of the first block and of each later one */
    uint16_t data0;
    uint16_t datan;
    /* bits each can have corrected: 0 is no code at all */
    uint8_t strength0;
    uint8_t strengthn;
    bool gf14;
    /* the PAGE_SIZE field. The drivers differ in what they put here (the stock ones the
     * whole 2112, mainline the 2110 the blocks take). An encoded page is this long when it
     * is longer than the blocks: the rest is zeros. Decoding does not use it */
    uint16_t page_size;
} BchLayout;

/* A code of one strength: its generator, low bit first, without the leading term. */
typedef struct BchCode {
    uint8_t strength;
    uint16_t parity_bits;
    uint32_t generator[BCH_PARITY_WORDS];
} BchCode;

typedef struct Bch {
    uint32_t reg[BCH_REGISTERS];
    const ApbhMemory *memory;
    void *memory_opaque;
    /* the two codes last used: a page has at most two strengths */
    BchCode code[2];
    /* one block, a bit per byte, in stream order: data then parity */
    uint8_t bits[BCH_BLOCK_BYTES_MAX * 8 + BCH_PARITY_BITS_MAX];
    /* a block's bytes on their way to or from memory */
    uint8_t block[BCH_BLOCK_BYTES_MAX];
    uint32_t count[BCH_COUNT_KINDS];
    uint32_t stat[BCH_STAT_KINDS];
} Bch;

/* The block as it comes out of reset, a bus master on this memory. */
void bch_init(Bch *b, const ApbhMemory *memory, void *memory_opaque);
/* A power-on reset of the registers; counters stay. */
void bch_reset(Bch *b);

uint32_t bch_read(Bch *b, uint32_t offset);
void bch_write(Bch *b, uint32_t offset, uint32_t value);

/* The level of the block's interrupt line: completion, when enabled. */
bool bch_irq(const Bch *b);

/* The layout in force for a chip select. False if the model has none of it. */
bool bch_layout(const Bch *b, unsigned chip_select, BchLayout *layout);
/* Bytes of page stream a layout covers, parities included. */
uint32_t bch_stream_bytes(const BchLayout *layout);

/*
 * Decode a page as it came off the chip: `stream` holds at least the layout's bytes.
 * The data goes to memory at `payload`, the metadata and then the status bytes at
 * `auxiliary`. False if the operation was refused or a buffer is outside memory; a block
 * the code cannot correct is not a failure of the operation: its status says so.
 */
bool bch_decode(Bch *b, unsigned chip_select, uint32_t handle, const uint8_t *stream,
                uint32_t stream_bytes, uint32_t payload, uint32_t auxiliary);
/*
 * Encode a page from memory into `stream` (BCH_STREAM_MAX bytes) and say how many bytes
 * of it there are. False as for decoding.
 */
bool bch_encode(Bch *b, unsigned chip_select, uint32_t handle, uint8_t *stream,
                uint32_t *stream_bytes, uint32_t payload, uint32_t auxiliary);

/* The parity of `data_bytes` bytes at strength `strength` (1 to 40), into `parity` (as many
 * bytes as hold 13 * strength bits); zeros if the block is too long to be a codeword. */
void bch_parity(Bch *b, const uint8_t *data, uint32_t data_bytes, unsigned strength,
                uint8_t *parity);

#endif
