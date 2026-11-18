# xzii-services

Everything between a build and the XDJ-XZ on the bench running it. `xzii`, the checkout beside this
one, is development: it hands over built files and calls this project's one command, `xs`.

## The command

```sh
uv run xs image add NAME FILE [--origin TEXT] [--check 'WHAT PASSED']   # take a packaged image into the store
uv run xs list                                                          # every image, and which is selected
uv run xs select NAME                                                   # the controller boots it at its next power-on
uv run xs serve                                                         # the TFTP server (UDP 69)
uv run xs lease status                                                  # who holds the unit, the emulator, a kernel build
uv run xs unit status                                                   # what the controller is running
uv run xs bootenv show | plan netboot | write netboot                   # the boot loader's settings: docs/boot-settings.md
```

Every verb and its options: `uv run xs --help`. Another program calls `.venv/bin/xs` directly.

| Part | Source | What it is |
|---|---|---|
| Catalog | `src/xzii_services/catalog.py` | The images as files in the store, one catalog file, the selection. Refuses to select a file that changed since it was added, or one with no check recorded unless told `--unchecked`. |
| TFTP server | `src/xzii_services/delivery/tftp/server.py` | Read-only. Serves the selected image under the name the network gives the boot loader (`xdj/boot.img`), read from the catalog at every request, and `images/NAME` for a named one. |
| Boot settings | `src/xzii_services/delivery/bootenv.py` | U-Boot's environment: read, the network-boot settings, the write and the way back. `docs/boot-settings.md`. |
| The controller | `src/xzii_services/unit.py` | Found by its name through the router; SSH. |
| Leases | `src/xzii_services/lease.py` | One holder at a time for the unit, the emulator and a kernel build. The process is in `AGENTS.md`. |
| Journal | `src/xzii_services/util/journal.py` | One line of JSON for everything `xs` did or refused: `store/journal.jsonl`. |

The store (`store/`, ignored) is this machine's state: `images/NAME/boot.img`, `catalog.json`,
`leases/`, `journal.jsonl`.

## Not built yet

In the order they come: the kexec load (`xs load`); the kernel store (`xs kernel build`, `fetch`); packaging a kernel, tree and root into what the boot
loader fetches, and the boot-chain check on the emulator; the stock 3.0 builds and the utility root as
image kinds; then the USB-drive payload and serving from ROM.

Until each exists, the tool it replaces is still here and still imports `xzii`'s Python from
`../xzii`: `tools/`, `services/`, `images/stock_observe/`, `probes/`, `tests/e2e`, and
the specs under `docs/components`, which describe those tools and not `xs`. They are removed as they
are replaced, not extended.

## Never tracked

Images, anything made from the controller's own software or settings (`/store`, `/build`, `/unit`),
and any address, serial number or Ethernet address of the controller or the bench.

## Checks

```sh
uv run pytest -q      # unit tests: seconds, no bench and no emulator
uv run ruff check
```

`tests/emulator/` holds the checks that run `xzii`'s emulator (one machine at a time, under the `emulator`
lease the launcher takes); `docs/boot-settings.md` says what each shows.
