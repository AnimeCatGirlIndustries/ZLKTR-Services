# ZLKTR-Services

The development tools that sit between a build and the XDJ-XZ running it. The other ZLKTR projects hand
over built files: the kernel, the root filesystems, the deck program and the boot loader. This project
puts them on the controller, with one command, `xs`:

- it packages a kernel, its device tree and a root filesystem into a FIT, the image the boot loader starts;
- it keeps a catalog of images, chooses the one the controller boots, and serves it by TFTP;
- it runs an image on the controller now, by kexec, without writing anything to its flash;
- it writes the controller's NAND (a loader copy, a kernel slot, the flash root, the boot environment), each
  write saved first, checked as it goes and read back;
- it coordinates exclusive controller access, one kernel build and the emulators
  this host can run at once.

How these fit together: [docs/architecture.md](docs/architecture.md).

## Layout

| Path | What is there |
|---|---|
| `src/zlktr_services/` | `xs` itself. `cli.py` is the command; `catalog.py`, `lease.py` and `unit.py` hold the catalog, the leases and the connection to the controller |
| `src/zlktr_services/image/` | Images on this computer: packaging (`package.py`), checking a FIT (`payload.py`, `fdt.py`), the kernel command line (`words.py`), a loader build's contract (`loader.py`), NAND packages (`bootloader.py`) |
| `src/zlktr_services/delivery/` | Everything done on the controller: kexec loads, the deck program, the NAND writers, the TFTP server |
| `src/zlktr_services/util/` | Shared pieces: the store, the journal, hashing, refusals, the one renderer for JSON, shell and device-tree text |
| `stock/` | Builds of the vendor's Linux 3.0 kernel, for observing the original software: [stock/README.md](stock/README.md) |
| `tools/` | Capture tools for the stock software and its screen, and a small MII register reader |
| `probes/` | A TFTP client for the controller, used to measure transfers |
| `tests/unit/` | The unit tests: no controller, no emulator |
| `tests/emulator/` | The delivery paths run against an emulated controller: the kexec regression and the failed flash root update start their own (`kexec_run.py`, `flashroot_run.py`); the loader and slot paths run in the boot loader project's suites |
| `docs/` | The documents below |

## Documents

| Document | Says |
|---|---|
| [docs/architecture.md](docs/architecture.md) | How the pieces fit, and how the commands, leases, packaging, catalog, TFTP, kexec and NAND writers work |
| [docs/packaging.md](docs/packaging.md) | The package spec and FIT, kexec loads, and each NAND writer's checks and steps |
| [docs/boot-settings.md](docs/boot-settings.md) | What the controller boots at power-on, and the environment partition that holds its identity |
| [docs/network.md](docs/network.md) | The network, and how the controller is found by name |
| [docs/stock-capture.md](docs/stock-capture.md) | Captures from the stock software and of its screen |
| [docs/sittings.md](docs/sittings.md) | Operator checklist for hardware verification |
| [docs/plan.md](docs/plan.md) | What works, and what comes next |
| [docs/controller-lifecycle-plan.md](docs/controller-lifecycle-plan.md) | The controller lifecycle refactoring: its work packages, what is done, and what comes next |
| [AGENTS.md](AGENTS.md) | How work is done in this repository, and how to take a lease |

## Build and test

It needs Python 3.12 or later and [uv](https://docs.astral.sh/uv/). Packaging and some tests also call the
device-tree tools (`dtc`, `fdtput`) and U-Boot's `mkimage` from your `PATH`.

```sh
uv sync --locked         # installs xs into .venv/bin/xs
uv run xs --help         # every command; uv run xs COMMAND --help for each
uv run pytest -q tests/unit/xs/test_catalog.py  # one area
uv run pytest -q         # every unit test with compact synthetic flash
XS_TEST_FULL_NAND=1 uv run pytest -q  # same cases at board size
uv run ruff check
```

The unit suite generates its own stores and flash images. It requires no controller,
published builds or emulator. Use full NAND geometry for writer and layout qualification.

## Running Services

**Writing an incorrect image can brick the controller.** Preserve the stock flash and
verify a restore path before deployment. Most NAND writes require a recovery image.
See [network setup](docs/network.md) and [leases](AGENTS.md#leases-and-live-installations).
What exit 75 means is in [the lease section](docs/architecture.md#leases).

Call `.venv/bin/xs` directly from other programs. The store and the build store are named
once for the machine, not per checkout, and `xs` finds them itself. See
[the store and the journal](docs/architecture.md#the-store-and-the-journal).
Keep these directories out of cache cleanup.

Each worktree runs its own `xs`, at its own Services commit, and all of them write the one store. So a
change to the format of the store, of a lease note or of a journal entry stays readable by older
checkouts, or it lands in every checkout at once.

Services agrees to three parts of the umbrella's guide:
[Kernel work in a worktree](https://github.com/AnimeCatGirlIndustries/ZLKTR/blob/main/DEVELOPMENT.md#kernel-work-in-a-worktree):
a checkout whose environment is not synced is refused by the tools that use it, which name
`uv sync --locked`;
[Wide builds](https://github.com/AnimeCatGirlIndustries/ZLKTR/blob/main/DEVELOPMENT.md#wide-builds), for the
`build` lease; and [Emulator time](https://github.com/AnimeCatGirlIndustries/ZLKTR/blob/main/DEVELOPMENT.md#emulator-time),
for the emulator's places. What Services does for the last two is in the
[lease section](docs/architecture.md#leases).

Never committed: images, the store (`store/`), and anything made from the controller's own software or
settings (`build/`, `unit/`), nor any address, serial number or Ethernet address of a controller or a network.

## License

MIT: [LICENSE](LICENSE). The stock 3.0 build (`stock/`) compiles the vendor's GPL Linux 3.0.101 source, which
this repository does not contain; a kernel built from it is GPL.
