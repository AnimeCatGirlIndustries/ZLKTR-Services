# The flash's writers

Status: Built.

Source: `src/zlktr_services/delivery/device.py`, `nand_io.py`, `util/keep.py`, `image/loader.py`.

What the four commands that write the unit's flash have in common. Each has a contract of its own.

| Writes | Command | Contract |
|---|---|---|
| one of the loader's two copies, in `boot` | `xs bootloader` | [loader-copies.md](loader-copies.md) |
| a kernel slot, `kernel_a` or `kernel_b` | `xs kernel` | [kernel-slots.md](kernel-slots.md) |
| the flash root, `ubi` | `xs flashroot` | [flash-root.md](flash-root.md) |
| the environment, `env` | `xs bootenv write` | [environment.md](environment.md) |

When a unit's flash may be written is the umbrella's
[trials on the unit](../../../docs/development/unit.md#before). An image that is wrong can leave a
unit that does not start: have the factory's flash saved, and a way back checked, first.

## Implements

None.

## Interfaces

**The recovery image** is what the loader, slot and flash root writers ask for. Its kernel attaches
nothing at its start, every partition is writable under it, and its root has mtd-utils and
`mtd-block-write`, the [bounded writer](../../../zlktr-tools/docs/contracts/mtd-block-write.md) of
one erase block.

**A package** for a loader copy or a slot is the loader project's. It names the loader build it was
made with, and `xs` takes from that build's contract the page and erase sizes, the partitions' sizes
and the boot partition's layout. `xs` has no layout of its own.

## Behaviour

- **A partition by its label.** A writer finds what it writes by name in the running kernel's table,
  and where it starts from the running kernel's own tree, never by a fixed number or address. A
  package's partition must be where the running kernel has it. An image whose own tree has a
  partition elsewhere is refused, as it would start to another table than the one written.
- **Nothing in use is written under,** by three of them. The loader and slot writers refuse while
  the deck program runs, and while any storage is mounted but UBI volumes read-only that are not the
  root. The flash root's refuses any system but the recovery image, UBI attached to the partition,
  and a writer of its own that still runs. The environment's looks at none of this.
- **Saved first.** What is there is [on the host's disk whole](store.md#behaviour) before anything
  changes, but for a restore of a recorded save of the flash root, which is that save put back.
- **Read back after.** The loader and slot writers write one erase block at a time, read it back
  raw, and at the end compare the whole partition, and the partitions they must not change. The
  flash root is written and read through UBI. The environment is one block.
- **The same package again** finishes a write that was stopped, for a loader copy and a slot.
- **One at a time,** as [every change](one-change-at-a-time.md).

What a partition reads as raw can differ from one read to the next in the factory's pages, and is
the same through the error correction. So a copy that must not change is compared through it.

## Limits and budgets

In [reaching the unit](reaching-the-unit.md#limits-and-budgets). A write whose SSH command ran out
of time may still be running on the unit. The loader and slot writers read nothing back and try
nothing again until it has ended. The flash root's looks for one when its next command starts, and
the environment's does not look ([one change at a time](one-change-at-a-time.md)).

## How it is checked

`tests/unit/xs/test_device.py`, `test_keep.py`, and each writer's own. Every refusal in `slot.py`,
`nand_io.py`, `bootloader.py`, `device.py`, `flashroot.py`, `bootenv.py` and `remote.py` has a test
that fails without it, but three in `bootloader.py` that repeat what is known there already: the
partition's length in `position`; before a step its block's hash; and the copy's raw bytes before
the FCBs, which fails only for a contract that lays an FCB block in a loader copy. The parts of a
refusal that repeat another part have no test.

## Open

| Open | Done when |
|---|---|
| The writers go to a flash tool apart from `xs`, with one update of kernel and root that is done whole or goes back | that tool does it; its design is the loader's [flash-tool.md](../../../xz-uboot/docs/flash-tool.md) |
| A contract that lays an FCB block in a loader copy is not refused by `loader.py` | the flash tool refuses it, and the three repeated refusals go |
| A package that names no hash of the boot partition is taken by `slot.py`, and is so bound to no unit | it has its test, or is refused |
| The checks of the loader package's reader | each is looked at as the writers' were, and the package's form and its samples are read by U-Boot's own code before its hashes of the corrected data are relied on |
| A record of each install, that a selection is made by | defined for each writer |
