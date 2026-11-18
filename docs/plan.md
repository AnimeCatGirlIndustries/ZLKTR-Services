# Plan

What works, what is next, and in what order.

## Works

| Part | Command |
|---|---|
| The controller boots from the network by DHCP; nothing on it names an address | [boot-settings.md](boot-settings.md) |
| The catalog of images, and which one the controller boots | `xs image add/check/rename/remove`, `xs list`, `xs select` |
| The TFTP server | `xs serve` |
| Running an image on the controller now, with full access | `xs load NAME` |
| Utility images with full access when booted from the network | `xs image add --full-access` |
| Reading and changing the boot settings | `xs bootenv show/plan/write` |
| The controller found by name | `xs unit status`, `xs unit ssh` |
| Nothing of `xzii` is imported; from it this project takes only built files (the emulator binary, kernel builds) | `pyproject.toml` |
| One holder at a time for the controller, the emulator, a kernel build | `xs lease` |

## Next

In order.

| # | What | Why |
|---|---|---|
| 1 | `xs serve` as a system service | The server must not depend on a terminal window or on macOS's Local Network permission. |
| 2 | No read-only NAND partition in any `xzii` tree (`xzii` branch `nand-writable`), then, once it is merged and the utility kernel rebuilt, delete the workaround in one commit (owner: xzii-services): `catalog.add(full_access)`, `xs image add --full-access`, `uimage.full_access`/`with_full_access`/`first_part`/`pack`, the tree edit in `kexec.load`, its check in `partition_writes`, the read-only refusal in `bootenv.device`, and the opened tree in `tests/emulator/bootenv_write.py` | One way to full access: the image as built. |
| 3 | The utility image from `xzii`'s `utility` build in the catalog | The utility image then runs the whole deck application. |
| 4 | The stock 3.0 images rebuilt and checked on the controller | Their scripts take the factory program's DHCP address and name the host `xdj-xz` (no address word); the stock images in the catalog are builds from before that and come up without SSH. Known to work when `xs unit status` reaches a stock image by name. |
| 5 | Kernel store: `xs kernel build`, `xs kernel fetch KEY` | One build of each set of inputs, on this drive; `xzii` worktrees stop carrying and building the kernel source. |
| 6 | Packaging: kernel, tree and root into the boot image with `mkimage`; image identity | `xzii` hands over built files only. |
| 7 | `xs check NAME`: the emulator boot of an image, recorded against it | `select` and `load` then need a recorded check. |
| 8 | The stock 3.0 builds and the capture tool as parts of `xs` | One way to build, select and use every image. |

## Later

The USB-drive payload (how SSH gets onto a stock unit), and serving the image from the controller's own
storage.

## Settled

| Question | Answer |
|---|---|
| What `xzii` hands over | Built files: kernel, device trees, root. Everything from there to the controller is here. |
| Network | [network.md](network.md) |
| Kernel variants | `utility` (development: full access, kexec, may run the deck program) and `release`. |
| A failed network boot | A failure to fix at once. The controller falls through to the factory boot; power-cycle once the network is right. |
