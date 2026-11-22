# Plan

What works, what is next, and in what order.

## Works

| Part | Command |
|---|---|
| The controller boots from the network by DHCP; nothing on it names an address | [boot-settings.md](boot-settings.md) |
| The catalog of images, and which one the controller boots | `xs image add/check/rename/remove`, `xs list`, `xs select` |
| The TFTP server: `xdj/boot.img` for loader A (legacy, the known-good image), `xdj/boot.itb` for loader B (FIT, the trial image); `xs select` routes by header | `xs serve`, `xs export-tftp DIR` |
| Linux packaging and inspection | `xs package`, `xs image inspect`; [payload contract](packaging.md) |
| Running an admitted image from a clean runtime | `xs load NAME_OR_PATH`, `--plan` for read-only prep |
| Snapshot-bound loader B installation: raw and ECC read-back, bad-block markers, resumable; qualified by xz-uboot's recovery suite on the emulator (loader-install, 24 loader-faults trials and both resumes) | `xs bootloader capture/plan/install/arm/restart`; [delivery contract](packaging.md#loader-b-updates) |
| Every NAND partition writable under an image built from `xzii` (its trees have no read-only partition) | the image as built |
| Reading and changing the boot settings | `xs bootenv show/plan/write` |
| The controller found by name | `xs unit status`, `xs unit ssh` |
| Nothing of another project is imported: the kernel comes from the kernel store (`xzk`), the emulator from xz-emu's build, the loaders from xz-uboot, the roots from `xzii`; each named, and refused unless its manifest says so | `pyproject.toml` |
| One holder at a time for the controller, the emulator, a kernel build | `xs lease` |
| Kernel builds from the kernel project (`../xz-linux`, branch `xdj-xz/7.3`): one per set of inputs, in `/Volumes/PMD/build/kernel/<key>` with a manifest; the emulator checks take the kernel by key (`XZ_KERNEL`) | `xzk build/key/path/require` |

## Next

In order.

| # | What | Why |
|---|---|---|
| 1 | Every emulator check takes the controller's path through xz-uboot's `xzboot boot` on `xz-emu boot`: the boot ROM, the loaders in NAND (`--loaders stock|stock+b`), the environment block given (`--env`), and TFTP of the tree `xs export-tftp` writes (`--tftp`); `xzboot` reports what happened in result.json and the check here decides. `netboot.py` becomes `--env netboot` (and no server, no network, `--cold-starts 2` for the trial); `bootenv_write.py` becomes `--keep`, `xs bootenv write` over its SSH forward, then `--cold-starts 1` from the NAND it left; both old scripts go in that change | What passes on the emulator is then the image and the path the controller takes. Waits for QEMU built in xz-emu and xzboot moved onto it. |
| 2 | Loaders from xz-uboot's package: `xs bootloader` reads `xzboot loader-package`'s schema-3 manifest and declared bytes (raw before/after, the ECC view of B, ordered actions), re-checks them against each other, and pins its tools to the recovery root's manifest; `image/nand.py`, the `nand-loader` format and the FCB code here go | One NAND/FCB implementation, xz-uboot's; the installer needs no NAND format knowledge. Gated on xz-uboot's emulator loader suite, in one step with xz-uboot. |
| 3 | `xs check NAME`: an emulator boot recorded against the image's identity | `select` (what boots at power-on) then gates on a recorded result, not on free text. `load` needs no check: it is a trial a power cycle undoes. |
| 4 | One legacy layout: the stock packers use `image/legacy.py`; `stock/slotimg.py` and the envelope in `stock/tftp.py` go; the size budget is the TFTP load's, not the NAND slot's | One way to make a legacy image. |
| 5 | Loader A on the modern loader, after its gates: a cold start, DDR calibration, display and network from cold, ROM fallback from a broken A to B, USB serial-download recovery (xz-uboot) | A power-on always enters A; today the stock A and legacy TFTP are the proven recovery. |
| 6 | The stock 3.0 images checked on the controller, and their builds and the capture tool as parts of `xs` | One way to build, select and use every image. |
| 7 | The stock system after an environment loss, on the emulator: what its startup does with the default environment (without `ubifs_formatted`), shown rather than read from its scripts | `xs bootenv write` already refuses to drop the eight variables a wipe loses; this shows the stock side. Needs the factory kernel booting on the emulator (it stalls today). |

## Later

The USB-drive payload (how SSH gets onto a stock unit), and serving the image from the controller's own
storage.

A controller locked by a venue or a rental (xzii's streaming plan): the program asks for a restart into
recovery, recovery's tools write the locked settings and later set them back to our defaults. Here: the
emulator proof of that restart and of the write and reset, any development command for setting or
clearing a lock, and a review of the write order. The program's request is Runtime/Supervisor's and
uboot's, the tools and the settings' record xzii's; the lock writes no boot environment.

## Settled

| Question | Answer |
|---|---|
| What the other projects hand over | Built files with manifests: the kernel and its trees (xz-linux), the roots and the deck program (`xzii`), the loaders (xz-uboot), QEMU (xz-emu). Everything from there to the controller is here. |
| Network | [network.md](network.md) |
| Kernel variants | `recovery` (SSH/debugging/MTD/kexec, no deck), `utility` (full deck and development tools), `release` (deck). |
| A failed network boot | Stock-loader settings and the modern secondary-loader policy are separate. Stock settings are described in [boot-settings.md](boot-settings.md); modern B consumes its volatile selector and requests reset on DHCP/TFTP/FIT failure. See [secondary delivery](../../xz-uboot/docs/secondary-trial.md) for tested behavior and physical limits. |
