# Payloads

`xs package` is the single packager for built Linux images. A Linux
payload is inspected, cataloged, served by TFTP and unpacked for kexec. The kernel and its trees are
xz-linux's (built into the kernel store by `xzk`); the roots and the deck program are zlktr-xz's (published
to the build store's `root/`); xz-uboot adds its memory checks around this command, and makes
the loader and kernel-slot packages `xs` writes to NAND ([loader copies](#loader-copies),
[kernel slots](#kernel-slots)). Neither consumer constructs its own image envelope.

In the examples `$ZLKTR_BUILD_DIR` stands for the machine's build store (`git config zlktr.build`); a shell
has the variable only where a caller set it.

```sh
xs package spec.toml --loader "$ZLKTR_BUILD_DIR"/loader/ID --plan
xs package spec.toml --loader "$ZLKTR_BUILD_DIR"/loader/ID --out build/recovery
xs image inspect build/recovery
xs image add recovery build/recovery --origin 'producer revision and build record'
xs image check recovery 'exact emulator result and payload hash'
xs load recovery --plan
xs load recovery
```

`--plan` on `package` validates local inputs. On `load` it also reads the running
controller and reports blockers; it uploads nothing and does not call kexec.
`image add` and `load` accept a boot file, a package directory or its `manifest.json`; `load` also
a catalog name. A load is a
kexec trial: nothing persistent changes and a power cycle returns the controller to
what it boots at power-on. `xs image check` records what an image passed, as a note in the
catalog; nothing gates on it.

### What the catalog admits and gives out

`xs image add` takes only what inspection passes, whichever form it is given: a FIT and nothing after it,
every component's hash, an ARM zImage, a tree for this controller, a command line the
rules below (`image/words.py`) accept and that agrees with the FIT about an initramfs. Through a package
directory or its manifest, the manifest must also say what the image is, and is kept beside the image
(`images/NAME/manifest.json`, its SHA-256 in the entry). A refusal says what is wrong with the file.
No recorded check and no emulator result is asked for: admission is about the bytes.

The entry records the image's length and SHA-256, and what inspection found: its target, profile and
image identity. The bytes stored are the ones inspected, written read-only. `xs select`, the TFTP server,
`xs export-tftp` and `xs load NAME` each take an image's bytes from the catalog in one read, checked
against the entry and inspected again, and use those bytes: a file changed or gone since it was added is
refused (`... is not the file that was added`, `... has no file in the store`), as is one that does not
pass today's inspection (`... does not pass inspection: why`), and nothing done to the store while a
transfer runs changes what it sends. An image an older `xs` added has no inspection in its entry
(`xs list` shows `not recorded`); it is given out on the same terms.

When the selected image is refused at a request, the server answers with a TFTP access violation and
records `error: refused: ...` in the journal. The boot loader does not retry that answer (it retries
any but "file not found" and "access violation"); it goes on to its NAND slots, as it does when nothing
is selected.

A load costs about 30 s from a package: the upload (about 1.2 MB/s over this
network, so 8 s for a 10 MB utility image), the preflight and checks through one
shared SSH connection, and about 10 s from kexec to the image answering by name.
Every load uploads the whole image, because the controller's RAM does not survive
the kexec. A change to the deck program alone will skip the kexec once the
supervisor can restart the program from a development binary; until then it takes
this same path, by design.

The TOML spec is version 2. Every package is a FIT; a spec that names `format` is refused, as are unknown
fields and ambiguous command lines:

| Field | Meaning |
|---|---|
| `schema = 2` | Input contract version |
| `profile` | `recovery`, `utility`, `release`, `diagnostic`, or `stock` (the vendor's 3.0 kernel behind its shim: [stock/README.md](../stock/README.md)) |
| `target` | `hardware` or `emulator`; must agree with the DTB and `emu` word |
| `kernel_release` | Expected Linux release; emulator acceptance checks it |
| `provenance` | Producer revision, changes and build evidence |
| `inputs.kernel`, `.dtb`, `.system_map`, and `.initrd` when the tree starts from one | Each has `path` relative to the spec and an exact `sha256`. The map bounds the kernel from the lower of `_text` and `_stext` to `_end`, and that must be the memory the zImage's size table states |

The command line has one home: the input tree's `/chosen/bootargs`, as the kernel project builds it.
A spec that still names `bootargs` is refused. `xs` judges no image: the line is its builder's, and `xs`
refuses it only when it is not literal words (it goes into device-tree source and shell lines) or already
carries the words `xs` adds, the identity and the delivery source. An `initrd` is packaged when the spec gives
one; a FIT without one needs a loader whose contract boots that. The spec's `profile` is a label `xs` records.
`image/words.py` reads `emu` (the emulator's tree) and `zlktr.profile=stock` (the stock kernel, delivered to
either machine) from the line; the supervisor reads its own words from `/proc/cmdline`.

Identity covers the input hashes (the tree's command line with them), target, profile and release.
Packaging appends `zlktr.image` to the tree's command line in a copy of the DTB. Inputs remain unchanged; the manifest distinguishes input DTB and
packaged DTB hashes. Changing boot policy changes identity and image bytes.
Delivery adds `zlktr.source`. The unit's Ethernet address has one home, the tree's `local-mac-address` on the
node the `ethernet0` alias names: the loader writes it there from the environment's `ethaddr` at every start,
and a kexec writes it into the tree it hands the new kernel, read from the running kernel's tree (else from the
environment's `ethaddr`, as the loader reads it). Nothing of the running command line crosses, so old isolation, development, init, UBI, partition and network arguments are
never inherited.

Output is `boot.itb`, its source `boot.its` and `manifest.json`. The JSON manifest has `schema = 1`, `kind = linux`,
input provenance, component hashes, image hash/length, identity, policy, tool and
packager hashes. Its referenced image must be inside the package directory.
Reading a manifest rechecks the image and compares its claims with its contents.
A renamed image remains recognizable from its contents, never its filename.

FIT contains inline ARM/Linux zImage and DTB components, and a gzip initramfs when the line starts from
one, with SHA-256 hashes. The default configuration selects them all; external data,
unsupported compression/hash types, invalid references, missing hashes and
corruption are refused. These hashes detect damage; signed boot is not enabled.
The FIT is made for one loader build, named by its directory (`--loader`: a published build,
the build store's `loader/ID`, or for xz-uboot's suites its build directory). Everything the loader decides is
read from that build's contract (contract.json, checked against the build's manifest): where the FIT is loaded,
where each component goes and how large it may be, the room for the decompressed kernel plus BSS (bounded by
System.map), and the configuration it starts (`conf-xz`). Its own mkimage and dtc, checked against the manifest,
build the FIT; the manifest records the build id and the contract's hash. The FIT is generated twice and compared
byte for byte.

Oversized layouts fail; nothing is truncated. A FIT is unpacked for kexec. `--fdtput` selects the host tool that
writes the command line into the tree; `--epoch` supplies the fixed image timestamp (default zero). Tool hashes
are recorded.

## What a utility image provides

What `xs` assumes of a running utility image to find it, load another image from it (`xs load`) and change its program (`xs deck`). A root is held to this list; the NAND writers'
tools (`mtd-block-write`, `nanddump`) are the recovery image's, not the utility image's.

| | What | Why |
|---|---|---|
| Name | eth0 by DHCP, sending the hostname `xdj-xz` | the router resolves that name; nothing else finds the unit |
| SSH | root by public key over the network; keys built in from a path given at build time, never tracked | every verb runs over it, as do xz-uboot's emulator suites |
| Commands | `sh cat uname readlink pidof awk df sha256sum mkdir rm mv chmod kill ls test umount nohup sleep` on PATH, and `kexec` (kexec-tools: `-l` with `--dtb`, `--initrd`, `--command-line`; `-e`; `-u`) | what the verbs run |
| Kernel interfaces | `/proc`, `/sys`, `/sys/kernel/kexec_loaded`, `/proc/device-tree/model`, cgroup2 at `/sys/fs/cgroup` | the load's preflight |
| RAM | `/tmp` a tmpfs with room for an image and 64 kB; `/run` a tmpfs | staging; the program's files |
| Supervisor | `/proc/1/exe` is `/sbin/supervisor`; on SIGTERM it restarts: stops the program and every service, syncs, lets the sticks and the flash root's volumes go, and with a kernel loaded (`/sys/kernel/kexec_loaded` 1) restarts into it by kexec, else through the loader | `xs load` hands over through that restart |
| Development plan | with `dev` on the line, the supervisor reads `/run/deck.path` at each program start; SIGTERM ends the program with status 0 and it is started again | `xs deck` |
| Watchdog | `/dev/watchdog` opened and fed within 30 s of the kernel's start | the loader starts it; the kernel feeds it only until then |

The command line is the tree's own; packaging adds `zlktr.image`, the loader `zlktr.source=tftp`, a kexec
`zlktr.source=kexec`. A root is handed over as one file, a gzip-compressed newc cpio of
at most 32 MiB, by path and SHA-256 outside its producer's working tree.

# Clean handoff

`load` checks target, kexec support and scratch RAM before any mutation. The payload's target must be the
running device, except for the `stock` profile, which has only the hardware form and is taken on the emulator's
machine too. One piece of code lets storage go before a kexec: under the supervisor (a utility or release image),
`xs` loads the kernel and asks PID 1 to restart (SIGTERM); the supervisor stops the program and every service,
syncs, lets the sticks and the flash root's `config` and `data` go, and restarts into the loaded kernel (if that
kexec returns, it restarts through the loader, and `xs` reports that the image did not answer). Without the
supervisor (the recovery image), `xs` starts the kernel with `kexec -e`, and refuses a running deck or mounted
storage: a mount with a device under it (a block or MTD device node, or a UBI volume), but for UBI volumes mounted
read-only; the kernel's own filesystems (proc, sysfs, tmpfs, pstore, tracefs and the like) hold nothing to release.
The NAND writers' preflight refuses the same. A failed
hand-over before the start unloads the kernel. `--plan` says which hand-over a load would take.

After admission, `load` uploads the three components and command line to tmpfs,
checks each remote SHA-256, runs `kexec -l`, rechecks cleanliness, then executes
kexec. A failed final cleanliness check unloads the staged kernel. Success needs
a changed boot ID and the expected image/source words over SSH. On hardware the
reconnect uses router DNS; emulator tests substitute only the SSH forward.
No kexec stage installs a bootloader, changes bootenv, arms a ROM selector or writes
NAND. TFTP selection is separate from a kexec load.

# Loader copies

A loader is a persistent NAND update, never a kexec or TFTP payload; `xs load` and `xs package` take
Linux only. The boot partition (mtd0) holds four FCB blocks, loader copy 1 at 0x100000 (what the ROM
starts at power-on: loader A) and loader copy 2 at 0x200000 (what it starts on a secondary restart, or
when copy 1 has no header: loader B). One copy is written at a time, from a nand-boot package.

```sh
xs bootloader capture --out unit/loader-snapshot   # boot, env, kernel_a, kernel_b, twice each
# xz-uboot: xzboot boot-package --copy 1|2 --snapshot ... --out ... --target hardware [--restore CAPTURE]
xs image inspect build/loader-update
xs bootloader plan build/loader-update
xs bootloader install build/loader-update          # or: restore, for a package that puts a captured copy back
xs bootloader arm build/loader-update
xs bootloader restart build/loader-update
```

`capture` reads the complete boot partition, the environment and both kernel slots (kernel_a,
kernel_b) twice each, requires equality, and keeps each as a raw file with its SHA-256. Raw capture
explicitly invokes BusyBox `nanddump`: its `-o` includes OOB, whereas mtd-utils uses that flag to omit OOB.

Copy 1, and only copy 1, may also be written from a running release, for a unit whose installed loader
cannot reach recovery: `xs bootloader plan|install|restore PACKAGE --writer FILE`. Which admission applies
is decided by what the controller runs, not by an option. From a release:

| Required | Refused otherwise |
|---|---|
| a development release: the supervisor as process 1, its root the system volume, `dev` on its command line (the word by which its supervisor honours the hold file below) | any image that is neither that nor recovery, a release without `dev` included |
| a package for copy 1 | copy 2: a release cannot name a restart of the second copy, and `arm` and `restart` are refused |
| `--writer`: the recovery build's block writer on this host, its hash the package's; it is staged in `/tmp`, which must not be `noexec`, and run from there | no writer named, or another one |
| the deck held stopped by the supervisor: `/run/deck.hold` present and no `deck` process (a development image's supervisor then still kicks the watchdog) | a deck program running |
| nothing mounted but the image's own filesystems, by type (ubifs from a UBI volume, tmpfs, proc, sysfs, devtmpfs, devpts, cgroup2, pstore, debugfs); no storage plugged in, mounted or not (`/sys/block` holds only the NAND's own devices); UBI not on the boot partition | a stick, plugged or mounted; a share of any type |

The steps, the read-backs and the resume are the same. The release's conditions are checked at admission and
again before each step, the first erase included; a write stopped by one says which and at which step, and the
same package resumes it once the condition holds again. A plan stages nothing.

All of this is asked of the running controller (its `/proc/cmdline`, `/proc/mounts`, `/sys/block`), so of the
image that is installed, whatever is built now. The list of filesystem types is what the installed development
release had mounted on the unit on 2026-12-22 with nothing plugged in. That a supervisor honours the hold file
is taken from `dev` on the command line, which is how the supervisor itself decides; it is not otherwise
probed, and the first step of a sitting waits three minutes with the deck held before anything is written.

A nand-boot package (schema 3, xz-uboot's) holds the boot partition's raw bytes before and after, the
environment as snapshotted, the bytes the copy must read back through ECC afterwards, and the steps
from before to after in the order they are written. xz-uboot validates the loader build and decides
everything NAND-specific: BCH parity, the FCBs (its build checks what they say), the firmware's place. The package
names the loader build it was made with (`contract`: build id and the contract's hash); `xs` reads that contract from
the loader store, and takes from it the NAND's page and erase sizes, the boot partition's size, each loader copy's
start and size and the FCB pages: `xs` keeps no NAND layout of its own. It checks the package against itself and that
contract before touching anything:
- the loader build is published and its contract is the one the package names; on a loader install, the loader
  fetches the boot file `xs` serves;
- the partition is the whole boot partition as the contract has it, with no bad blocks, and the copy is 1 or 2; on
  the controller, the running kernel must have `boot` at the number, place and size the package names, with the
  contract's page and erase sizes;
- each file is the one the manifest names, and the snapshot is the before and environment files;
- every step is one erase block: `fcb-redirect` and `fcb` in the four FCB blocks, `firmware` inside the
  package's copy; nothing in the other copy or anywhere else;
- the order keeps every valid FCB pointing at a complete copy through an interruption. Copy 1: all four
  FCBs redirected to copy 2 first (`fcb-redirect`, from the package's redirect file), then the copy's
  blocks, then all four FCBs returned to copy 1 with its new count (`fcb`). Copy 2: the copy's blocks,
  then the FCBs. The copy's blocks ascend; the FCB blocks go 3, 2, 1, 0, one at a time, so a torn FCB
  fails its checksum and the ROM takes the next;
- copy 1's redirect file is the before file with only its FCB blocks changed (each FCB pointing at copy 2: the
  loader build checks that). Copy 2 packages have no redirect file;
- each step's hashes chain from the before file to the after file, no step changes nothing, the steps
  end at the after file, and every block that differs between the two files has a step (copy 1 also
  redirects and returns an FCB whose final bytes are its old ones);
- the first two pages of every firmware block keep 0xFF in the bad-block marker byte; otherwise Linux
  and U-Boot would take the block as bad;
- it declares both copies' extents (`firmware_pages` within its copy, `other_copy.pages`);
- it names the hashes of the recovery `mtd-block-write` and `recovery-reboot` it was qualified with.

`plan` is read-only. It requires a clean recovery runtime, exact geometry with no bad blocks in boot,
the environment and both kernel slots, and the package's tool hashes. It finds where the boot partition
is in the package's steps: it must equal the image after some number of them, or differ from one only
in the next step's block. A changed byte anywhere else refuses the operation. With no step left, `plan`
reports the package written only when the copy also reads back through ECC as the package says.

`install` and `restore` are the same writer on different packages; it writes the remaining steps.
Every block is uploaded and hashed before the first erase, named by its step since an offset can
repeat. Before each step the partition is read whole and must be at that step, the block must hash to
the step's `before_sha256`, and the environment must be as it was when the run began. Then:
- before the first `fcb-redirect`, the other copy is read through ECC over its declared extent with no
  new uncorrectable page: from that step until the FCBs return, it is the copy the ROM starts;
- before the first `fcb`, the whole copy is read through ECC and must be the package's bytes with no new
  uncorrectable page. Raw bytes alone
  would pass a copy whose BCH parity is wrong, and the ROM, U-Boot and Linux all read a loader through ECC;
- the recovery `mtd-block-write` helper checks bounds and bad-block status, performs one erase, programs
  the block's pages that are not blank, and stops on the first error. It never skips, relocates or marks
  a block bad; general `nandwrite` may relocate after a program error even with `--noskipbad`;
- the block is read back raw and must hash to the step's `after_sha256`.

At the end the whole copy is read through ECC against the package, the boot partition must equal the
after file, and the environment and both kernel slots must be identical to what they were, read through
ECC (a factory copy's marginal cells read differently raw from one read to the next). Private
before/after captures and each run's result, with the error that stopped it, live in `store/bootloader/`.

Retrying the **same package** finishes an interrupted write: steps already done are skipped, and the
block a cut left partial is written again. A fresh write needs the environment as snapshotted; a
resumed or finished one does not, since the controller may have run its boot loader in between. A write
whose SSH command times out may still be running on the controller, so nothing is read back or retried
until the writer has exited. A partition that is at none of the package's steps has no automatic path:
it is repaired from a new snapshot. Writes persist immediately.

`arm` stages `/tmp/xs-loader/restart` in RAM after verifying that the package is written.
It does not change the selector. `restart` revalidates and executes Linux
RESTART2 with `secondary`; syscon-reboot-mode then sets only SRC_GPR10[30].
Modern U-Boot consumes that bit early. `--mode normal` requests an ordinary
restart after consumption; it does not independently clear a pending selector.
`restart` reports `selector_changed` true for `secondary`, since the restart sets it.
Power-on clears the volatile selection, but does not undo what was written.
Writing, arming and restart are separate unit-leased operations.

| Stage | Code |
|---|---|
| Spec, identity, DTB fixup, FIT packaging; the zImage header | `image/package.py`, `image/zimage.py` |
| Bounded FDT and FIT hash admission | `image/fdt.py`, `image/payload.py` |
| Catalog/selection, TFTP | `catalog.py`, `delivery/tftp/server.py` |
| What the controller is and runs, its RAM scratch, staging checked by hash | `delivery/remote.py` |
| Read-only load plan, kexec, the hand-over through the supervisor's restart | `delivery/kexec.py` |
| A failed flash root update and its restore on emulated machines it starts | `tests/emulator/flashroot_run.py` |
| FIT and utility-to-recovery kexec on an emulated machine it starts | `tests/emulator/kexec_run.py`, `tests/emulator/load.py` |
| nand-boot package admission, against its loader contract | `image/bootloader.py`, `image/loader.py` |
| Capture; loader copy plan and step writer, arming and restart | `delivery/bootloader.py` |
| Kernel slot plan and writer | `delivery/slot.py` |
| The writers' geometry, raw and ECC reads, bounded block writer, preflight | `delivery/nand_io.py` |
| Partitions by label: the running table and an image tree's, compared | `delivery/device.py` |
| Production loader and kernel-slot delivery through emulator SSH | `tests/emulator/bootloader.py`, `tests/emulator/slot.py` |

Paths above are under `src/zlktr_services/` except the tests. The ROM/NAND/TFTP
recovery test and unchanged-NAND cold-start proof live in sibling xz-uboot.

# Kernel slots

```sh
xs bootloader capture --out unit/slot-snapshot     # boot, env, kernel_a, kernel_b, twice each
# xz-uboot: xzboot builds a nand-slot package (install: a FIT; restore: the stock copy) bound to that capture
xs kernel plan a|b PACKAGE                         # read-only, from the recovery image
xs kernel install a|b PACKAGE
xs kernel restore a|b PACKAGE
xs select --clear xdj/boot.itb                     # loader B then finds no file and boots slot B
```

A nand-slot package (schema 3, xz-uboot's) holds one kernel slot's raw bytes before and after, the bytes
it must read back through ECC afterwards, and the erase blocks that differ, in write order. Everything
NAND-specific was decided when it was made. `xs` checks it against itself before touching anything:
- it names the loader build it was made with, published, whose contract gives the slot's size and the NAND's page
  and erase sizes;
- the partition is a whole kernel slot, kernel_a or kernel_b, as that contract has it, with no bad blocks, and it
  is the slot named on the command line; on the controller, the running kernel must have it at the number, place
  and size the package names;
- when the slot's new bytes are a FIT, the FIT's own tree must agree with the running kernel about the slot and every
  partition the new image attaches (`ubi.mtd=`), so the image never boots to another table than the one written;
- each file is the one the manifest names;
- the actions ascend, are erase-aligned and lie inside the slot, and are exactly the blocks that differ;
- the operation is the verb's.

Install and restore are the same writer. It runs from the recovery image, with the slots' geometry
checked. The slot must equal the package's before, or, to resume, match it outside the package's blocks.
Every block is staged and hashed first, then written with the bounded writer and read back raw. At the
end the whole slot is read through ECC and compared with the package, with no new uncorrectable page in
the slot's own count (mtdcore keeps one per partition); the corrected bits of that read are recorded.
The boot partition (raw), the environment and the other slot (through ECC, for a factory copy's marginal
cells) are read before and after and must be identical; only the package's slot is ever written. The
slot's own second read, just before the first write, holds it to position, not to bytes: outside the
package's blocks it must equal the package's before, and the blocks still to write must be the ones the
preflight found. The slot's before and after and each run's result, with any
error that stopped it, are kept in `store/slots/`.

At power-on the loader tries `xdj/boot.itb` by TFTP, then kernel_a, then kernel_b; after a restart that named the
second loader copy, kernel_b first. The recovery image the
writer runs from stays up in RAM, and the same package finishes an interrupted write.

# The flash root

`xs flashroot` lays a system volume out on a unit, for the root on the deck's own flash, and replaces the system of a
unit already laid out. A system volume is
zlktr-xz's store artifact (kind `system-volume`, in the root store): a UBIFS image and, in its manifest, the layout it
was made for, from xz-linux's `xz/docs/kernel/notes/flash-root.md`: the partition by name (`ubi`) with its start and
end, the erase size, and the volumes, `system` (64 MiB, holding the image), `config` (8 MiB) and `data` (the rest).
`xs` keeps none of that: it reads it from the manifest, and refuses when the running kernel has the partition anywhere
else or of another size.

```sh
xs flashroot plan "$ZLKTR_BUILD_DIR"/root/KEY      # read-only: the partition against the layout, its bad blocks,
                                                   #   nothing attached, the tools, the image, install or update
xs flashroot install "$ZLKTR_BUILD_DIR"/root/KEY   # a chip not laid out: save, ubiformat, attach, the volumes, the
                                                   #   image, read back, detach
xs flashroot update "$ZLKTR_BUILD_DIR"/root/KEY    # a laid-out chip: attach, save the system volume, the image into
                                                   #   it alone, read back, config and data proved unchanged, detach
xs flashroot restore store/flashroot/STAMP         # the way back from a recorded save: an install's, an update's
                                                   #   or a snapshot restore's
xs flashroot restore SNAPSHOT                      # the partition as a whole-NAND snapshot holds it
xs flashroot restore SAVED --plan                  # any restore up to its first write, and what it would write
```

Install lays a chip out; update changes its system; nothing else writes the partition. The plan says which a chip
takes, from its UBI volume table read off the flash through ECC, without attaching: `update` when every block carries
one UBI image whose table holds the layout's volumes in its order (`system` as volume 0), each sized one at its size
in whole logical blocks; `install` otherwise (stock's contents, a blank chip, another layout). Install refuses a chip
the plan calls `update`, because it would erase `config` and `data`; update refuses one it calls `install`.

It runs from the recovery image: its kernel has UBI and attaches nothing at boot (kernel `667da933` on), and its root
carries mtd-utils, which `xs` finds on its PATH and checks answer as mtd-utils. Once the partition is laid out, the
utility and release images attach it and the deck mounts `config` and `data`; nothing here detaches UBI. A unit's
partition is not blank (stock's settings, program and display data, two of them UBI), and an attach alone would take
stock's volume for its own, so the install starts by formatting the whole partition with `ubiformat`, which keeps the
erase counters it can read. Before that it saves the partition's good blocks through ECC (`nanddump --bb=skipbad`),
read twice and refused unless both reads are the same, under `store/flashroot/<stamp>/before.bin`, with the record of where they came from in `result.json`. Every save `xs`
makes before a write to the NAND, and the record that names it, is on the disk whole before the first write
(`util/keep.py`), so a write that fails, a controller that is gone or a computer that loses its power leaves a save
that restores. After a failure the restore runs on the same controller; if it says UBI is attached, or the
controller no longer answers, start it on the recovery image again first. The way back
takes only such a recorded save: the file must be the one the record names, and the running kernel must have the
partition where it was saved from, with the same bad blocks; it writes the save back with `nandwrite`, which skips the
same bad blocks, streamed over SSH (at 230 MiB it does not fit the controller's RAM). It leaves every page of all
0xFF erased (`--skip-all-ffs`, refused if the recovery image's `nandwrite` lacks it): written, such a page would carry
the ECC's parity, and UBI, which takes a page that reads 0xFF for free, would program it a second time without an
erase, which corrupts a NAND page. So besides the read-back through ECC against the save, a raw read (`nanddump -n -o`)
must find every page that reads 0xFF through ECC erased, data and spare area, but for a few bit flips.

A restore from a whole-NAND snapshot (a directory with `snapshot.json` and the chip's corrected data in `nand.data`, bad
blocks padded with 0xFF) puts the unit's partition back to that point whatever came between. The snapshot's data must
match its SHA-256 and every partition in it must have read the same twice. The partition's span is taken by offset,
so a snapshot from under stock's table serves as well as one from under ours. The bad blocks are the unit's now, by
position (`mtdinfo -M`, which must mark as many as the kernel counts), and are left out of what is written, as
`nandwrite` skips them; a block gone bad since the snapshot is refused if the snapshot holds anything for it. The
partition is saved first, as an install saves it, so the snapshot restore has its own way back; then it is erased,
written with its pages of 0xFF left erased, and read back through ECC and raw, as above.

On the emulator (2026-12-05, recovery `b430ae71` with root `4585c392`, on a copy of the unit's NAND after stage 2, with block
1486 marked bad): the plan said `update`; the restore of the pre-rollout snapshot, planned and then run, wrote
`30cf1b70` (the same bytes the unit's stage-2 install had saved) with block 1286 of the partition left out, bad then
and now; the plan then said `install`; the restore of its own save (`4313521a`, the after-stage-2 snapshot's partition
without the bad block) put the laid-out partition back, and the plan said `update` again. The install's read-back is the
image read through UBI against its SHA-256, and the volumes' names and sizes.

The update attaches the partition and refuses unless its volumes have the names and sizes the plan read. It hashes
`config` and `data` on the controller, saves the system volume's whole contents through UBI, read twice and refused
unless both reads are the same (and refused if the volume holds an interrupted update), under
`store/flashroot/<stamp>/system.bin`, then writes the image into the system volume alone with `ubiupdatevol`. UBI's
update marker makes that one step: an update cut short leaves the volume marked, and the release kernel's mount of a
marked volume is refused, so a half-written root is never mounted. It reads the image back through UBI, hashes
`config` and `data` again and refuses unless they are unchanged, and detaches. The way back from an update's save writes
the system volume alone the same way: the volumes must be named and sized as the update found them, while `config`
and `data` are left as they are now (a release that has run since has written them) and proved unchanged by the
restore itself, hashed before and after it, and the whole volume read back against the save. Every write to a unit's NAND needs
explicit authorization for that specific write.

On the emulator (2026-11-30, `tests/emulator/flashroot.py` on a copy of the unit's stock NAND): the install over stock's partition contents passed
in about 2 minutes; the release image then attached UBI from that flash, mounted `system` read-only and ran the
supervisor, which started the deck; the restore put stock's partition back and read back equal, in under 4 minutes.
On the unit (2026-12-05, from recovery `b430ae71` with root `4585c392`): the install of system volume `5e3c5789`
passed in about a minute, with its save recorded, and the utility image then attached the partition and mounted
`config` and `data`.
The update on the emulator (2026-12-05, from recovery `b430ae71` with root `4585c392`, on stock's NAND laid out with
`5e3c5789` and run once by the utility image, so `config` and `data` held its filesystems): the plan read the table
off the flash and said `update`; the update to `e472c9f9` saved the system volume and kept `config` and `data` the
same; the restore of its save put the old system back (the next update saved the same contents); a second update,
then the release image mounted `system` read-only from the chip and ran the supervisor, which mounted `config` and
`data` and unmounted them at the switch-off.
A failed update on the emulator (2026-12-27, `tests/emulator/flashroot_run.py`, from recovery `5673a1b1` with root
`8c56fed1`, `f0eb4c54` over `2521eee2`): the volume's write was cut half way and UBI held the volume as an interrupted
update. The restore put `system` back byte for byte with `config` and `data` unchanged, on the same controller with no
restart, and on another started on the same chip after the first was stopped at the cut. A failed install and a failed
snapshot restore have been undone in the unit tests only.
