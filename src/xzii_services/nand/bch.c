/*
 * The i.MX6's BCH block: see bch.h.
 *
 * Copyright (c) the xzii authors
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "bch.h"

const char *const bch_count_name[BCH_COUNT_KINDS] = {
    [BCH_COUNT_NO_REGISTER] = "no-register",
    [BCH_COUNT_READ_ONLY] = "read-only",
    [BCH_COUNT_MEMORY_TO_MEMORY] = "memory-to-memory",
    [BCH_COUNT_LAYOUT_REFUSED] = "layout-refused",
    [BCH_COUNT_RUN_WHILE_HELD] = "run-while-held",
    [BCH_COUNT_SHORT_PAGE] = "short-page",
    [BCH_COUNT_BUS_ERROR] = "bus-error",
    [BCH_COUNT_COMPLETION_PENDING] = "completion-pending",
};

const char *const bch_stat_name[BCH_STAT_KINDS] = {
    [BCH_STAT_PAGES_DECODED] = "pages-decoded",
    [BCH_STAT_PAGES_ENCODED] = "pages-encoded",
    [BCH_STAT_BLOCKS_CLEAN] = "blocks-clean",
    [BCH_STAT_BLOCKS_CORRECTED] = "blocks-corrected",
    [BCH_STAT_BITS_CORRECTED] = "bits-corrected",
    [BCH_STAT_BLOCKS_UNCORRECTABLE] = "blocks-uncorrectable",
    [BCH_STAT_BLOCKS_ERASED] = "blocks-erased",
};

/* ---- the register window ---- */

typedef enum {
    /* no register at this offset */
    REG_NONE,
    REG_STORED,
    REG_READ_ONLY,
} RegKind;

/* The register file, from the manual's map. Every register has the three aliases. */
static const struct {
    RegKind kind;
    uint32_t reset;
} reg_table[BCH_REGISTERS] = {
    [BCH_CTRL >> 4] = { REG_STORED, 0xc0000000 },
    [BCH_STATUS0 >> 4] = { REG_READ_ONLY, 0x00000010 },
    [BCH_MODE >> 4] = { REG_STORED, 0 },
    [BCH_ENCODEPTR >> 4] = { REG_STORED, 0 },
    [BCH_DATAPTR >> 4] = { REG_STORED, 0 },
    [BCH_METAPTR >> 4] = { REG_STORED, 0 },
    [0x060 >> 4] = { REG_NONE, 0 },
    [BCH_LAYOUTSELECT >> 4] = { REG_STORED, 0xe4e4e4e4 },
    [0x080 >> 4] = { REG_STORED, 0x070a4080 }, /* FLASH0LAYOUT0 */
    [0x090 >> 4] = { REG_STORED, 0x10da4080 }, /* FLASH0LAYOUT1 */
    [0x0a0 >> 4] = { REG_STORED, 0x070a4080 },
    [0x0b0 >> 4] = { REG_STORED, 0x10da4080 },
    [0x0c0 >> 4] = { REG_STORED, 0x070a4080 },
    [0x0d0 >> 4] = { REG_STORED, 0x10da4080 },
    [0x0e0 >> 4] = { REG_STORED, 0x070a4080 },
    [0x0f0 >> 4] = { REG_STORED, 0x10da4080 },
    [BCH_DEBUG0 >> 4] = { REG_STORED, 0 },
    [0x110 >> 4] = { REG_READ_ONLY, 0 },
    [0x120 >> 4] = { REG_READ_ONLY, 0 },
    [0x130 >> 4] = { REG_READ_ONLY, 0 },
    [0x140 >> 4] = { REG_READ_ONLY, 0 },
    [BCH_BLOCKNAME >> 4] = { REG_READ_ONLY, 0x20484342 },
    [BCH_VERSION >> 4] = { REG_READ_ONLY, 0x01000000 },
};

void bch_reset(Bch *b)
{
    for (int i = 0; i < BCH_REGISTERS; i++) {
        b->reg[i] = reg_table[i].reset;
    }
}

bool bch_irq(const Bch *b)
{
    uint32_t ctrl = b->reg[BCH_CTRL >> 4];

    return (ctrl & BCH_CTRL_COMPLETE_IRQ) && (ctrl & BCH_CTRL_COMPLETE_IRQ_EN);
}

