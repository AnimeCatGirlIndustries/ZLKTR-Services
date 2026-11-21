# Stock startup observation image

An isolated Linux 3.0.101 vendor build for observing the original application.
Nothing here writes the controller's boot settings. Keep a working utility image
in the catalog, so it can be selected again.

The GPL source is the available XZ vendor package, not a claim of identical
source to the factory's June 2023 build. The captured root, `rbp`, libraries,
GUI resources and settings remain private under ignored `build/` or `unit/`.
The root runs entirely in RAM. The physical GPMI NAND driver is absent, startup
refuses any exposed MTD device, and stock storage/update helpers are replaced
with RAM-only equivalents. `fw_printenv` reads a captured snapshot;
`fw_setenv`/`fw_initenv` refuse writes. Settings changes in this root are temporary.

Build with explicit inputs (all paths except `--out` must already exist):

```sh
uv run python -m stock.build \
  --vendor PATH/TO/linux-3.0.101 --backup PATH/TO/nand-backup \
  --dropbear PATH/TO/static-arm-dropbear --strace PATH/TO/static-arm-strace \
  --settings PATH/TO/settings.tar --environment PATH/TO/environment.txt \
  --authorized-keys images/authorized_keys --out build/stock-observe-NAME
```

The build's containers read this directory as the host has it, through Docker's file sharing, and a
container started within seconds of an edit here has seen a file cut short (a compile failed on a
source that was whole on the host). After editing the recipe, wait before a build, or compare a file's
hash inside a container with the host's.

The compiler is GCC 4.9.4 from kernel.org, with a hash-pinned archived MPFR
library. A host make escaping fix allows incremental builds. The vendor GPU
code is unchanged; its newer-compiler `maybe-uninitialized` warnings stay
visible but are not promoted to errors. Graphics qualification is outside this
trial. Kernel modules are rebuilt for the new kernel; none are force-loaded.

The reused static Dropbear has password authentication, forwarding and SFTP
compiled out. It generates host keys in RAM and uses the supplied public keys.
No private client key or pre-existing SSH host key is embedded.

The controller boots it from the network. After building:

```sh
uv run python -m stock.tftp --build build/stock-observe-NAME \
  --out build/stock-observe-NAME-image
```

This makes a multi-image for `bootm`, for the network boot only: the ordinary
unmodified zImage and the external RAM root, with no device tree. It is larger
than the stock NAND slot read and must never be flashed as a slot image. The
layout reserves the decompressor's relocated image, heap and stack as well as
the unpacked kernel. Native U-Boot supplies the XZ board ID and revision ATAGs.
`/etc/observe/build-id` identifies the root and is recorded in the image's manifest.

Put the packed image in the catalog and select it: `uv run xs image add NAME FILE`,
`uv run xs select NAME`; the controller fetches it at its next power-on (docs/boot-settings.md).
If it hangs, `xs select` the previous image and power-cycle the controller. A hung Linux kernel
cannot return to U-Boot's NAND fallback by itself.

The factory loading bar is not included. SSH readiness and the build ID, then
the application log, are the indicators for this image. The TFTP entry enables
tracing in early userspace with 16 MiB per CPU before the application starts;
kernel events before that point are not captured.
The application starts automatically and takes its address by DHCP. SSH remains disabled
until both the factory `apl_start` script has returned and the 30-second capture
window has frozen. SSH connection probes should wait until that point.

For boot diagnosis, `netconsole.py` takes an explicit client address, the
address and Ethernet address of the computer that collects the log, and updates a generated kernel `.config`. Run `oldconfig`
and rebuild the kernel, matching modules and RAM root afterward. It enables
initcall logging, the vendor UART console and UDP netconsole on ports 6665 to
6666, using `CONFIG_CMDLINE_EXTEND` to retain native U-Boot arguments. Capture UDP 6666 on that computer before power-on.
Network logging starts only once the Ethernet driver is usable; silence before
that point still needs a serial console. This diagnostic profile brings up
Ethernet early and is not a baseline for application timing. SSH remains last.

The files and trace are in RAM (`/run/observe/`, `/sys/kernel/debug/tracing/trace`); copy both off
before a power cycle.

## The shim: the same kernel for loader B and kexec

