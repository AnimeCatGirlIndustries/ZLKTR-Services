# The flash root

Status: Built.

Source: `src/zlktr_services/delivery/flashroot.py`.

`xs flashroot` lays out the partition that the installed system keeps its larger part in, changes
that system, and puts either back. What all writers share is in
[flash-writers.md](flash-writers.md).

## Implements

None.

## Interfaces

```sh
xs flashroot plan VOLUME              # reads only: install or update, and what stands in the way
xs flashroot install VOLUME           # a unit that is not laid out
xs flashroot update VOLUME            # one that is: its system alone
xs flashroot restore SAVED            # what an install, an update or a snapshot's restore saved
xs flashroot restore SNAPSHOT         # the partition as a snapshot of the whole flash has it
xs flashroot restore ... --plan       # all up to the first write, and what would be written
```

**A system volume** (kind `system-volume`, zlktr-xz's, in the build directory's `root/`) is a UBIFS
image, and in its manifest the layout it was made for, from xz-linux's
[flash-root.md](../../../xz-linux/xz/docs/kernel/notes/flash-root.md): the partition by its name,
where it starts and ends, the erase size, and the volumes `system`, `config` and `data`. `xs` has
none of that itself, but for two names that a restore looks for: the partition `ubi` and the volume
`system`. It refuses when the running kernel has the partition elsewhere or of another size.

**A snapshot** is a directory with `snapshot.json` and the flash's corrected data in `nand.data`,
bad blocks as 0xFF.

It runs from the recovery image, whose mtd-utils are found on its PATH and must answer as such.

## Behaviour

**Install or update.** The plan reads the partition's table of volumes off the flash, without
attaching it. It says `update` when every block is of one UBI image whose table has the layout's
volumes in its order and sizes, and `install` for anything else: the factory's contents, a blank
partition, another layout. `install` refuses a unit the plan calls `update`, as it would erase
`config` and `data`, and `update` refuses the other.

**An install** formats the whole partition first. It is not blank: two of the factory's volumes in
it are UBI's, and an attach alone would take one for ours.

| Step | |
|---|---|
| 1 | the partition's good blocks are read twice through the error correction, must be the same, and are saved |
| 2 | `ubiformat`, which keeps the erase counts it can read; attach; the volumes |
| 3 | the image into `system`, read back through UBI against its SHA-256, and the volumes' names and sizes |
| 4 | detach |

**An update** writes `system` alone.

| Step | |
|---|---|
| 1 | attach; the volumes are named and sized as the plan read |
| 2 | `config` and `data` are hashed on the unit. `system` is read twice through UBI, must be the same and hold no update that was stopped, and is saved |
| 3 | the image into `system` by `ubiupdatevol`. UBI marks the volume until it is whole, and the kernel does not mount a marked one: a root half written is never started |
| 4 | read back; `config` and `data` hashed again, and refused unless they are as they were; detach |

**The way back** takes only a save that is recorded: the file is the one its record names, and the
partition is where it was saved from and, for a whole one, with as many bad blocks. Nothing is saved
of what it writes over, but by a snapshot's restore.

- An install's save is the whole partition. It is erased and written from the host as a stream, as
  it does not fit the unit's RAM. Every page that is all 0xFF is left erased. Written, it would
  carry the error correction's code, and UBI, which takes a page that reads 0xFF for free, would
  write it a second time with no erase between, which spoils it. So besides the read-back through
  the error correction a raw read must find each of those pages erased, but for fewer than 16
  flipped bits.
- An update's save is `system`. `config` and `data` stay as they are now, and are proved unchanged.
- A snapshot is taken by the partition's span, so one made under the factory's table serves too. Its
  data must be as its SHA-256 says, and each partition in it must have read the same twice. The bad
  blocks are the unit's now; one gone bad since is refused if the snapshot has anything in it. The
  partition is saved first, as an install saves it.

After a failure the restore runs on the same unit as it is. If it says that UBI is attached, or the
unit no longer answers, start the recovery image again first.

Saves are in the store's `flashroot/STAMP/`: `before.bin` or `system.bin`, and `result.json`.

Once the partition is laid out the utility and release images attach it, and their supervisor mounts
`config` and `data`. Nothing here detaches what an image attached.

## Limits and budgets

| | |
|---|---|
| The partition and its volumes | the sizes of the [layout](../../../xz-linux/xz/docs/kernel/notes/flash-root.md#the-proposed-map) |
| An install; a restore of the whole partition | minutes, on a unit as on the emulator. The limits are in [reaching the unit](reaching-the-unit.md#limits-and-budgets) |

## How it is checked

`tests/unit/xs/test_flashroot.py`. On the emulator: `tests/emulator/flashroot.py` on a copy of a
flash, and `flashroot_run.py`, which cuts an update half way through, once with the unit still
answering and once with it gone, and undoes each by `restore`, with every volume compared.

An install and a snapshot's restore that are stopped and put back are in the unit tests alone. What
has been written and started on a real unit is in the loader's
[status.md](../../../xz-uboot/docs/status.md).

## Open

None but [what all writers have open](flash-writers.md#open).