uint32_t bch_read(Bch *b, uint32_t offset)
{
    if (offset >= BCH_REGISTERS * 0x10 || (offset & 0xf) || reg_table[offset >> 4].kind == REG_NONE) {
        b->count[BCH_COUNT_NO_REGISTER]++;
        return 0;
    }
    return b->reg[offset >> 4];
}

void bch_write(Bch *b, uint32_t offset, uint32_t value)
{
    uint32_t base = offset & ~0xfu;
    unsigned alias = offset & 0xf;
    uint32_t next;

    if (base >= BCH_REGISTERS * 0x10 || (alias & 3) || reg_table[base >> 4].kind == REG_NONE) {
        b->count[BCH_COUNT_NO_REGISTER]++;
        return;
    }
    if (reg_table[base >> 4].kind == REG_READ_ONLY) {
        b->count[BCH_COUNT_READ_ONLY]++;
        return;
    }
    switch (alias) {
    case 0x4:
        next = b->reg[base >> 4] | value;
        break;
    case 0x8:
        next = b->reg[base >> 4] & ~value;
        break;
    case 0xc:
        next = b->reg[base >> 4] ^ value;
        break;
    default:
        next = value;
        break;
    }
    if (base == BCH_CTRL) {
        if (next & BCH_CTRL_SFTRST) {
            /* held in reset: every register back to its default, and the clock gated */
            bch_reset(b);
            return;
        }
        if (next & BCH_CTRL_M2M_ENABLE) {
            b->count[BCH_COUNT_MEMORY_TO_MEMORY]++;
            next &= ~BCH_CTRL_M2M_ENABLE;
        }
    }
    b->reg[base >> 4] = next;
}

/* ---- the field GF(2^13), primitive polynomial x^13 + x^4 + x^3 + x + 1 ---- */

#define FIELD_POLY 0x201b

/* powers of the primitive element, twice over so a sum of two logarithms indexes it */
static uint16_t gf_exp[2 * BCH_FIELD_ORDER];
static uint16_t gf_log[BCH_FIELD_ORDER + 1];
static bool gf_built;

static void gf_build(void)
{
    uint32_t x = 1;

    for (int i = 0; i < BCH_FIELD_ORDER; i++) {
        gf_exp[i] = (uint16_t)x;
        gf_exp[i + BCH_FIELD_ORDER] = (uint16_t)x;
        gf_log[x] = (uint16_t)i;
        x <<= 1;
        if (x & (1u << BCH_FIELD_BITS)) {
            x ^= FIELD_POLY;
        }
    }
    gf_log[0] = 0;
    gf_built = true;
}

static uint16_t gf_mul(uint16_t a, uint16_t c)
{
    return (a && c) ? gf_exp[gf_log[a] + gf_log[c]] : 0;
}

static uint16_t gf_div(uint16_t a, uint16_t c)
{
    return a ? gf_exp[gf_log[a] + BCH_FIELD_ORDER - gf_log[c]] : 0;
}

void bch_init(Bch *b, const ApbhMemory *memory, void *memory_opaque)
{
    memset(b, 0, sizeof(*b));
    b->memory = memory;
    b->memory_opaque = memory_opaque;
    if (!gf_built) {
        gf_build();
    }
    bch_reset(b);
}

/* ---- the code ---- */

/*
 * The code of a strength: its generator is the product of (x + a^j) over every power j of
 * the primitive element that is a conjugate of one of a^1 .. a^2t. Its degree is the
 * number of parity bits, 13 per bit of strength for every strength the block has.
 */
