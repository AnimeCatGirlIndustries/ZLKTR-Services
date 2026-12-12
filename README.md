> [!WARNING]
> **Here be dragons.** ZLKTR replaces the software on a Pioneer DJ XDJ-XZ. Using it
> means building and flashing your own boot images, kernels and root filesystems, and
> writing to the unit's NAND flash. **You need to know what you are doing: a mistake can
> brick your controller.** Back up the stock flash before you touch it, and keep a way
> to restore it.
>
> This is **very much a work in progress**. Interfaces, formats and procedures change
> without notice, much is unfinished or unproven on hardware, and nothing here is
> supported by or affiliated with Pioneer DJ / AlphaTheta.

# ZLKTR-Services

The development tools that sit between a build and the XDJ-XZ running it. The other ZLKTR projects hand
over built files: the kernel, the root filesystems, the deck program and the boot loader. This project
puts them on the controller, with one command, `xs`:

- it packages a kernel, its device tree and a root filesystem into a FIT, the image the boot loader starts;
- it keeps a catalog of images, chooses the one the controller boots, and serves it by TFTP;
- it runs an image on the controller now, by kexec, without writing anything to its flash;
- it writes the controller's NAND (a loader copy, a kernel slot, the flash root, the boot environment), each
  write saved first, checked as it goes and read back;
- it gives one holder at a time the things only one can use: the controller, the emulator, a kernel build.

How these fit together: [docs/architecture.md](docs/architecture.md).

## Layout

| Path | What is there |
|---|---|
| `src/xzii_services/` | `xs` itself. `cli.py` is the command; `catalog.py`, `lease.py` and `unit.py` hold the catalog, the leases and the connection to the controller |
| `src/xzii_services/image/` | Images on this computer: packaging (`package.py`), checking a FIT (`payload.py`, `fdt.py`), the kernel command line (`words.py`), a loader build's contract (`loader.py`), NAND packages (`bootloader.py`) |
| `src/xzii_services/delivery/` | Everything done on the controller: kexec loads, the deck program, the NAND writers, the TFTP server |
| `src/xzii_services/util/` | Shared pieces: the store, the journal, hashing, refusals, the one renderer for JSON, shell and device-tree text |
| `stock/` | Builds of the vendor's Linux 3.0 kernel, for observing the original software: [stock/README.md](stock/README.md) |
| `tools/` | Capture tools for the stock software and its screen, and a small MII register reader |
| `probes/` | A TFTP client for the controller, used to measure transfers |
| `tests/unit/` | The unit tests: no controller, no emulator |
| `tests/emulator/` | The delivery paths run against an emulated controller: the kexec regression starts its own (`kexec_run.py`); the loader and slot paths run in the boot loader project's suites |
| `docs/` | The documents below |

## Documents

| Document | Says |
|---|---|
| [docs/architecture.md](docs/architecture.md) | How the pieces fit, and how the commands, leases, packaging, catalog, TFTP, kexec and NAND writers work |
| [docs/packaging.md](docs/packaging.md) | The package spec and FIT, kexec loads, and each NAND writer's checks and steps |
| [docs/boot-settings.md](docs/boot-settings.md) | What the controller boots at power-on, and the environment partition that holds its identity |
| [docs/network.md](docs/network.md) | The network, and how the controller is found by name |
| [docs/stock-capture.md](docs/stock-capture.md) | Captures from the stock software and of its screen |
| [docs/sittings.md](docs/sittings.md) | Trips to the controller with someone at the controls |
| [docs/plan.md](docs/plan.md) | What works, and what comes next |
| [docs/controller-lifecycle-plan.md](docs/controller-lifecycle-plan.md) | The controller lifecycle refactoring: its work packages, what is done, and what comes next |
| [AGENTS.md](AGENTS.md) | How work is done in this repository, and how to take a lease |

## Build and test

It needs Python 3.12 or later and [uv](https://docs.astral.sh/uv/). Packaging and some tests also call the
device-tree tools (`dtc`, `fdtput`) and U-Boot's `mkimage` from your `PATH`.

```sh
uv sync                  # installs xs into .venv/bin/xs
uv run xs --help         # every command; uv run xs COMMAND --help for each
uv run pytest -q         # every unit test with compact synthetic flash
XS_TEST_FULL_NAND=1 uv run pytest -q  # same cases at board size
uv run ruff check
```

Another program calls `.venv/bin/xs` directly, not through `uv run`. The commands that reach the
controller need it on the network and found by name ([docs/network.md](docs/network.md)); most writes to its
NAND also need it running a recovery image.

Never committed: images, the store (`store/`), and anything made from the controller's own software or
settings (`build/`, `unit/`), nor any address, serial number or Ethernet address of a controller or a network.

## License

MIT: [LICENSE](LICENSE). The stock 3.0 build (`stock/`) compiles the vendor's GPL Linux 3.0.101 source, which
this repository does not contain; a kernel built from it is GPL.

## Related projects

| Repository | What it is |
|---|---|
| [ZLKTR-XZ](https://github.com/AnimeCatGirlIndustries/ZLKTR-XZ) | The primary ZLKTR runtime on the XDJ-XZ: the deck program, the supervisor (PID 1), and the root images they live in (the utility image, the recovery image with its flash tools, and the system volume for the root on flash) |
| [ZLKTR-Core](https://github.com/AnimeCatGirlIndustries/ZLKTR-Core) | The core library shared across targets: the data model and its codecs, real-time primitives, 9P with pairing and encryption, mDNS discovery, settings, the library's database |
| [ZLKTR-Linux](https://github.com/AnimeCatGirlIndustries/ZLKTR-Linux) | The Linux kernel for the XDJ-XZ, with its drivers: the microcontroller links, the audio card, the display |
| [ZLKTR-UBoot](https://github.com/AnimeCatGirlIndustries/ZLKTR-UBoot) | The U-Boot loader and boot tooling for the XDJ-XZ: network boot by TFTP and the NAND slots |
| [ZLKTR-Emulation](https://github.com/AnimeCatGirlIndustries/ZLKTR-Emulation) | QEMU, its extensions and tooling for emulating the XDJ-XZ, used to test without the hardware |
| [ZLKTR-Services](https://github.com/AnimeCatGirlIndustries/ZLKTR-Services) | Development tools for the project's resources: image packaging, the TFTP server, unit and emulator leases, NAND writers |
