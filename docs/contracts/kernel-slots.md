# The kernel slots

Status: Built.

Source: `src/zlktr_services/delivery/slot.py`.

`xs kernel` writes one of the two slots that the loader starts an image from when the network gives
none. What all writers share is in [flash-writers.md](flash-writers.md). Which slot is started when
is the loader's [architecture.md](../../../xz-uboot/docs/architecture.md#boot-order-and-fallback).

## Implements

None.

## Interfaces

```sh
xs bootloader capture --out DIR
xs kernel plan a|b PACKAGE
xs kernel install a|b PACKAGE
xs kernel restore a|b PACKAGE
```

**The package** (kind `nand-slot`, schema 3) is made by xz-uboot from such a capture. It has one
slot's raw bytes before and after, the bytes it must read back through the error correction, and the
erase blocks that differ, in the order they are written. Refused unless:

- the loader build it names is published, and the slot is a whole one as that contract has it, with
  no bad block, the one named on the command line, and where the running kernel has it;
- for a FIT, its own tree agrees with the running kernel about the slot and every partition that
  image attaches (`ubi.mtd=`);
- the unit's boot partition is the one of the capture the package was made from, where the package
  has its hash, which binds it to that unit;
- each file is the one the manifest names;
- the blocks ascend, lie in the slot, and are exactly those that differ;
- it is for the verb.

## Behaviour

`install` and `restore` are one writer. The slot must be the package's before or, to go on with a
write that was stopped, be the same outside the package's blocks. Every block is on the unit and
checked first, then written by the bounded writer and read back raw. At the end the whole slot is
read through the error correction against the package, with no page lost in the slot's own count,
and the corrected bits are recorded.

The boot partition (raw), the environment and the other slot (through the error correction) are read
before and after and must be the same. Only the package's slot is written.

Just before the first write the slot is read a second time: outside the package's blocks it must be
the package's before, and the blocks still to write must be the ones found at first.

The slot before and after, and each run's result with what stopped it, are in the store's `slots/`.
The recovery image that the writer runs from stays in RAM, and the same package finishes a write
that was stopped.

## Limits and budgets

One erase block a step. The sizes are the loader contract's.

## How it is checked

`tests/unit/xs/test_slot.py`, which stops every block of an install and of a restore in the five
ways of [the loader's copies](loader-copies.md#how-it-is-checked). `tests/emulator/slot.py` runs in
the loader's suites.

## Open

None but [what all writers have open](flash-writers.md#open).