Stock loader A starts a 3.0 kernel with the board's number and a tag list; loader B and kexec hand over
a device tree instead. The build also writes `zImage-shim`: the unmodified `zImage` behind `shim.bin`
(`shim.S`, `shim.c`, built by `build_shim.sh` in the same container). The shim is entered in the
zImage's place with the tree in `r2`, writes the list stock loader A would (CORE, REVISION, MEM,
CMDLINE, INITRD2, at 0x10000100) and enters the zImage with `r1` = 3980.

| Tag | From |
|---|---|
| REVISION | computed as stock loader A computes it: the silicon's identity words and the XZ's board revision |
| MEM | `/memory` |
| INITRD2 | `/chosen/linux,initrd-start` and `-end`, where the loader put the root |
| CMDLINE | `/chosen/bootargs`, with `fec_mac=` added from the Ethernet address: the node the `ethernet0` alias names (loader B fills it), or the word `xzii.utility.mac=` (`xs load` carries it over a kexec); and `xzii.watchdog=1` when the shim finds the SoC's watchdog running |

Loader B starts the SoC's watchdog before it jumps, and a kernel of ours that had it open leaves it
running at a kexec; it cannot be stopped, and the 3.0 driver services it only while its device is
open. The shim reads the watchdog's control register and says what it finds on the command line
(`xzii.watchdog=1`). The first thing every root's `/init` runs is `watchdog.sh`: on that word it starts
BusyBox's `watchdog` on the device, and the build refuses a root without the applet. After stock
loader A there is no shim and no word, whatever its line carries (its netboot line names a source
too), so the step does nothing and the watchdog stays off. With the watchdog running, a root that
hangs, or the factory's own shutdown, ends in a reset back to stock loader A within a minute.

Nothing of a unit is in the image: the address arrives at boot, and loader A passes no serial tag. A
tree that does not say enough gives no list, and the shim stays where it is. After loader B the
watchdog it starts before its jump resets the unit within a minute; after a kexec the watchdog runs
only if the kernel before had it open (xzii's supervisor opens it), and otherwise the unit stays
there until a power cycle. The shim has a zImage header of its own with the kernel's sizes, so `zImage-shim`
is a zImage to `kexec` and to `xs package`. `build_shim.sh` links it at two addresses and requires the
same bytes: loader B runs it at 0x12000000, kexec at 0x10008000.

The tree such an image is packaged with is `carrier.dts`, compiled by the host's `dtc` into the build
as `carrier.dtb`. It describes no board: it holds the command line (its one home: the line the stock
kernel runs with from NAND on the unit, less `fec_mac=`, which the shim adds, and `mtdparts=`, which
these kernels have no flash driver to read; and `xzii.profile=stock`), `/memory`, and the `ethernet0`
alias with its node for loader B to write the address to.

The build writes `package.toml`, the `xs package` spec for its files (profile `stock`, a FIT):

```sh
uv run xs package build/stock-observe-NAME/package.toml --out build/stock-observe-NAME-fit
uv run xs load build/stock-observe-NAME-fit --plan
```

The FIT is for loader B over TFTP (never a NAND slot: the root alone is about 30 MB) and `xs load`
unpacks it for kexec. Neither has started a 3.0 kernel yet, on the emulator or on the controller: until
one has, the multi-image through stock loader A is the one proven route. `xs load` waits 180 s for an
image to answer by name, and the observation root opens SSH only after its capture window.

Tracing is ftrace/kprobes/usbmon, not modern eBPF. `xz_observe:xz_bus` records
up to 512 bytes per event; original and captured lengths expose truncation:

| Kind | Boundary | Identifiers |
|---|---|---|
| 0 | SPI controller submission/completion, including jog fast path | bus, chip select, sequence, word size, requested speed |
| 1 | I2C adapter attempt, including emulated SMBus operations | bus, address, sequence, message index and flags, result |
| 2 | Accepted application TX descriptor, copied into kernel memory | bus, chip select, multi ID, part ID/count |

`xz_config` records subucom ioctl results and configuration. `xz_gpio` records
writes through `/dev/gpiodrv`. These hooks do not open MCU devices independently.
The initial kernel trace is saved before switching to a global monotonic trace
clock for application startup. Buffers do not overwrite; per-CPU statistics
record drops. Payload bytes retain driver word order, not normalized wire order.
Driver timestamps are not electrical edge timings. Early board setup before
trace-event registration, direct MCU-to-MCU/DSP buses and GPIO writes that bypass
`gpiodrv` remain outside these hooks. The syscall tracer is included as a
supplementary tool, not automatically attached to the timing-sensitive player.
