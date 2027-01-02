# A replacement start

Status: Built.

Source: `src/zlktr_services/delivery/kexec.py`.

`xs load` starts an image on the running unit now, by kexec. Nothing is written to its flash, and
the next start from power is as ever.

## Implements

spec:system/what-the-unit-starts#replacement "The running system can start another in its place. The
loader has no part in it, and the network is not asked".

## Interfaces

```sh
xs load NAME|FILE|DIR --plan     # the same checks; changes nothing, and prints what stands in the way
xs load NAME|FILE|DIR
```

What the running system provides is in
[reaching-the-unit.md](reaching-the-unit.md#what-the-running-system-provides).

`xs unit status` says what the unit runs and, where that was a replacement start, which session made
it and when, as the journal has it. `xs load` says the same first. It is for information: nothing is
refused for it.

## Behaviour

| Step | |
|---|---|
| 1 | The image is [admitted](image-package.md#behaviour). It is for what the unit is, real or emulated. The running kernel has kexec with nothing loaded, and `/tmp` is RAM with room for the image |
| 2 | The first program is the supervisor, and no storage is mounted that its restart does not let go (below) |
| 3 | The kernel, the tree, the command line and the root, where the image has one, go into RAM, each checked there, and `kexec -l` loads them |
| 4 | Storage is looked at again, as the upload took a while |
| 5 | The supervisor is asked to restart (SIGTERM to process 1). It stops the program and every service, syncs, lets the storage go and starts the loaded kernel. If that start returns, it restarts through the loader, and `xs` says that the image did not answer |
| 6 | The unit answers by its name with a new boot id, the image's identity and `zlktr.source=kexec` |

**The new kernel** gets the image's own command line and `zlktr.source=kexec`. Nothing of the
running line goes over. Its tree has the unit's Ethernet address, from the running kernel's tree,
else from the environment's `ethaddr`, as the loader reads it. The host's `fdtput` writes it there,
and where there is one to write and no such tool the image is refused.

**Storage** is a mount with a device under it: a block or MTD device, or a UBI volume. Left mounted
it would cross into the new kernel. The restart lets go what is under `/run/stick/` and, but on the
recovery image, `config` and `data` at `/var/lib/`. Any other is refused, as one a person mounted at
a shell, but for UBI volumes mounted read-only. Refused too are a volume with another mount over it,
and a drive at a place that `/proc/mounts` writes with an escape: the restart would leave them. A
mount that a program still has in use at the restart is made read-only, or stays as the sync left
it. `xs` cannot see that before.

**In the journal:** `load` at the hand-over, and then one outcome.

| Entry | |
|---|---|
| `loaded` | with its seconds |
| `load FAILED` | with the reason: the hand-over did not go through, or no answer came |
| `load ended early` | a hang-up, an interrupt or a termination ended the command, or it lost its reader |

The last two have `handed_over`: the image may be running all the same where it is true. A command
ended while it asked for the restart cannot know whether that was heard. It leaves the kernel
loaded, and the next `xs load` says so. One that is killed leaves a `load` with no outcome. Any
failure between the kernel being loaded and the restart being asked for unloads it. Where `kexec -l`
itself or the look after it runs out of time the kernel may be left loaded, and the next says so
too.

It writes no loader, no environment and no flash, and does not change which image is selected.

## Limits and budgets

| | |
|---|---|
| RAM on the unit | the image's parts and 64 kB |
| The answer | 180 s after the start |

## How it is checked

`tests/unit/xs/test_load.py`, `test_load_says.py`. On the emulator, `tests/emulator/kexec_run.py`
loads the recovery images it is given one after the other: from the utility image, then from a
recovery image. Each must answer by name with a new boot id, a clean runtime and the Ethernet
address.

## Open

None.
