# Stock startup observation image

An isolated Linux 3.0.101 vendor build for observing the original application.
It does not replace the mainline pipeline. Neither this builder nor its loaders
write the boot environment. Keep the working mainline publication on the relay
so it can be selected again for recovery.

The GPL source is the available XZ vendor package, not a claim of identical
source to the factory's June 2023 build. The captured root, `rbp`, libraries,
GUI resources and settings remain private under ignored `build/` or `unit/`.
The root runs entirely in RAM. The physical GPMI NAND driver is absent, startup
refuses any exposed MTD device, and stock storage/update helpers are replaced
with RAM-only equivalents. `fw_printenv` reads a captured snapshot;
`fw_setenv`/`fw_initenv` refuse writes. Settings changes in this root are temporary.

Build with explicit inputs (all paths except `--out` must already exist):

```sh
uv run python -m images.stock_observe.build \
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

The preferred entry is the existing persistent TFTP boot. After building:

```sh
uv run python -m images.stock_observe.tftp --build build/stock-observe-NAME \
  --out build/tftp-server/stock-observe-NAME
```

This creates a **TFTP-only** legacy multi-image for `bootm`: the ordinary
unmodified zImage and the external RAM root, with no device tree. It is larger
than the stock NAND slot read and must never be flashed as a slot image. The
layout reserves the decompressor's relocated image, heap and stack as well as
the unpacked kernel. Native U-Boot supplies the XZ board ID and revision ATAGs.
The startup accepts the standing entry's `xzii.utility.address=ADDRESS/PREFIX`;
no boot-environment change is needed. `/etc/observe/build-id` identifies the
root and is pinned in the publication manifest.

Use the existing relay publication/selection commands from the
[TFTP runbook](../../docs/components/bench/spec/tftp-server.md), after checking
the exact package's U-Boot handoff. Keep the previous selection record. Selecting
an image changes only the relay's `xdj/boot.img` link; persistent TFTP stays on.
If a trial hangs, select the previous publication and physically switch the
controller off and on, leaving the relay running. A hung Linux kernel cannot
return to U-Boot's NAND fallback by itself.

The factory loading bar is not included. SSH readiness and the build ID, then
the application log, are the indicators for this image. The TFTP entry enables
tracing in early userspace with 16 MiB per CPU before the application starts;
kernel events before that point are not captured by the standing boot arguments.
The application starts automatically. The bench address and SSH remain disabled
until both the factory `apl_start` script has returned and the 30-second capture
window has frozen. SSH connection probes should wait until that point.

For boot diagnosis, `netconsole.py` takes an explicit client address, relay
address and relay MAC and updates a generated kernel `.config`. Run `oldconfig`
and rebuild the kernel, matching modules and RAM root afterward. It enables
initcall logging, the vendor UART console and UDP netconsole on ports 6665 to
6666, using `CONFIG_CMDLINE_EXTEND` to retain native U-Boot arguments. The saved
boot environment is unchanged. Capture UDP 6666 on the relay before power-on.
Network logging starts only once the Ethernet driver is usable; silence before
that point still needs a serial console. This diagnostic profile brings up
Ethernet early and is not a baseline for application timing. SSH remains last.

The experimental kexec route remains available but has not booted successfully
on the controller. Prepare and enter from the existing utility kernel:

```sh
uv run python -m tools.bench.kexec_stock --build build/stock-observe-NAME --out .tmp/stock-check-NAME
uv run python -m tools.bench.kexec_stock --build build/stock-observe-NAME --out .tmp/stock-load-NAME --load --app
```

Use `--app` with the experimental kexec loader. Its explicit `app=0` diagnostic
mode leaves both the player and SSH off; a serial console can run
`observe-start --run`. The files and trace are in RAM:
`/run/observe/` and `/sys/kernel/debug/tracing/trace`. Copy both off before a
power cycle. This is a warm handoff: it does not reproduce power-on MCU state.

The loader verifies image hashes, available RAM and the old boot identity.
The kexec-only zImage replaces one entry NOP with `MOVW r1,#3980`, because the
outgoing DT kernel otherwise passes an incompatible board ID. The captured
revision tag also selects the XZ-specific wiring. The unmodified kexec loader
reads the prepared ATAGs through a private mount namespace, leaving the running
system's `/proc` intact. It passes ATAGs,
an explicit verified 1 GiB memory bank and the external stock RAM filesystem.
Success requires a new boot ID and the expected image identity over SSH.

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
