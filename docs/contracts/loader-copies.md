# The loader's copies

Status: Built.

Source: `src/zlktr_services/delivery/bootloader.py`, `image/bootloader.py`.

`xs bootloader` writes one of the two copies of the loader in the unit's flash, from a package that
xz-uboot makes. What all writers share is in [flash-writers.md](flash-writers.md).

The boot partition has four FCB blocks, which tell the boot ROM where the two copies are. Which copy
the ROM starts is the loader's
[architecture.md](../../../xz-uboot/docs/architecture.md#from-power-on-to-linux). A loader is never
started by kexec or from the network: `xs load` and `xs package` take Linux alone.

## Implements

None.

## Interfaces

```sh
xs bootloader capture --out DIR            # boot, env, kernel_a and kernel_b, each read twice
xzboot boot-package --copy 1|2 --snapshot DIR --out PACKAGE --target hardware [--restore CAPTURE]
xs image inspect PACKAGE
xs bootloader plan PACKAGE
xs bootloader install PACKAGE              # or restore, for a package that puts a saved copy back
xs bootloader arm PACKAGE [--mode secondary|normal]
xs bootloader restart PACKAGE [--mode secondary|normal]
```

`capture` refuses two reads that differ, and keeps each region as a raw file with its SHA-256.

**The package** (kind `nand-boot`, schema 3) has the boot partition's raw bytes before and after,
the environment as it was, the bytes the copy must read back through the error correction, and the
steps from before to after in the order they are written. xz-uboot decides all that is the flash's
own: the correction codes, the FCBs, the firmware's place. `xs` checks it against itself and the
contract of its loader build before it touches anything:

| | Refused unless |
|---|---|
| The loader build | it is published and its contract is the one named, and that loader fetches the file `xs serve` gives |
| The partition | it is the whole boot partition as the contract has it, with no bad block, where the running kernel has `boot`, and the copy is 1 or 2 |
| The files | each is the one the manifest names, and the snapshot is the before and environment files |
| Each step | it is one erase block: `fcb-redirect` and `fcb` in the FCB blocks, `firmware` inside the package's copy, and nothing anywhere else |
| The order | an FCB that reads points at a whole copy, whenever it is stopped. Copy 1: the four FCBs to copy 2, from the package's redirect file; the copy's blocks; the four FCBs back. Copy 2: the copy's blocks; the FCBs. The copy's blocks ascend. The FCBs go 3, 2, 1, 0, so that the ROM passes over a torn one for the next |
| The redirect file | copy 1's is the before file with only its FCB blocks changed. Copy 2 has none |
| The chain | each step's hashes lead from the before file to the after file, no step changes nothing, and every block that differs has a step |
| The bad-block marks | the first two pages of each firmware block keep 0xFF in that byte; else Linux and the loader take the block for bad |
| The extents | both copies' are stated, and the package's is inside its copy |
| The tools | the hashes of the recovery image's `mtd-block-write` and `recovery-reboot` are those it was qualified with |

## Behaviour

`plan` reads only. It asks for a clean recovery image and the exact sizes, with no bad block in
`boot`, `env` and both slots, for the recovery image's two tools as the package names them, and for
a kernel that has the restart named `secondary`. The partition must be the image after some number
of the steps, or differ from one in the next step's block alone. A byte changed anywhere else is
refused. With no step left it says the package is written only when the copy also reads back through
the error correction.

`install` and `restore` are one writer, which writes the steps that are left:

| When | |
|---|---|
| Before the first erase | every block is on the unit and checked there, named by its step |
| Before each step | the unit has not restarted and is still clean, the partition read whole is at that step, and the environment is as it was at the run's start |
| Before the first `fcb-redirect` | the other copy reads through the error correction with no page lost: it is the one the ROM starts until the FCBs are back |
| Before the first `fcb` | the whole copy reads through the error correction as the package has it, with no page lost. Raw bytes alone would pass a copy whose correction codes are wrong, and everything reads a loader through them |
| Each step | one erase, then the pages that are not blank, by the bounded writer. It stops at the first error, never skips, moves or marks a block. Read back raw, the block must be the step's |
| At the end | the copy through the error correction, the partition against the after file, and the environment and both slots as they were |

**Stopped on the way,** the same package finishes it: steps done are passed over, and a block left
half done is written again. A new write needs the environment as it was in the snapshot. One that
goes on does not, as the unit may have run its loader since. A partition at none of the package's
steps has no way on of itself: it is put right from a new snapshot.

Each run's captures before and after, and its result with what stopped it, are in the store's
`bootloader/`.

**Into the other copy.** `arm` looks that the package is written and puts a restart script in RAM.
`restart` looks again and restarts, by Linux's named restart `secondary`, which sets the one bit the
ROM reads. The loader clears that bit early, and power does. `--mode normal` asks for an ordinary
restart: a kernel that has the
[restart words](../../../xz-linux/xz/docs/kernel/spec/README.md#the-restart-words) clears a bit that
is waiting, and an older one leaves it. Writing, arming and restarting are separate, and none undoes
what was written.

## Limits and budgets

One erase block a step, and 2,048 kB free in `/tmp`. The sizes are the loader contract's.

## How it is checked

`tests/unit/xs/test_bootloader.py`. It stops every step of both copies' packages in five ways:
before the erase, torn, erased, after the first page, before the last. Each time the writer must
find where the partition is, the same package must finish it, and the ROM must have a whole copy to
start. `tests/emulator/bootloader.py` runs in the loader's suites, on a machine started from its
boot ROM.

Raw reads name BusyBox's `nanddump`: its `-o` takes the spare area in, where mtd-utils' leaves it
out.

## Open

None but [what all writers have open](flash-writers.md#open).
