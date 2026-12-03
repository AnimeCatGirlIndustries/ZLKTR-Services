# xzii-services

Everything between a build and the XDJ-XZ controller running it. The projects beside it (xz-linux,
zlktr-xz, xz-uboot) hand over built files, and every session delivers them with one command, `xs`.

## The command

```sh
uv run xs package SPEC --loader BUILD --out DIR   # package Linux from pinned inputs, for one loader build
uv run xs image inspect DIR         # validate the payload and its manifest
uv run xs load NAME --plan          # read-only controller preflight
uv run xs list                       # every image, and which one the controller boots
uv run xs image add NAME FILE        # take a boot image into the catalog
uv run xs select NAME                # the FIT the loader boots at the next power-on
uv run xs serve                      # the TFTP server: xdj/boot.itb (UDP 69)
uv run xs export-tftp DIR            # what the server gives, as files with a manifest
uv run xs load NAME|PATH              # run an image on the controller now, by kexec: a trial, no check needed
uv run xs unit status                # what the controller is running
uv run xs unit ssh [-- COMMAND]      # a shell or a command on it
uv run xs bootenv show               # its identity, in the environment partition
uv run xs flashroot plan VOLUME      # the root on the controller's own flash: what laying a system volume out would meet
uv run xs lease status               # who holds the controller, the emulator, a kernel build
```

Every verb and its options: `uv run xs --help`. Another program calls `.venv/bin/xs` directly.

Every verb exits with one of these, whichever part of `xs` stopped it:

| Status | Means | Printed |
|---|---|---|
| 0 | done | |
| 1 | refused: something `xs` does not do, or stopped before doing | `REFUSED: why` |
| 2 | failed: a command, a file or the network went wrong | `xs: what` |
| 3 | the controller did not answer | `xs: what` |
| 75 | the lease is held by another | `HELD: the holder` |

| Doc | Says |
|---|---|
| [docs/packaging.md](docs/packaging.md) | Packaging manifest, profiles and clean kexec handoff |
| [docs/network.md](docs/network.md) | The network, and how the controller is found |
| [docs/boot-settings.md](docs/boot-settings.md) | What the controller boots at power-on, and the environment partition that holds its identity |
| [docs/stock-capture.md](docs/stock-capture.md) | Captures from the stock program and of its screen |
| [docs/sittings.md](docs/sittings.md) | Trips to the unit with Colin at the controls, in their order |
| [docs/plan.md](docs/plan.md) | What works and what comes next |
| [AGENTS.md](AGENTS.md) | How to work here, and how to take a resource only one holder can have |

## Source

| Part | Source | What it is |
|---|---|---|
| Catalog | `src/xzii_services/catalog.py` | The images as files in the store, one catalog file, the selection. A file that changed since it was added is never given out. |
| TFTP server | `src/xzii_services/delivery/tftp/server.py` | Read-only. Serves the selected image as `xdj/boot.itb`, read from the catalog at every request. |
| kexec | `src/xzii_services/delivery/kexec.py` | `xs load`: an image on the controller now; nothing written to NAND. |
| Loader copies | `src/xzii_services/delivery/bootloader.py` | `xs bootloader`: capture, one loader copy written from an xz-uboot nand-boot package in its step order with read-back, RAM arming and a separate named restart. See [packaging](docs/packaging.md#loader-copies). |
| Kernel slots | `src/xzii_services/delivery/slot.py` | `xs kernel`: kernel_a or kernel_b written from an xz-uboot nand-slot package, with read-back. See [packaging](docs/packaging.md#kernel-slots). |
| Flash root | `src/xzii_services/delivery/flashroot.py` | `xs flashroot`: a system volume laid out on its partition from the recovery image (ubiformat, the volumes, the image), the layout from the volume's manifest, the partition saved first and a read-back. See [packaging](docs/packaging.md#the-flash-root). |
| Environment | `src/xzii_services/delivery/bootenv.py` | The environment partition, which holds the unit's identity: read, saved, and a saved block written back. |
| Linux payloads | `src/xzii_services/image/` | One spec/manifest, FIT packaging, bounded admission and extraction. |
| The controller | `src/xzii_services/unit.py` | Found by name through the router; SSH. |
| On the controller | `src/xzii_services/delivery/remote.py` | What every delivery asks first: what the controller is and runs, its RAM scratch; files staged there and checked whole. |
| Partitions | `src/xzii_services/delivery/device.py` | The NAND partitions by label: the running kernel's table, where each starts from its own tree, and the table an image's tree declares; a writer refuses when they differ in what it touches. |
| NAND I/O | `src/xzii_services/delivery/nand_io.py` | The loader and slot writers' partitions, geometry, raw and ECC reads, the bounded block writer and their preflight. |
| Leases | `src/xzii_services/lease.py` | One holder at a time for the controller, the emulator, a kernel build. |
| Rendering | `src/xzii_services/util/render.py` | The one way text for another program is written: JSON documents, shell words for the controller (every value quoted), device-tree source for mkimage. |
| Journal | `src/xzii_services/util/journal.py` | One line of JSON for everything `xs` did or refused: `store/journal.jsonl`. |
| Stock 3.0 images | `stock/` | The stock and capture builds of the vendor's 3.0 kernel. |
| Capture tools | `tools/stock_capture.py`, `tools/stock_screen.py` | Bus captures from the stock program; the stock screen as a PNG. |

The store (`store/`, ignored) is this machine's state: `images/NAME/boot.img`, `catalog.json`,
`bootenv/` (saved environment blocks), `bootloader/` (loader captures and installation
results), `leases/`, `journal.jsonl`.

## Never tracked

Images, anything made from the controller's own software or settings (`/store`, `/build`, `/unit`),
and any IP address, serial number or Ethernet address of the controller or this network.

## Checks

```sh
uv run pytest -q      # unit tests: seconds; no controller, no emulator
uv run ruff check
```

`tests/emulator/` holds the production delivery paths (`xs load`, `xs bootloader`, `xs kernel`) run against an
emulated machine that its caller, xz-uboot's suites, starts and holds under the `emulator` lease;
[docs/packaging.md](docs/packaging.md) says what each shows.

## License

MIT: [LICENSE](LICENSE). The stock 3.0 build (`stock/`) compiles the vendor's GPL Linux 3.0.101 source, which this
repository does not contain; a kernel built from it is GPL.
