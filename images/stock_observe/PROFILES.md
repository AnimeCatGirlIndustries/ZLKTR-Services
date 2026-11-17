# The base, stock and capture profiles: how they came about

These files came from a work-in-progress branch of `xzii` (`stock-base-profile-wip`, 2026-11-16 and 17) and
are kept here since 2026-11-17, when the owner gave the stock 3.0 builds this project as their home.

- Everything not named below is a copy of the owner's untracked `images/stock_observe/` as it
  stood on 2026-11-16 at about 03:40 local, with one change: `build_root.py` puts
  `observe-early` into `cfg_services` (the list `rcS` runs), not into the first match.
- Added here for the base profile: `kernel-base.config` and `build_kernel_base.sh` (the vendor
  configuration with no kexec, tracing or instrumentation; no NAND driver; the built-in
  initramfs blanked), `early-base.sh` (loopback, eth0, the bench address and key-only SSH before
  the factory application), `ROOT_PROFILE=base` in `build_root.py` (the factory `progressbar`
  from the vendor's `initramfs.tar.gz` started by `/init`, init under `taskset 0x1`, the
  factory `rc.local` left to start the application), `tftp_base.py` (the TFTP-only multi-image).
- `emulator/`: three scripts run from the main checkout against the emulator, written before
  the machine had a stand-in for the vector graphics core; they return 0 from `gpu_init` in
  the debugger. With main at 848868d or later they are not needed.

Built inputs and outputs (the kernel, the root, the packages) are under the ignored `build/`
of the worktree that made them; the root is built from the unit's NAND backup and is private.

- Added 2026-11-16 and 17: the stock profile (`ROOT_PROFILE=stock`, `tftp_stock.py`: the unit's own kernel binary
  from its NAND backup with the factory's modules), the capture image (`tftp_base.py --tracing`: the observation
  kernel with the base root; `early-base.sh` switches the bus tracing on before the factory application and drains
  the start to the RAM disk), and `emulator/emu_tftp_boot.py` (a boot of an image over TFTP on xzii's emulator,
  with a command line built in the script; it is to take its machine from xzii's launcher instead).
