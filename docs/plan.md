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
| Snapshot-bound loader B installation, readback and RAM arming; emulator-qualified | `xs bootloader capture/plan/install/arm/restart`; [delivery contract](packaging.md#loader-b-updates) |
| Every NAND partition writable under an image built from `xzii` (its trees have no read-only partition) | the image as built |
| Reading and changing the boot settings | `xs bootenv show/plan/write` |
| The controller found by name | `xs unit status`, `xs unit ssh` |
| Nothing of `xzii` is imported; from it this project takes only built files (the emulator binary, kernel builds) | `pyproject.toml` |
| One holder at a time for the controller, the emulator, a kernel build | `xs lease` |

## Next

In order.

| # | What | Why |
|---|---|---|
| 3 | The other stock 3.0 images checked on the controller | Their scripts take the factory program's DHCP address and name the host `xdj-xz`. `stock-capture-4d28deb7c017` is reached by name when booted from the network; `stock-base`, `stock-shipped` and the two relay slot images have no check recorded. |
| 4 | Kernel store: `xs kernel build`, `xs kernel fetch KEY` | One build of each set of inputs, on this drive; `xzii` worktrees stop carrying and building the kernel source. |
| 6 | `xs check NAME`: the emulator boot of an image, recorded against it | `select` and `load` then need a recorded check. |
| 7 | The stock 3.0 builds and the capture tool as parts of `xs` | One way to build, select and use every image. |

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
