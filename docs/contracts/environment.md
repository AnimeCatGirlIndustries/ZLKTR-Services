# The environment partition

Status: Built.

Source: `src/zlktr_services/delivery/bootenv.py`.

`env` has the environment of the factory's loader, and in it the unit's identity. Ours reads it and
never writes it, so `xs` reads it, saves it and puts a saved block back. What all writers share is
in [flash-writers.md](flash-writers.md).

No setting on the unit chooses what it starts: our loader keeps no environment of its own.

## Implements

None. What the identity is for is [identity.md](../../../docs/specs/system/identity.md).

## Interfaces

```sh
xs bootenv show [--all]
xs bootenv write --file BLOCK
```

One block of 128 KiB at the partition's start, little-endian: a CRC-32 of the rest, then
`name=value` strings, each ended by a zero byte, and one zero byte more. There is one copy.

| Variable | Read by |
|---|---|
| `ethaddr` | the loader, at every start; the supervisor; `xs load`, where the running tree has none |
| `serial_num` | the supervisor |
| `release`, `rev_boot`, `rev_kernel`, `rev_rootfs`, `rev_apl` | nothing of ours |
| `ubifs_formatted` | the factory's system, which formats its settings and its GUI's partitions unless it is the literal `true` |

The factory's own defaults have none of these eight, so a wipe loses them. `show` prints them, and
names any that is missing. The Ethernet address is replaced and the serial number is not: what it
prints is private.

## Behaviour

It needs a running system that leaves the partition writable and has `flash_erase`: the recovery
image, or the factory's. Before the first step it refuses, with nothing changed, a partition that is
not there, that has a bad block or is read-only, and a system without that tool.

| Step | | Why |
|---|---|---|
| 1 | the block is read and saved in the store's `bootenv/` | the way back is a file, made before anything changes |
| 2 | the new one is put in RAM and checked there | nothing is erased until what will be written has arrived whole |
| 3 | `flash_erase` of the first erase block | flash is written only after an erase |
| 4 | `nandwrite` | |
| 5 | the block is read back and compared | |

A block that drops or changes one of the eight that the unit has is refused after step 1. Where the
block there does not decode there is nothing to keep them from, and a saved block put back is the
restore. A block that is there already is not written.

When a step from 3 on fails the unit is still running: do not turn it off, and write the block that
step 1 saved by the same command, which the message names.

## Limits and budgets

128 KiB, one erase block. 512 kB free in `/tmp`.

## How it is checked

`tests/unit/xs/test_bootenv.py`.

## Open

None but [what all writers have open](flash-writers.md#open).