static const BchCode *code_for(Bch *b, unsigned strength)
{
    /* the generator's coefficients over the field while it is built: they end as 0 or 1 */
    uint16_t poly[BCH_PARITY_BITS_MAX + 1];
    /* which powers are roots: one bit each */
    uint8_t root[(BCH_FIELD_ORDER + 7) / 8];
    BchCode *code;
    unsigned degree = 0;

    for (int i = 0; i < 2; i++) {
        if (b->code[i].strength == strength) {
            return &b->code[i];
        }
    }
    /* replace the one that is not the most recently built */
    code = &b->code[0];
    b->code[0] = b->code[1];
    code = &b->code[1];

    memset(root, 0, sizeof(root));
    for (unsigned i = 1; i <= 2 * strength; i++) {
        unsigned j = i;

        do {
            root[j / 8] |= (uint8_t)(1u << (j % 8));
            j = (2 * j) % BCH_FIELD_ORDER;
        } while (j != i);
    }
    memset(poly, 0, sizeof(poly));
    poly[0] = 1;
    for (unsigned j = 1; j < BCH_FIELD_ORDER && degree < BCH_PARITY_BITS_MAX; j++) {
        if (!(root[j / 8] & (1u << (j % 8)))) {
            continue;
        }
        /* multiply by (x + a^j) */
        for (unsigned k = degree + 1; k > 0; k--) {
            poly[k] = poly[k - 1] ^ gf_mul(poly[k], gf_exp[j]);
        }
        poly[0] = gf_mul(poly[0], gf_exp[j]);
        degree++;
    }
    code->strength = (uint8_t)strength;
    code->parity_bits = (uint16_t)degree;
    memset(code->generator, 0, sizeof(code->generator));
    for (unsigned k = 0; k < degree; k++) {
        if (poly[k]) {
            code->generator[k / 32] |= 1u << (k % 32);
        }
    }
    return code;
}

/* Bit `i` of a byte stream: the least significant bit of each byte is first. */
static unsigned stream_bit(const uint8_t *stream, uint32_t i)
{
    return (stream[i / 8] >> (i % 8)) & 1;
}

static void stream_put(uint8_t *stream, uint32_t i, unsigned bit)
{
    if (bit) {
        stream[i / 8] |= (uint8_t)(1u << (i % 8));
    } else {
        stream[i / 8] &= (uint8_t)~(1u << (i % 8));
    }
}

/*
 * The parity of the first `data_bits` of b->bits, written after them: the remainder of the
 * data, as a polynomial with its first bit the highest term, times x^parity, by the
 * generator; highest term first.
 */
static void append_parity(Bch *b, const BchCode *code, uint32_t data_bits)
{
    uint32_t reg[BCH_PARITY_WORDS];
    unsigned words = (code->parity_bits + 31u) / 32;
    unsigned top = code->parity_bits - 1u;

    memset(reg, 0, sizeof(reg));
    for (uint32_t i = 0; i < data_bits; i++) {
        unsigned feedback = b->bits[i] ^ ((reg[top / 32] >> (top % 32)) & 1);

        for (unsigned w = words; w-- > 0;) {
            reg[w] = (reg[w] << 1) | (w ? reg[w - 1] >> 31 : 0);
        }
        if (feedback) {
            for (unsigned w = 0; w < words; w++) {
                reg[w] ^= code->generator[w];
            }
        }
    }
    for (unsigned k = 0; k < code->parity_bits; k++) {
        unsigned bit = top - k;

        b->bits[data_bits + k] = (reg[bit / 32] >> (bit % 32)) & 1;
    }
}

/*
 * Correct the `length` bits of b->bits, a codeword of `code` with errors. The count of bits
 * put right, or -1 if there are more errors than the code can correct.
 */
