# Payloads

`xs package` is the single packager for built XDJ-XZ components. A Linux
payload is inspected, cataloged, served by TFTP and unpacked for kexec. xzii owns
kernel/root builds; xz-uboot adds its loader-build and memory checks around this
command. Neither consumer constructs its own image envelope.

```sh
xs package spec.toml --plan
xs package spec.toml --out build/recovery
xs image inspect build/recovery
xs image add recovery build/recovery --origin 'producer revision and build record'
xs image check recovery 'exact emulator result and payload hash'
xs load recovery --plan
xs load recovery
```

`--plan` on `package` validates local inputs. On `load` it also reads the running
controller and reports blockers; it uploads nothing and does not call kexec.
`load` accepts a catalog name, boot file, package directory, `manifest.json`, or a
package spec, which it packages into `store/trials/<image id>` first. A load is a
kexec trial: nothing persistent changes and a power cycle returns the controller to
its boot settings, so it needs no recorded check. That gate is `select`'s, for what
boots at power-on. A check is an operator's record, not a signature or an
automatically inferred qualification.

A load costs about 30 s from a package: the upload (about 1.2 MB/s over this
network, so 8 s for a 10 MB utility image), the preflight and checks through one
shared SSH connection, and about 10 s from kexec to the image answering by name.
Every load uploads the whole image, because the controller's RAM does not survive
the kexec. A change to the deck program alone will skip the kexec once the
supervisor can restart the program from a development binary; until then it takes
this same path, by design.

The TOML spec is version 2. Unknown fields and ambiguous command lines fail:

