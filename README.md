# xzii-services

Everything between a build and the XDJ-XZ controller running it. `xzii`, the checkout beside this
one, is development: it hands over built files, and this project delivers them with one command, `xs`.

## The command

```sh
uv run xs package SPEC --out DIR    # package Linux from pinned inputs
uv run xs image inspect DIR         # validate the payload and its manifest
uv run xs load NAME --plan          # read-only controller preflight
uv run xs list                       # every image, and which one the controller boots
uv run xs image add NAME FILE        # take a boot image into the catalog
uv run xs select NAME                # loader A (legacy) or B (FIT) boots it next, by its header
uv run xs serve                      # the TFTP server: xdj/boot.img for A, xdj/boot.itb for B (UDP 69)
uv run xs export-tftp DIR            # what the server gives, as files with a manifest
uv run xs load NAME|PATH|SPEC         # run an image on the controller now, by kexec: a trial, no check needed
uv run xs unit status                # what the controller is running
uv run xs unit ssh [-- COMMAND]      # a shell or a command on it
uv run xs bootenv show               # its boot settings
uv run xs lease status               # who holds the controller, the emulator, a kernel build
```

Every verb and its options: `uv run xs --help`. Another program calls `.venv/bin/xs` directly.

| Doc | Says |
|---|---|
| [docs/packaging.md](docs/packaging.md) | Packaging manifest, profiles and clean kexec handoff |
| [docs/network.md](docs/network.md) | The network, and how the controller is found |
| [docs/boot-settings.md](docs/boot-settings.md) | What the controller boots, and how its boot settings are changed and undone |
| [docs/stock-capture.md](docs/stock-capture.md) | Captures from the stock program and of its screen |
| [docs/plan.md](docs/plan.md) | What works and what comes next |
| [AGENTS.md](AGENTS.md) | How to work here, and how to take a resource only one holder can have |

## Source

| Part | Source | What it is |
|---|---|---|
| Catalog | `src/xzii_services/catalog.py` | The images as files in the store, one catalog file, one selection per boot name. A file that changed since it was added is never given out; an image with no check recorded is selected or loaded only with `--unchecked`. |
| TFTP server | `src/xzii_services/delivery/tftp/server.py` | Read-only. Serves each boot name's selected image (`xdj/boot.img` to loader A, `xdj/boot.itb` to loader B), read from the catalog at every request. |
| kexec | `src/xzii_services/delivery/kexec.py` | `xs load`: an image on the controller now; nothing written to NAND. |
| Loader copies | `src/xzii_services/delivery/bootloader.py` | `xs bootloader`: capture, one loader copy written from an xz-uboot nand-boot package in its step order with read-back, RAM arming and a separate named restart. See [packaging](docs/packaging.md#loader-copies). |
| Kernel slots | `src/xzii_services/delivery/slot.py` | `xs kernel`: kernel_a or kernel_b written from an xz-uboot nand-slot package, with read-back. See [packaging](docs/packaging.md#kernel-slots). |
| Boot settings | `src/xzii_services/delivery/bootenv.py` | U-Boot's environment: read, the network boot, the write and the way back. |
| Linux payloads | `src/xzii_services/image/` | One spec/manifest, FIT and legacy packaging, bounded admission and extraction. |
| The controller | `src/xzii_services/unit.py` | Found by name through the router; SSH. |
| Leases | `src/xzii_services/lease.py` | One holder at a time for the controller, the emulator, a kernel build. |
| Journal | `src/xzii_services/util/journal.py` | One line of JSON for everything `xs` did or refused: `store/journal.jsonl`. |
| Stock 3.0 images | `stock/` | The stock and capture builds of the vendor's 3.0 kernel. |
| Capture tools | `tools/stock_capture.py`, `tools/stock_screen.py` | Bus captures from the stock program; the stock screen as a PNG. |

The store (`store/`, ignored) is this machine's state: `images/NAME/boot.img`, `catalog.json`,
`bootenv/` (saved boot-setting blocks), `bootloader/` (loader captures and installation
results), `leases/`, `journal.jsonl`.

## Never tracked

Images, anything made from the controller's own software or settings (`/store`, `/build`, `/unit`),
and any IP address, serial number or Ethernet address of the controller or this network.

## Checks

```sh
uv run pytest -q      # unit tests: seconds; no controller, no emulator
uv run ruff check
```

`tests/emulator/` holds the checks that run the emulator project's machine (`../xz-emu`) and a kernel from the kernel store, both named and checked, one machine at a time under the
`emulator` lease; [docs/boot-settings.md](docs/boot-settings.md#emulator-checks) says what each shows.
