/*
 * The i.MX6's APBH bridge DMA engine: the block that walks chains of command structures in
 * memory, loads a peripheral's registers from them and moves its data. On this SoC its
 * only peripheral is the NAND controller.
 *
 * This is the engine alone: registers in, an interrupt level out, memory and the
 * peripheral behind two small tables of functions. It knows nothing of QEMU. State is one
 * structure, nothing is allocated, and a register access is a switch over the register.
 *
 * A chain runs to its end, or to the point where it has to wait, inside the access that
 * lets it run: the stock boot loader waits for completion by counting register reads,
 * not time. What the model does not implement, or the reference manual leaves undefined,
 * is refused and counted: see ApbhCount.
 *
 * Sources: i.MX 6Dual/6Quad Reference Manual rev. 2, chapter 14, and the three drivers
 * that use the block, as digested in docs/components/emulator/reference/nand/.
 *
 * Copyright (c) the xzii authors
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#ifndef HW_ARM_XDJ_XZ_APBH_H
#define HW_ARM_XDJ_XZ_APBH_H

#ifdef XZ_HOST_TEST
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#else
#include "qemu/osdep.h"
#endif

enum {
    /* register sets the block defines */
    APBH_CHANNELS = 16,
    /* channels that exist on the i.MX6: all four are the NAND controller's */
    APBH_CHANNELS_REAL = 4,
    APBH_PIO_WORDS_MAX = 15,
    /* command structures one chain may run before the model stops it: no client builds a
     * chain a tenth this long, and one that points back at itself would never end */
    APBH_CHAIN_MAX = 256,
    /* bytes moved per step of a transfer: the model's bounce buffer */
    APBH_CHUNK = 512,
    APBH_REGION = 0x2000,
};

/* Register offsets. The first four have set, clear and toggle aliases at +4, +8, +12. */
enum {
    APBH_CTRL0 = 0x000,
    APBH_CTRL1 = 0x010,
    APBH_CTRL2 = 0x020,
    APBH_CHANNEL_CTRL = 0x030,
    APBH_DEVSEL = 0x040,
    APBH_DMA_BURST_SIZE = 0x050,
    APBH_DEBUG = 0x060,
    APBH_CH0 = 0x100,
    APBH_CH_STRIDE = 0x70,
    APBH_CH_CURCMDAR = 0x00,
    APBH_CH_NXTCMDAR = 0x10,
    APBH_CH_CMD = 0x20,
    APBH_CH_BAR = 0x30,
    APBH_CH_SEMA = 0x40,
    APBH_CH_DEBUG1 = 0x50,
    APBH_CH_DEBUG2 = 0x60,
    APBH_VERSION = 0x800,
};

#define APBH_CTRL0_SFTRST (1u << 31)
#define APBH_CTRL0_CLKGATE (1u << 30)
#define APBH_CTRL0_RESET 0xe0000000u
/* bits 27:16 are reserved and read as zero */
#define APBH_CTRL0_MASK 0xf000ffffu
#define APBH_BURST_SIZE_RESET 0x00555555u
#define APBH_DEBUG1_RESET 0x00a00000u
#define APBH_VERSION_VALUE 0x03010000u

/* The command word of a command structure, and of CHn_CMD. */
enum {
    APBH_CMD_COMMAND = 3u << 0,
    APBH_CMD_NO_XFER = 0,
    /* the peripheral's data to memory */
    APBH_CMD_WRITE = 1,
    /* memory to the peripheral */
    APBH_CMD_READ = 2,
    APBH_CMD_SENSE = 3,
    APBH_CMD_CHAIN = 1u << 2,
    APBH_CMD_IRQ = 1u << 3,
    APBH_CMD_NAND_LOCK = 1u << 4,
    APBH_CMD_WAIT4READY = 1u << 5,
    APBH_CMD_DEC_SEM = 1u << 6,
    APBH_CMD_WAIT4END = 1u << 7,
    APBH_CMD_HALT_ON_TERMINATE = 1u << 8,
    APBH_CMD_PIO_SHIFT = 12,
    APBH_CMD_PIO_MASK = 0xfu << 12,
    APBH_CMD_COUNT_SHIFT = 16,
};