static int correct(Bch *b, const BchCode *code, uint32_t length)
{
    unsigned t = code->strength;
    /* syndromes S1 .. S2t, at index 0 .. 2t-1 */
    uint16_t syn[2 * BCH_STRENGTH_MAX];
    /* the error locator and the working copies Berlekamp-Massey keeps */
    uint16_t loc[2 * BCH_STRENGTH_MAX + 2];
    uint16_t prev[2 * BCH_STRENGTH_MAX + 2];
    uint16_t temp[2 * BCH_STRENGTH_MAX + 2];
    unsigned terms = 2 * t + 2;
    unsigned degree = 0;
    unsigned shift = 1;
    uint16_t last = 1;
    bool clean = true;
    unsigned found = 0;
    uint32_t where[BCH_STRENGTH_MAX];

    /* the odd syndromes from the bits that are set; the even ones are squares */
    memset(syn, 0, sizeof(syn));
    for (uint32_t i = 0; i < length; i++) {
        uint32_t power;

        if (!b->bits[i]) {
            continue;
        }
        power = length - 1 - i;
        for (unsigned j = 1; j <= 2 * t; j += 2) {
            syn[j - 1] ^= gf_exp[(power * j) % BCH_FIELD_ORDER];
        }
    }
    for (unsigned j = 2; j <= 2 * t; j += 2) {
        syn[j - 1] = gf_mul(syn[j / 2 - 1], syn[j / 2 - 1]);
    }
    for (unsigned j = 0; j < 2 * t; j++) {
        clean = clean && syn[j] == 0;
    }
    if (clean) {
        return 0;
    }

    /* Berlekamp-Massey: the shortest recurrence the syndromes satisfy */
    memset(loc, 0, sizeof(loc));
    memset(prev, 0, sizeof(prev));
    loc[0] = 1;
    prev[0] = 1;
    for (unsigned n = 0; n < 2 * t; n++) {
        uint16_t discrepancy = syn[n];

        for (unsigned i = 1; i <= degree; i++) {
            discrepancy ^= gf_mul(loc[i], syn[n - i]);
        }
        if (discrepancy == 0) {
            shift++;
            continue;
        }
        memcpy(temp, loc, sizeof(temp));
        for (unsigned i = 0; i + shift < terms; i++) {
            loc[i + shift] ^= gf_mul(gf_div(discrepancy, last), prev[i]);
        }
        if (2 * degree <= n) {
            degree = n + 1 - degree;
            memcpy(prev, temp, sizeof(prev));
            last = discrepancy;
            shift = 1;
        } else {
            shift++;
        }
    }
    if (degree > t) {
        return -1;
    }

    /* its roots among the codeword's positions are the errors: all must be found */
    for (uint32_t power = 0; power < length && found <= degree; power++) {
        uint16_t sum = 0;

        /* the locator at a^-power */
        for (unsigned i = 0; i <= degree; i++) {
            if (loc[i]) {
                sum ^= gf_exp[(gf_log[loc[i]] + (BCH_FIELD_ORDER - power % BCH_FIELD_ORDER) * i) %
                              BCH_FIELD_ORDER];
            }
        }
        if (sum == 0) {
            if (found < BCH_STRENGTH_MAX) {
                where[found] = length - 1 - power;
            }
            found++;
        }
    }
    if (found != degree) {
        return -1;
    }
    for (unsigned i = 0; i < found; i++) {
        b->bits[where[i]] ^= 1;
    }
    return (int)found;
}

void bch_parity(Bch *b, const uint8_t *data, uint32_t data_bytes, unsigned strength, uint8_t *parity)
{
    const BchCode *code = code_for(b, strength);

    /* longer than a codeword of the field: no parity to give */
    if (data_bytes > BCH_BLOCK_BYTES_MAX || data_bytes * 8 + code->parity_bits > BCH_FIELD_ORDER) {
        memset(parity, 0, (code->parity_bits + 7u) / 8);
        return;
    }
    for (uint32_t i = 0; i < data_bytes * 8; i++) {
        b->bits[i] = (uint8_t)stream_bit(data, i);
    }
    append_parity(b, code, data_bytes * 8);
    memset(parity, 0, (code->parity_bits + 7u) / 8);
    for (unsigned k = 0; k < code->parity_bits; k++) {
        stream_put(parity, k, b->bits[data_bytes * 8 + k]);
    }
}

/* ---- pages ---- */

bool bch_layout(const Bch *b, unsigned chip_select, BchLayout *layout)
{
    unsigned index = (b->reg[BCH_LAYOUTSELECT >> 4] >> (2 * (chip_select & 15))) & 3;
    uint32_t l0 = b->reg[(BCH_FLASH0LAYOUT0 + index * 0x20) >> 4];
    uint32_t l1 = b->reg[(BCH_FLASH0LAYOUT1 + index * 0x20) >> 4];

    layout->nblocks = (uint16_t)(l0 >> 24);
    layout->meta = (l0 >> 16) & 0xff;
    layout->strength0 = (uint8_t)(((l0 >> 11) & 0x1f) * 2);
    layout->data0 = (uint16_t)((l0 & 0x3ff) * 4);
    layout->page_size = (uint16_t)(l1 >> 16);
    layout->strengthn = (uint8_t)(((l1 >> 11) & 0x1f) * 2);
    layout->datan = (uint16_t)((l1 & 0x3ff) * 4);
    layout->gf14 = ((l0 | l1) >> 10) & 1;

    if (layout->gf14 || layout->nblocks > BCH_NBLOCKS_MAX || layout->strength0 > BCH_STRENGTH_MAX ||
        layout->strengthn > BCH_STRENGTH_MAX) {
        return false;
    }
    /* a block and its parity must be a codeword of the field */
    if ((layout->meta + layout->data0) > BCH_BLOCK_BYTES_MAX || layout->datan > BCH_BLOCK_BYTES_MAX ||
        (layout->meta + layout->data0) * 8u + 13u * layout->strength0 > BCH_FIELD_ORDER ||
        layout->datan * 8u + 13u * layout->strengthn > BCH_FIELD_ORDER) {
        return false;
    }
    return bch_stream_bytes(layout) <= BCH_STREAM_MAX;
}

