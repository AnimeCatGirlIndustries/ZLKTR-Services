# Services capabilities and open work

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
| Both loader copies are the modern U-Boot; at power-on: TFTP, then kernel_a, then kernel_b | xz-uboot's install record; [boot-settings.md](boot-settings.md) |
| The environment partition (the unit's identity): read, saved, a saved block written back | `xs bootenv show`, `xs bootenv write --file` |
| The controller found by name | `xs unit status`, `xs unit ssh` |
| Nothing of another project is imported: the kernels, roots and loader and slot packages arrive as built files with manifests, each refused unless its manifest says so; the emulated machine is started by xz-uboot's suites | `pyproject.toml` |
| One controller holder, one kernel build and an emulator slot for each of half the host's processors | `xs lease` |
| Kernel builds from the kernel project (xz-linux): one per set of inputs, in the build store's `kernel/<key>` with a manifest | `xzk build/key/path/require` |

## Open integration work

- The controller found by mDNS: every image announces its own `.local` name and its SSH service, and `xs`
  asks for that in place of the router's DNS. Done when `xs unit status` works on utility, recovery and
  release images with a router that names no clients.
- `xs select` asks the running server for the image and says what it got, so a stopped server, or one that
  serves another store, is seen at once.
- The router and the relay hold no entry for any device of ours, and this host's name servers come from DHCP.
  Done when a restart of the router, the relay and the controller, and a renewed lease of this host, end with
  the selected image fetched and the controller found.
- Exercise exported TFTP trees through the loader and `zlktr-emu boot`. Record
  the exact loader, kernel and root hashes and evaluate the loader result.
- Verify block-level loader package schema and samples with U-Boot before
  consuming per-block operations and ECC hashes.
- Define installation records for each NAND writer and coordinate selection
  changes through the unit lease. Repackage any required image that fails
  the current `zlktr.image` identity check from its original inputs.

## Packaging and admission

Found by the review of 2026-12-01 and still open; each is a check on this computer, before any device is touched.

- `image/loader.py` takes a contract whose regions of memory overlap (`kernel` and `ramdisk`, say): it only asks
  that each lies in the RAM.
- `xs package` takes a tree whose partitions are not where the loader has them.
- An initramfs is known by its gzip header alone: a cut archive, or one with no init, is admitted.
- A package's files are put in place one at a time, so an interrupted repackaging leaves a new FIT beside an old
  manifest. They belong in one new directory, put in place whole.
- A release's identity does not name its system volume, so a kernel and a root that do not belong together are
  not refused as a pair.
- Packaging needs the tools of this computer; on a fresh or offline host it is untried.

Found by the review of 2027-01-01: checks of the loader and slot writers that are made and have no
test that fails without them. It did not look at the flash root's, the boot environment's or the loader package's.

- `delivery/slot.py`: the package's kind and target, a file outside it, its snapshot, its actions' order, range
  and place on the chip; the slot changed between the plan and the write.
- `delivery/nand_io.py`: a partition's fields incomplete, its name or type, and one that is not writable.
- `delivery/bootloader.py`: the partition's place, room in RAM, a finished copy whose parity is wrong, a short read,
  the NAND changed after the plan; before each step the geometry, the position and the block's hash; the finished copy read
  through ECC; the wait for the writer before the final read-back, in `slot.py` too.
- `delivery/device.py`: an image whose tree lacks a partition it needs, and a running kernel without a tree.

For the flash tool, which is to be apart from `xs`: one update of kernel and root that either completes or goes
back, and one proven order for restoring the stock system whole.

## Later

The USB-drive payload (how SSH gets onto a stock unit), and serving the image from the controller's own
storage.

A controller locked by a venue or a rental (zlktr's streaming plan): the program asks for a restart into
recovery, recovery's tools write the locked settings and later set them back to our defaults. Here: the
emulator proof of that restart and of the write and reset, any development command for setting or
clearing a lock, and a review of the write order. The program's request is Runtime/Supervisor's and
uboot's, the tools and the settings' record zlktr-xz's; the lock writes no boot environment.