/* Where a channel is. Its CHn_DEBUG1 state machine field is one value per state. */
typedef enum {
    /* nothing to run: never started, reset, or its semaphore ran out */
    APBH_IDLE,
    /* a chain ended on a command structure with no successor */
    APBH_ENDED,
    /* a structure is loaded and waits for the NAND to be ready */
    APBH_WAIT_READY,
    /* a structure has run and waits for the peripheral's end of command */
    APBH_WAIT_END,
    /* stopped by an error; only a channel reset leaves this */
    APBH_HALTED,
} ApbhState;

/* What the peripheral says of the command it was last given. */
typedef enum {
    APBH_DEVICE_DONE,
    APBH_DEVICE_BUSY,
    APBH_DEVICE_TERMINATED,
} ApbhDeviceState;

/*
 * The peripheral behind a channel. A command structure's PIO words load its registers,
 * word 0 first; `kick` follows the last of them and starts what they describe. Data then
 * moves in steps; a step that moves fewer bytes than asked is the peripheral ending the
 * transfer early.
 */
typedef struct ApbhDevice {
    void (*pio)(void *opaque, unsigned word, uint32_t value);
    void (*kick)(void *opaque);
    bool (*ready)(void *opaque);
    uint32_t (*to_memory)(void *opaque, uint8_t *buffer, uint32_t length);
    uint32_t (*from_memory)(void *opaque, const uint8_t *buffer, uint32_t length);
    ApbhDeviceState (*state)(void *opaque);
    /* the peripheral's sense line, which a sense command branches on: for the NAND
     * controller, a read-and-compare that failed or a wait for ready that timed out */
    bool (*sense)(void *opaque);
} ApbhDevice;

/* The memory the engine is a bus master on. False is a bus error. */
typedef struct ApbhMemory {
    bool (*read)(void *opaque, uint32_t address, void *buffer, uint32_t length);
    bool (*write)(void *opaque, uint32_t address, const void *buffer, uint32_t length);
} ApbhMemory;

typedef enum {
    /* read as 0, write dropped: an offset with no register */
    APBH_COUNT_NO_REGISTER,
    /* dropped: a write to a register that is read-only */
    APBH_COUNT_READ_ONLY,
    /* error interrupt, channel halted: a channel started with no peripheral behind it */
    APBH_COUNT_NO_DEVICE,
    /* a sense command found the peripheral's sense line true and took the chain its buffer
     * address points at (not a refusal: the error path of a chain, which a clean run
     * never takes) */
    APBH_COUNT_SENSE,
    /* error interrupt, channel halted: a chain longer than APBH_CHAIN_MAX */
    APBH_COUNT_CHAIN_TOO_LONG,
    /* error interrupt, channel halted: a command structure or a buffer outside memory */
    APBH_COUNT_BUS_ERROR,
    /* noted: the peripheral ended a command early */
    APBH_COUNT_TERMINATED,
    APBH_COUNT_KINDS,
} ApbhCount;

extern const char *const apbh_count_name[APBH_COUNT_KINDS];

typedef struct ApbhChannel {
    ApbhState state;
    uint32_t curcmdar;
    uint32_t nxtcmdar;
    uint32_t cmd;
    uint32_t bar;
    uint8_t semaphore;
    /* the peripheral ended the loaded structure's command early */
    bool terminated;
    /* command structures run since the channel last stopped */
    uint32_t run_length;
    const ApbhDevice *device;
    void *device_opaque;
} ApbhChannel;

typedef struct Apbh {
    uint32_t ctrl0;
    uint32_t ctrl1;
    uint32_t ctrl2;
    uint32_t channel_ctrl;
    uint32_t devsel;
    uint32_t burst_size;
    uint32_t debug;
    ApbhChannel channel[APBH_CHANNELS];
    const ApbhMemory *memory;
    void *memory_opaque;
    uint8_t bounce[APBH_CHUNK];
    uint32_t count[APBH_COUNT_KINDS];
} Apbh;

/* The block as it comes out of reset, on this memory. Peripherals are attached after. */
void apbh_init(Apbh *a, const ApbhMemory *memory, void *memory_opaque);
void apbh_attach(Apbh *a, unsigned channel, const ApbhDevice *device, void *opaque);
/* A power-on reset of the registers and channels; what is attached and counted stays. */
void apbh_reset(Apbh *a);

uint32_t apbh_read(Apbh *a, uint32_t offset);
void apbh_write(Apbh *a, uint32_t offset, uint32_t value);

/* The level of the block's one interrupt line. */
bool apbh_irq(const Apbh *a);

/* The peripheral behind a channel has something new to say: ready, or end of command. */
void apbh_poke(Apbh *a, unsigned channel);

#endif
