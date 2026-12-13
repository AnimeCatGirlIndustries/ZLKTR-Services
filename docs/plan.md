# Plan

What works, what is next, and in what order.

The [controller lifecycle development plan](controller-lifecycle-plan.md) tracks the release contract,
admission, update/restoration, portability and emulator-parity work, with a concrete next-session handoff.

## Works

| Part | Command |
|---|---|
| The controller boots from the network by DHCP; nothing on it names an address | [network.md](network.md) |
| The catalog of images, and which one the controller boots | `xs image add/check/rename/remove`, `xs list`, `xs select` |
| The TFTP server: `xdj/boot.itb`, the FIT chosen with `xs select` | `xs serve`, `xs export-tftp DIR` |
| Linux packaging and inspection | `xs package`, `xs image inspect`; [payload contract](packaging.md) |
| Running an admitted image from a clean runtime | `xs load NAME_OR_PATH`, `--plan` for read-only prep |
| Either loader copy written from xz-uboot's nand-boot package (declared bytes, ordered steps): copy 1 out of the ROM's sight from its first step to its last, raw read-back per step, ECC read-back before the FCBs and at the end, resumable | `xs bootloader capture/plan/install/restore/arm/restart`; [delivery contract](packaging.md#loader-copies) |
| Every NAND partition writable under a utility or recovery image (xz-linux's trees have no read-only partition) | the image as built |
| Both loader copies are the modern U-Boot; at power-on: TFTP, then kernel_b, then kernel_a | xz-uboot's install record; [boot-settings.md](boot-settings.md) |
| The environment partition (the unit's identity): read, saved, a saved block written back | `xs bootenv show`, `xs bootenv write --file` |
| The controller found by name | `xs unit status`, `xs unit ssh` |
| Nothing of another project is imported: the kernels, roots and loader and slot packages arrive as built files with manifests, each refused unless its manifest says so; the emulated machine is started by xz-uboot's suites | `pyproject.toml` |
| One holder at a time for the controller, the emulator, a kernel build | `xs lease` |
| Kernel builds from the kernel project (xz-linux, branch `xdj-xz/7.3`): one per set of inputs, in the build store's `kernel/<key>` with a manifest | `xzk build/key/path/require` |

## Next

In order.

| # | What | Why |
|---|---|---|
| 1 | Every emulator check takes the controller's path through xz-uboot's `xzboot boot` on `xz-emu boot`: the boot ROM, the modern loaders in NAND, and TFTP of the tree `xs export-tftp` writes (`--tftp`); `xzboot` reports what happened in result.json and the check here decides | What passes on the emulator is then the image and the path the controller takes. Waits for xzboot moved onto xz-emu's QEMU. |
| 2 | The stock 3.0 images checked on the controller, and their builds and the capture tool as parts of `xs` | One way to build, select and use every image. |
| 3 | The stock system after an environment loss, on the emulator: what its startup does with the default environment (without `ubifs_formatted`), shown rather than read from its scripts | `xs bootenv write` already refuses to drop the eight variables a wipe loses; this shows the stock side. Needs the factory kernel booting on the emulator (it stalls today). |

## Open when this session retired (2026-12-13)

| What | State |
|---|---|
| The 60 catalog images packaged before the `zlktr.image` rename (3a16354) | They carry `xzii.image=` and every catalog use refuses them; 6 current images pass. Colin's decision: remove them, or package again any still wanted |
| Refactor step 11: an image lock and `xs build` | Not built |
| Refactor step 12: install records for the NAND writers (`install --confirm`), and `xs select` taking the `unit` lease | Not built |
| xz-uboot's block-level package schema (`nand-blocks`, schema 4: `untouched`, `bound`, per-block copy, operation and ECC hash) | Agreed with xz-uboot; the reader and writers wait for its doc and samples |
| The `build` link beside the standalone checkouts, pointing at the build store | Made for sessions started before `ZLKTR_BUILD_DIR` was exported machine-wide; remove once they have ended |
| `XS_STORE` machine-wide | `xs` now refuses without it: export it (with `ZLKTR_BUILD_DIR`) where every session and `xs serve` read it |

Moving the store into the umbrella (or anywhere): (a) with no lease held and `xs serve` stopped, move the store
directory whole (lock files and the journal keep their history) and set `XS_STORE` to it everywhere; (b) start
`xs serve` again from the umbrella's checkout, with `XS_STORE` and `ZLKTR_BUILD_DIR` in its environment, in the
terminal that has macOS's local-network permission; (c) `catalog.json` names images by name and hash, no
absolute paths, so it moves as it is; (d) older NAND-write records (`result.json`) and journal entries name
absolute paths only as information: every restore takes the directory given; (e) the leases are flock locks
on the store's `leases/*.lock`: one store directory is one lease namespace, so every `xs` on the machine must
name the same `XS_STORE`.

## Later

The USB-drive payload (how SSH gets onto a stock unit), and serving the image from the controller's own
storage.

A controller locked by a venue or a rental (zlktr's streaming plan): the program asks for a restart into
recovery, recovery's tools write the locked settings and later set them back to our defaults. Here: the
emulator proof of that restart and of the write and reset, any development command for setting or
clearing a lock, and a review of the write order. The program's request is Runtime/Supervisor's and
uboot's, the tools and the settings' record zlktr-xz's; the lock writes no boot environment.

## Settled

| Question | Answer |
|---|---|
| What the other projects hand over | Built files with manifests: the kernel and its trees (xz-linux), the roots and the deck program (zlktr-xz), the loaders (xz-uboot), QEMU (xz-emu). Everything from there to the controller is here. |
| Network | [network.md](network.md) |
| Kernel variants | `recovery` (SSH/debugging/MTD/kexec, no deck), `utility` (full deck and development tools), `release` (deck). |
| A failed network boot | The modern loader's: it boots from its NAND slots, and on a secondary restart consumes its volatile selector and requests reset on DHCP/TFTP/FIT failure. See xz-uboot's `docs/secondary-trial.md` for tested behavior and physical limits. |
