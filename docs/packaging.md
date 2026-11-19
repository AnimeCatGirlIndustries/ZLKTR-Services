# Linux payloads

`xs package` is the single packager for built XDJ-XZ Linux components. The same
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
`load` accepts a catalog name, boot file, package directory or `manifest.json`.
Loading a direct path needs `--unchecked`; adding it to the catalog and recording
its actual check keeps the usual verification gate. A check is an operator's
record, not a signature or an automatically inferred qualification.

The TOML spec is version 2. Unknown fields and ambiguous command lines fail:

| Field | Meaning |
|---|---|
| `schema = 2` | Input contract version |
| `format` | `fit` for modern U-Boot; `legacy` for stock U-Boot's multi-image |
| `profile` | `recovery`, `utility`, `release`, or `diagnostic` |
| `target` | `hardware` or `emulator`; must agree with the DTB and `emu` word |
| `kernel_release` | Expected Linux release; emulator acceptance checks it |
| `bootargs` | Complete literal policy, including `console` and `rdinit`; no shell syntax, duplicate keys, image identity or delivery-source assignment |
| `provenance` | Producer revision, changes and build evidence |
| `inputs.kernel`, `.dtb`, `.initrd`, `.system_map` | Each has `path` relative to the spec and an exact `sha256` |

`recovery` requires the `recovery` word and `/init`; `utility` requires `dev` and
`/init`; `release` uses `/init` without either word. `diagnostic` uses the utility
root with `dev` and `rdinit=/bin/sh`. The emulator additionally requires `emu`.
The supervisor reads these words from `/proc/cmdline`.

Identity covers the input hashes, format, target, profile, release and bootargs.
Packaging inserts `xzii.image` and the full resulting command line in a copy of
the DTB. Inputs remain unchanged; the manifest distinguishes input DTB and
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
No stage installs a bootloader, changes bootenv, arms a ROM selector or writes
NAND. TFTP selection is separate from a kexec load.

| Stage | Code |
|---|---|
| Spec, identity, DTB fixup, FIT/legacy packaging | `image/package.py`, `image/legacy.py` |
| Bounded FDT, FIT hash and legacy CRC admission | `image/fdt.py`, `image/payload.py`, `image/uimage.py` |
| Catalog/selection, TFTP | `catalog.py`, `delivery/tftp/server.py` |
| Read-only load plan, RAM staging and kexec | `delivery/kexec.py` |
| Disconnected-media application stop | `delivery/quiesce.py` |
| FIT/legacy and utility-to-recovery kexec on a leased emulator | `tests/emulator/load.py` |

Paths above are under `src/xzii_services/` except the test. The ROM/NAND/TFTP
recovery test and unchanged-NAND cold-start proof live in sibling xz-uboot.