| Field | Meaning |
|---|---|
| `schema = 2` | Input contract version |
| `format` | `fit` for modern U-Boot; `legacy` for stock U-Boot's multi-image |
| `profile` | `recovery`, `utility`, `release`, `diagnostic`, or `stock` (the vendor's 3.0 kernel behind its shim: [stock/README.md](../stock/README.md)) |
| `target` | `hardware` or `emulator`; must agree with the DTB and `emu` word |
| `kernel_release` | Expected Linux release; emulator acceptance checks it |
| `provenance` | Producer revision, changes and build evidence |
| `inputs.kernel`, `.dtb`, `.initrd`, `.system_map` | Each has `path` relative to the spec and an exact `sha256`. The map bounds the kernel from the lower of `_text` and `_stext` to `_end`, and that must be the memory the zImage's size table states |

The command line has one home: the input tree's `/chosen/bootargs`, as the kernel project builds it.
A spec that still names `bootargs` is refused. The tree's words must be literal, with `console` and
`rdinit`, and no shell syntax, duplicate keys, image identity or delivery source.
`recovery` requires the `recovery` word and `/init`; `utility` requires `dev` and
`/init`; `release` uses `/init` without either word. `diagnostic` uses the utility
root with `dev` and `rdinit=/bin/sh`. `stock` requires `xzii.profile=stock` (a word with a value: a bare
word would reach the stock init as an argument), `/init`, none of the supervisor's words, and the FIT
format: stock loader A takes tags, not a tree, and its multi-image is `stock/tftp.py`'s. The emulator
additionally requires `emu`.
The supervisor reads these words from `/proc/cmdline`.

Identity covers the input hashes (the tree's command line with them), format, target, profile and release.
Packaging appends `xzii.image` to the tree's command line in a copy of the DTB. Inputs remain unchanged; the manifest distinguishes input DTB and
packaged DTB hashes. Changing boot policy changes identity and image bytes.
Delivery adds `xzii.source`; kexec carries only `xzii.utility.mac` from the source
runtime when the target does not specify it. Old isolation, development, init,
UBI, partition and network arguments are never inherited implicitly.

Output is `boot.itb` (FIT) or `boot.img` (legacy), `manifest.json`, and `boot.txt`;
FIT also includes `boot.its`. The JSON manifest has `schema = 1`, `kind = linux`,
input provenance, component hashes, image hash/length, identity, policy, tool and
packager hashes. Its referenced image must be inside the package directory.
Reading a manifest rechecks the image and compares its claims with its contents.
A renamed image remains recognizable from its header, never its filename.

FIT contains inline ARM/Linux zImage, gzip initramfs and DTB components with
SHA-256 hashes. The default configuration selects all three; external data,
unsupported compression/hash types, invalid references, missing hashes and
corruption are refused. These hashes detect damage; signed boot is not enabled.
FIT loads at 0x18000000, with components at 0x12000000 (kernel), 0x13000000 (DTB)
and 0x14000000 (initramfs). System.map bounds decompressed kernel plus BSS below
0x12000000. FIT is generated twice and compared byte for byte.

Legacy uses the stock 0x10800000 load and 7 MiB read contract. It appends the DTB
to zImage and pads the kernel component so the initramfs survives decompression
and self-relocation. Oversized or overlapping layouts fail; there is no automatic
switch of format or silent truncation. Both formats can be unpacked for kexec.
`--mkimage`, `--dtc` and `--fdtput` select host tools; `--epoch` supplies the fixed
image timestamp (default zero). Tool hashes are recorded.

# Clean handoff

`load` checks target, kexec support, scratch RAM and current storage before any
mutation. It refuses a running deck or any mounted filesystem outside the RAM
and kernel pseudo-filesystem allowlist, including read-only storage mounts.
The recovery profile has no deck or automounter and is suitable for this path.

For a utility supervisor, `xs load IMAGE --stop-deck` first requires all block
storage to be physically disconnected. It stages and loads the kernel, freezes
the application cgroup, kills its existing tasks to release descriptors, and
normally unmounts any detached USB mount. This discards unsaved application
state; it is not an eject/save operation. NAND and other storage mounts are
refused. SSH, PID 1 and the watchdog must remain outside that group. Restarted
children are held once the supervisor places them in the group; the final check
requires every visible deck task to be held there. No forced or lazy unmount is
used. A failed handoff unloads kexec and unfreezes the group when this call froze
it, restoring the supervisor's restart policy. Use `--stop-deck --plan` to review
these prerequisites without changes.

After admission, `load` uploads the three components and command line to tmpfs,
checks each remote SHA-256, runs `kexec -l`, rechecks cleanliness, then executes
kexec. A failed final cleanliness check unloads the staged kernel. Success needs
a changed boot ID and the expected image/source words over SSH. On hardware the
reconnect uses router DNS; emulator tests substitute only the SSH forward.
No kexec stage installs a bootloader, changes bootenv, arms a ROM selector or writes
NAND. TFTP selection is separate from a kexec load.

# Loader B updates

`format = "nand-loader"` uses the same `xs package SPEC --plan/--out DIR`
interface, with a separate `kind = "bootloader"` manifest. It is a persistent
NAND update, never a kexec or TFTP payload. `xs load` accepts Linux only.

The spec contains exactly `schema = 2`, `format`, `target`, `provenance` and
`inputs`. Each input has a path and SHA-256: `boot_raw` and `env_raw` are complete
mainline GPMI raw captures, `firmware_raw` contains physical BCH-encoded pages,
and `writer`/`reboot` pin the recovery executables. xz-uboot's `loader-package`
validates the modern ROM/plugin build and supplies this spec; services owns
FCB encoding, raw-layout conversion, protected regions and update order.

```sh
xs bootloader capture --out unit/loader-snapshot
# xz-uboot: xzboot loader-package --snapshot ... --out ... --target hardware
xs image inspect build/loader-update
xs bootloader plan build/loader-update
xs bootloader install build/loader-update
xs bootloader arm build/loader-update
xs bootloader restart build/loader-update
```

`capture` reads the complete boot partition, the environment and both kernel slots (kernel_a,
kernel_b) twice each, requires equality, and keeps each as a raw file with its SHA-256.
`plan` is read-only. It requires a clean recovery runtime, exact geometry, no
bad blocks in boot/environment, two intact FCB copies and the qualified tool
hashes. Both bind the controller to the package's snapshot; a changed protected
byte refuses the operation. Raw capture explicitly invokes BusyBox `nanddump`:
its `-o` includes OOB, whereas mtd-utils uses that flag to omit OOB.

`install` changes only the declared erase blocks in loader B and shared FCB
records inside mtd0. B is programmed and read back before FCB copies 3, 2, 1, 0
are updated individually. It preserves A, DBBT, environment and kernel slots.
Each complete erase-block image is uploaded and hashed before any erase. The
recovery `mtd-block-write` helper checks bounds and bad-block status, performs
one erase and raw page programs, and stops on the first error. It never skips,
relocates or marks a block bad. General `nandwrite` is unsuitable here because
its program-error recovery may relocate even with `--noskipbad`.

The package's firmware must leave 0xFF in the bad-block marker byte of the first
two pages of every B block; otherwise Linux and U-Boot would take the block as bad.

Every block gets raw readback. Before the first FCB copy changes, B is also read
through ECC and must give the firmware's data with no new uncorrectable page:
raw bytes alone would pass firmware whose BCH parity is wrong, and the ROM,
U-Boot and Linux all read B through ECC. `plan` reports an installation as
complete only when both reads match. The final whole boot partition must match
the manifest, and the environment must not change while `install` runs. Private
before/after captures and each run's result, with the error that stopped it,
live in `store/bootloader/`.

Retrying the **same package** can finish an interruption when the protected bytes
of the boot partition still match and two old-or-new FCB blocks remain intact;
already matching blocks are skipped. A fresh installation needs the environment
as snapshotted; a resumed one does not, since the controller may have run its boot
loader in between. A write whose SSH command times out may still be running on the
controller, so nothing is read back or retried until the writer has exited. If the
interruption leaves fewer than two intact FCB copies, no automatic path remains:
the controller still boots A, and B is repaired from a new snapshot by hand. Writes
persist immediately.

`arm` stages `/tmp/xs-loader/restart` in RAM after verifying the installation.
It does not change the selector. `restart` revalidates and executes Linux
RESTART2 with `secondary`; syscon-reboot-mode then sets only SRC_GPR10[30].
Modern U-Boot consumes that bit early. `--mode normal` requests an ordinary
restart after consumption; it does not independently clear a pending selector.
`restart` reports `selector_changed` true for `secondary`, since the restart sets it.
Power-on clears the volatile selection, but does not undo the installed B/FCBs.
Installation, arming and restart are separate unit-leased operations.

| Stage | Code |
|---|---|
| Spec, identity, DTB fixup, FIT/legacy packaging | `image/package.py`, `image/legacy.py` |
| Bounded FDT, FIT hash and legacy CRC admission | `image/fdt.py`, `image/payload.py`, `image/uimage.py` |
| Catalog/selection, TFTP | `catalog.py`, `delivery/tftp/server.py` |
| Read-only load plan, RAM staging and kexec | `delivery/kexec.py` |
| Disconnected-media application stop | `delivery/quiesce.py` |
| FIT/legacy and utility-to-recovery kexec on a leased emulator | `tests/emulator/load.py` |
| Loader package, FCB and raw NAND layout | `image/bootloader.py`, `image/nand.py` |
| Loader capture, plan, bounded installation, arming and restart | `delivery/bootloader.py` |
| Production loader delivery through emulator SSH | `tests/emulator/bootloader.py` |

Paths above are under `src/xzii_services/` except the test. The ROM/NAND/TFTP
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
- the partition is exactly kernel_a (mtd3, at 0x500000) or kernel_b (mtd4, at 0xf00000), 10 MiB, 128 KiB
  erase blocks, no bad blocks, and it is the slot named on the command line;
- each file is the one the manifest names;
- the actions ascend, are erase-aligned and lie inside the slot, and are exactly the blocks that differ;
- the operation is the verb's.

Install and restore are the same writer. It runs from the recovery image, with the slots' geometry
checked. The slot must equal the package's before, or, to resume, match it outside the package's blocks.
Every block is staged and hashed first, then written with the bounded writer and read back raw. At the
end the whole slot is read through ECC and compared with the package, with no new uncorrectable page in
the slot's own count (mtdcore keeps one per partition); the corrected bits of that read are recorded.
The boot partition, the environment and the other slot are read before and after and must be identical;
only the package's slot is ever written. The slot's before and after and each run's result, with any
error that stopped it, are kept in `store/slots/`.

The stock loader A boots kernel_a at every power-on (`kernel_bank=A`) and never reads kernel_b. So a
power cycle is unaffected by what kernel_b holds, and starts whatever kernel_a holds: from the first
erased block of a kernel_a write until the package is complete, a power-on through loader A has no whole
kernel there. The recovery image the writer runs from stays up in RAM, and the same package finishes the
write.
