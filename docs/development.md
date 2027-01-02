# Development

How Services is tested and run on a host. The project's own way of working is the umbrella's
[docs/development/](../../docs/development/README.md).

## Tests

```sh
uv sync --locked
uv run pytest -q tests/unit/xs/test_catalog.py     # one area
uv run pytest -q                                   # all, with small made-up flashes
XS_TEST_FULL_NAND=1 uv run pytest -q               # the same at the board's sizes
uv run ruff check
```

`tests/unit/` needs no unit, no emulator and no published build, and reads no saved flash. Stand-ins
answer the commands that `xs` sends. Each checkout has a temporary directory of its own; a case that
failed is kept for one run.

The stand-ins of the loader and slot writers have every byte count divided by 32, with the pages,
the blocks, their places and the ratio of data to spare bytes as they are. Those of the flash root
have pages and blocks of the board's size in a short partition that starts off zero. The loader's
contract is tested at the board's sizes always. Run all at those sizes after a change to a layout,
an offset or a limit.

`tests/emulator/` runs the same code against an emulated unit, as the
[emulator's rule](../../docs/development/emulator.md) asks:

| Program | Runs |
|---|---|
| `kexec_run.py` | starts a machine on a utility kernel and root, and loads the recovery images given one after the other |
| `flashroot_run.py` | starts its machines on a copy of a flash that is laid out: an update cut half way, and put back |
| `flashroot.py` | against a machine started on a recovery image with a copy of a flash |
| `bootloader.py`, `slot.py` | in the loader's suites, which start a machine from its boot ROM and keep one cut and resume for each kind of package |

The loader's suites hash `src/` and `tests/emulator/` when they start. Run its loader suite after a
change to a writer, and before the next loader is written to a unit.

## The host's network

The unit and the host are on one network, with the router's ordinary leases. Nothing is set on the
router: no reservation, no entry for a start, none for a host. What the unit's name needs of it is
in [reaching the unit](contracts/reaching-the-unit.md#finding-it).

### The Mac's local network permission

macOS gives access to the local network by program. Start `xs` from one that has it, and look at the
process that starts Python, above all for login agents and terminal multiplexers. That SSH works in
a shell does not show that Python has access.

## The running server

One `xs serve` runs on a host, from a checkout of its own, apart from the ones worked in. It
[takes changed code up by itself](contracts/network-start.md#behaviour), so that checkout is brought
to `main` by a fast-forward, with `uv sync --locked`, and nobody has to stop or start the server.
Look first at what runs: a loader suite that has begun hashes this source.

Each worktree runs its own `xs`, at its own commit, and all write the one store. A format is changed
outright, with nothing kept for an older checkout.