static uint32_t stream_bits(const BchLayout *layout)
{
    return (layout->meta + layout->data0) * 8u + 13u * layout->strength0 +
           layout->nblocks * (layout->datan * 8u + 13u * layout->strengthn);
}

uint32_t bch_stream_bytes(const BchLayout *layout)
{
    return (stream_bits(layout) + 7) / 8;
}

/* The block is usable and its layout one the model has; counted if not. */
static bool begin(Bch *b, unsigned chip_select, BchLayout *layout)
{
    if (b->reg[BCH_CTRL >> 4] & (BCH_CTRL_SFTRST | BCH_CTRL_CLKGATE)) {
        b->count[BCH_COUNT_RUN_WHILE_HELD]++;
        return false;
    }
    if (!bch_layout(b, chip_select, layout)) {
        b->count[BCH_COUNT_LAYOUT_REFUSED]++;
        return false;
    }
    return true;
}

/* An operation is over: its result register and the completion status. */
static void complete(Bch *b, uint32_t status0)
{
    if (b->reg[BCH_CTRL >> 4] & BCH_CTRL_COMPLETE_IRQ) {
        b->count[BCH_COUNT_COMPLETION_PENDING]++;
    }
    b->reg[BCH_STATUS0 >> 4] = status0;
    b->reg[BCH_CTRL >> 4] |= BCH_CTRL_COMPLETE_IRQ;
}

static bool bus_error(Bch *b)
{
    b->count[BCH_COUNT_BUS_ERROR]++;
    b->reg[BCH_CTRL >> 4] |= BCH_CTRL_BM_ERROR_IRQ;
    return false;
}

bool bch_decode(Bch *b, unsigned chip_select, uint32_t handle, const uint8_t *stream,
                uint32_t stream_bytes, uint32_t payload, uint32_t auxiliary)
{
    BchLayout layout;
    /* the metadata padded to a word, then a status byte per block padded to a word */
    uint8_t aux[256 + 4 + BCH_NBLOCKS_MAX + 4];
    uint32_t status_at;
    uint32_t aux_bytes;
    uint32_t position = 0;
    uint32_t payload_at = payload;
    uint32_t threshold = b->reg[BCH_MODE >> 4] & 0xff;
    bool all_erased = true;
    bool any_corrected = false;
    bool any_uncorrectable = false;
    uint32_t status0;

    if (!begin(b, chip_select, &layout)) {
        return false;
    }
    if (stream_bytes < bch_stream_bytes(&layout)) {
        b->count[BCH_COUNT_SHORT_PAGE]++;
        return false;
    }
    status_at = (layout.meta + 3u) & ~3u;
    aux_bytes = status_at + ((layout.nblocks + 1u + 3u) & ~3u);
    memset(aux, 0, sizeof(aux));

    for (unsigned block = 0; block <= layout.nblocks; block++) {
        unsigned strength = block ? layout.strengthn : layout.strength0;
        uint32_t bytes = block ? layout.datan : layout.meta + layout.data0;
        uint32_t length = bytes * 8 + 13 * strength;
        uint32_t zeros = 0;
        uint8_t status;

        for (uint32_t i = 0; i < length; i++) {
            b->bits[i] = (uint8_t)stream_bit(stream, position + i);
            zeros += !b->bits[i];
        }
        position += length;

        if (zeros <= threshold) {
            /* every bit a one, data and parity: never programmed */
            status = BCH_STATUS_ERASED;
            b->stat[BCH_STAT_BLOCKS_ERASED]++;
        } else {
            int corrected = strength ? correct(b, code_for(b, strength), length) : 0;

            all_erased = false;
            if (corrected < 0) {
                status = BCH_STATUS_UNCORRECTABLE;
                any_uncorrectable = true;
                b->stat[BCH_STAT_BLOCKS_UNCORRECTABLE]++;
            } else if (corrected > 0) {
                status = (uint8_t)corrected;
                any_corrected = true;
                b->stat[BCH_STAT_BLOCKS_CORRECTED]++;
                b->stat[BCH_STAT_BITS_CORRECTED] += (uint32_t)corrected;
            } else {
                status = BCH_STATUS_CLEAN;
                b->stat[BCH_STAT_BLOCKS_CLEAN]++;
            }
        }
        aux[status_at + block] = status;

        /* the block's bytes, as corrected or as read, to where they belong in memory */
        memset(b->block, 0, bytes);
        for (uint32_t i = 0; i < bytes * 8; i++) {
            stream_put(b->block, i, b->bits[i]);
        }
        if (block == 0) {
            memcpy(aux, b->block, layout.meta);
            if (layout.data0 &&
                !b->memory->write(b->memory_opaque, payload_at, b->block + layout.meta, layout.data0)) {
                return bus_error(b);
            }
            payload_at += layout.data0;
        } else {
            if (bytes && !b->memory->write(b->memory_opaque, payload_at, b->block, bytes)) {
                return bus_error(b);
            }
            payload_at += bytes;
        }
    }
    if (!b->memory->write(b->memory_opaque, auxiliary, aux, aux_bytes)) {
        return bus_error(b);
    }

    status0 = (handle << 20) | ((chip_select & 0xf) << 16) | ((uint32_t)aux[status_at] << 8);
    if (all_erased) {
        status0 |= BCH_STATUS0_ALLONES;
    }
    if (any_corrected) {
        status0 |= BCH_STATUS0_CORRECTED;
    }
    if (any_uncorrectable) {
        status0 |= BCH_STATUS0_UNCORRECTABLE;
    }
    b->stat[BCH_STAT_PAGES_DECODED]++;
    complete(b, status0);
    return true;
}

