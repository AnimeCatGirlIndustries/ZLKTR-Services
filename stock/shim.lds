/* SPDX-License-Identifier: GPL-3.0-only */
/* The shim as one block of SHIM_SIZE bytes: the header and code first, the stack in the rest.
 * BASE is given on the command line; build_shim.sh links at two and compares, which is the check
 * that nothing in it depends on where it runs.
 */
ENTRY(_start)
SECTIONS
{
	. = BASE;
	.shim : {
		*(.start)
		*(.text .text.*)
		*(.rodata .rodata.*)
		*(.data .data.*)
		*(.got .got.*)
		_used = .;
		. = 0x2000;		/* from the section's start */
	}
	.bss : { *(.bss .bss.*) *(COMMON) }
	/DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.ARM.attributes) *(.comment) *(.note*) }
}
ASSERT(SIZEOF(.bss) == 0, "the shim has no zeroed data: nothing clears it")
ASSERT(_used - BASE <= 0x1800, "the shim leaves its stack less than 2 KiB")
