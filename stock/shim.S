/* SPDX-License-Identifier: GPL-3.0-only */
/* What stands in front of the 3.0 zImage when a modern loader or kexec starts it: entered with a
 * device tree in r2, it writes the tag list (shim.c) and enters the zImage as stock loader A
 * does: r0 = 0, r1 = the board's number, r2 = the list.
 *
 * It begins with a zImage header of its own, so kexec's loader and `xs package` take the whole as
 * a zImage. shim.py writes the three words that depend on the kernel behind it. The image is
 * SHIM_SIZE bytes: this code, shim.c, and the stack in what is left; the zImage follows it.
 * Position independent: loader B runs it at 0x12000000, kexec at 0x10008000.
 */
#define SHIM_SIZE	0x2000
#define BOARD_NUMBER	3980		/* MACH_TYPE_MX6Q_SABRESD, which the 3.0 board file answers to */
#define TAGS		0x10000100	/* where stock loader A puts the list */

	.syntax	unified
	.arm
	.section .start, "ax"
	.globl	_start
_start:
	b	reset
	.rept	8
	nop
	.endr
	.word	0x016f2818		@ 0x24: an ARM zImage
	.word	0			@ 0x28: its start
	.word	0			@ 0x2c: its end, the length of this and the zImage (shim.py)
	.word	0x04030201		@ 0x30: little endian
	.word	0x45454545		@ 0x34: a table follows
	.word	table - _start
table:
	.word	6			@ words in this entry
	.word	0x5a534c4b		@ the kernel's sizes
	.word	0			@ 0x44: where the image holds the unpacked kernel's length (shim.py)
	.word	0			@ 0x48: the kernel's bss (shim.py)
	.word	0x8000			@ the kernel's offset in memory
	.word	0x10000			@ the unpacker's heap
	.word	0			@ the table's end

reset:
	msr	cpsr_c, #0xd3		@ supervisor mode, interrupts masked
	adr	r4, _start
	add	sp, r4, #SHIM_SIZE
	mov	r0, r2
	bl	shim_main
	cmp	r0, #0
	/* No list: stay here. After loader B its watchdog, started before the jump, resets the unit
	 * within a minute. After a kexec the watchdog runs only if the kernel before had it open
	 * (xzii's supervisor opens it); if not, the unit stays here until a power cycle.
	 */
1:	bne	1b
	mov	r0, #0
	movw	r1, #BOARD_NUMBER
	movw	r2, #(TAGS & 0xffff)
	movt	r2, #(TAGS >> 16)
	add	r3, r4, #SHIM_SIZE
	bx	r3			@ the zImage's first instruction
