# Services capabilities and open work

The [controller lifecycle development plan](controller-lifecycle-plan.md) tracks the release contract,
admission, update/restoration, portability and emulator-parity work, including acceptance criteria.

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
| One controller holder, one kernel build and an emulator slot for each of half the host's processors | `xs lease` |
| Kernel builds from the kernel project (xz-linux): one per set of inputs, in the build store's `kernel/<key>` with a manifest | `xzk build/key/path/require` |

## Open integration work

- [No device known to the router](network-plan.md): the loader's boot server by proxyDHCP, the
  controller found by mDNS, kexec from the release image, and a server that cannot refuse in
  silence. Until its first step is on the unit, the unit cannot network boot: the router names no
  boot server.

- Exercise exported TFTP trees through the loader and `zlktr-emu boot`. Record
  the exact loader, kernel and root hashes and evaluate the loader result.
- Check stock 3.0 images and capture tooling as one diagnostic workflow.
  A factory-kernel boot is required to observe default environment handling.
- Verify block-level loader package schema and samples with U-Boot before
  consuming per-block operations and ECC hashes.
- Define installation records for each NAND writer and coordinate selection
  changes through the unit lease. Repackage any required image that fails
  the current `zlktr.image` identity check from its original inputs.

## Later

The USB-drive payload (how SSH gets onto a stock unit), and serving the image from the controller's own
storage.

A controller locked by a venue or a rental (zlktr's streaming plan): the program asks for a restart into
recovery, recovery's tools write the locked settings and later set them back to our defaults. Here: the
emulator proof of that restart and of the write and reset, any development command for setting or
clearing a lock, and a review of the write order. The program's request is Runtime/Supervisor's and
uboot's, the tools and the settings' record zlktr-xz's; the lock writes no boot environment.
