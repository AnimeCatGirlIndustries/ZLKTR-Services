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
  --cpuinfo PATH/TO/stock-cpuinfo.txt \
  --authorized-keys images/authorized_keys --out build/stock-observe-NAME
```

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

There is no kexec route into these images: the 3.0 kernel needs ATAGs and a patched board entry that
`xs load` does not make. The files and trace are in RAM (`/run/observe/`,
`/sys/kernel/debug/tracing/trace`); copy both off before a power cycle.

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
