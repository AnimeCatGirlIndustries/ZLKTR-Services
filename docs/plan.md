# Plan

What works, what is next, and in what order.

## Works

| Part | Command |
|---|---|
| The controller boots from the network by DHCP; nothing on it names an address | [boot-settings.md](boot-settings.md) |
| The catalog of images, and which one the controller boots | `xs image add/check/rename/remove`, `xs list`, `xs select` |
| The TFTP server | `xs serve` |
| Linux packaging and inspection | `xs package`, `xs image inspect`; [payload contract](packaging.md) |
| Running an admitted image from a clean runtime | `xs load NAME_OR_PATH`, `--plan` for read-only prep |
| Snapshot-bound loader B installation: raw and ECC read-back, bad-block markers, resumable; qualified by xz-uboot's recovery suite on the emulator (loader-install, 24 loader-faults trials and both resumes) | `xs bootloader capture/plan/install/arm/restart`; [delivery contract](packaging.md#loader-b-updates) |
| Every NAND partition writable under an image built from `xzii` (its trees have no read-only partition) | the image as built |
| Reading and changing the boot settings | `xs bootenv show/plan/write` |
| The controller found by name | `xs unit status`, `xs unit ssh` |
| Nothing of `xzii` is imported; from it this project takes only built files (the emulator binary, kernel builds) | `pyproject.toml` |
| One holder at a time for the controller, the emulator, a kernel build | `xs lease` |
| Kernel builds from the kernel project (`../xz-linux`, branch `xdj-xz/7.3`): one per set of inputs, in `/Volumes/PMD/build/kernel/<key>` with a manifest; the emulator checks take the kernel by key (`XZ_KERNEL`) | `xzk build/key/path/require` |

## Next

In order.

| # | What | Why |
|---|---|---|
| 1 | Every emulator check takes the controller's path: boot ROM, loader in NAND, TFTP of what the catalog serves under its real names (xz-uboot's harness); `tests/emulator/netboot.py` and `bootenv_write.py` move onto it or go | What passes on the emulator is then the image and the path the controller takes. Built with the emulator and kernel projects split out of `xzii` (the Orchestrator, with Colin). |
| 2 | A second TFTP name, `xdj/boot.itb`, for loader B; `xs select` routes by the image's header (FIT to `boot.itb`, legacy to `boot.img`) | B fetches the trial image and A the known-good one, so a failed new image falls back by itself; a request's name says which loader made it. B's command change is xz-uboot's, after Colin agrees. |
| 3 | Loaders from xz-uboot's package: `xs bootloader` reads `xzboot loader-package`'s schema-3 manifest and declared bytes (raw before/after, the ECC view of B, ordered actions), re-checks them against each other, and pins its tools to the recovery root's manifest; `image/nand.py`, the `nand-loader` format and the FCB code here go | One NAND/FCB implementation, xz-uboot's; the installer needs no NAND format knowledge. Gated on xz-uboot's emulator loader suite, in one step with xz-uboot. |
| 4 | `xs check NAME`: an emulator boot recorded against the image's identity | `select` and `load` then gate on a recorded result, not on free text. |
| 5 | One legacy layout: the stock packers use `image/legacy.py`; `stock/slotimg.py` and the envelope in `stock/tftp.py` go; the size budget is the TFTP load's, not the NAND slot's | One way to make a legacy image. |
| 6 | Loader A on the modern loader, after its gates: a cold start, DDR calibration, display and network from cold, ROM fallback from a broken A to B, USB serial-download recovery (xz-uboot) | A power-on always enters A; today the stock A and legacy TFTP are the proven recovery. |
| 7 | The stock 3.0 images checked on the controller, and their builds and the capture tool as parts of `xs` | One way to build, select and use every image. |

## Later

The USB-drive payload (how SSH gets onto a stock unit), and serving the image from the controller's own
storage.

## Settled

| Question | Answer |
|---|---|
| What `xzii` hands over | Built files: kernel, device trees, root. Everything from there to the controller is here. |
| Network | [network.md](network.md) |
| Kernel variants | `recovery` (SSH/debugging/MTD/kexec, no deck), `utility` (full deck and development tools), `release` (deck). |
| A failed network boot | Stock-loader settings and the modern secondary-loader policy are separate. Stock settings are described in [boot-settings.md](boot-settings.md); modern B consumes its volatile selector and requests reset on DHCP/TFTP/FIT failure. See [secondary delivery](../../xz-uboot/docs/secondary-trial.md) for tested behavior and physical limits. |