bool bch_encode(Bch *b, unsigned chip_select, uint32_t handle, uint8_t *stream,
                uint32_t *stream_bytes, uint32_t payload, uint32_t auxiliary)
{
    BchLayout layout;
    uint32_t position = 0;
    uint32_t payload_at = payload;

    if (!begin(b, chip_select, &layout)) {
        return false;
    }
    *stream_bytes = bch_stream_bytes(&layout);
    /* the page is as long as the layout's PAGE_SIZE says when that is longer than the
     * blocks and their parity: the unit's pages, written with 2112 there, end in two
     * zero bytes (docs/components/emulator/notes/nand-plan.md, "Against the unit's raw
     * pages") */
    if (layout.page_size > *stream_bytes && layout.page_size <= BCH_STREAM_MAX) {
        *stream_bytes = layout.page_size;
    }
    /* bits past the last parity are zeros, as the manual has it */
    memset(stream, 0, *stream_bytes);

    for (unsigned block = 0; block <= layout.nblocks; block++) {
        unsigned strength = block ? layout.strengthn : layout.strength0;
        uint32_t bytes = block ? layout.datan : layout.meta + layout.data0;
        uint32_t length = bytes * 8 + 13 * strength;

        if (block == 0) {
            if ((layout.meta && !b->memory->read(b->memory_opaque, auxiliary, b->block, layout.meta)) ||
                (layout.data0 &&
                 !b->memory->read(b->memory_opaque, payload_at, b->block + layout.meta, layout.data0))) {
                return bus_error(b);
            }
            payload_at += layout.data0;
        } else {
            if (bytes && !b->memory->read(b->memory_opaque, payload_at, b->block, bytes)) {
                return bus_error(b);
            }
            payload_at += bytes;
        }
        for (uint32_t i = 0; i < bytes * 8; i++) {
            b->bits[i] = (uint8_t)stream_bit(b->block, i);
        }
        if (strength) {
            append_parity(b, code_for(b, strength), bytes * 8);
        }
        for (uint32_t i = 0; i < length; i++) {
            stream_put(stream, position + i, b->bits[i]);
        }
        position += length;
    }
    b->stat[BCH_STAT_PAGES_ENCODED]++;
    complete(b, (handle << 20) | ((chip_select & 0xf) << 16));
    return true;
}
