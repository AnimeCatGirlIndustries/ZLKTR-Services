# xzii-services

How an image reaches the XDJ-XZ on the bench, and the stock 3.0 builds used to observe it.
Started 2026-11-17 from files of `xzii`, with their history.

## The two projects

| | `xzii` (the checkout beside this one, `../xzii`) | `xzii-services` (here) |
|---|---|---|
| What an image is | the slot and NAND formats, the image's identity, its command line | |
| Builds | kernel, application, roots, QEMU, `build/manifest.json` | the stock 3.0 kernels and roots (`images/stock_observe`) |
| Reaching a unit | | the TFTP service and its publication and selection (`tools/relay-tftp`), the kexec load (`tools/bench/kexec_load.py`) |
| Observing stock | | captures from the stock program (`tools/bench/stock_capture.py`) |
| Checks | the whole emulator check, the boot chain, the launcher | the relay's checks; each image checked by a boot on xzii's emulator, through xzii's launcher |
| On the unit, for everyone | the bench hosts (`.env`), the SSH line, the probe runner | |

What crosses: from `xzii`, the build manifest at a commit and the files it names, and its
Python modules, imported from the checkout at `../xzii` (`pyproject.toml`); to `xzii`, an
image named by its id and the commit it was built from, published and selected, or loaded.
The bench's addresses are read from `xzii`'s untracked `.env`; there is no second copy.

## Not here yet

- The standing selection's tools and the stock boot rehearsals: `xzii`'s own boot-chain
  check still uses them; they move when that is untangled.
- One command that builds in `xzii` at a commit, makes the image, checks it, publishes and
  selects it; and a small server that starts that and chooses what the unit boots.
- A TFTP service that does not run on the relay.
- The files here are still in `xzii` as well until `xzii` removes them: change them here.

## Never tracked

Built images, publications, anything made from a unit's own software or settings
(`/build`, `/unit`), and any address of the unit or the bench.

## Running

```sh
uv run pytest -q                                   # the unit tests
uv run tools/relay-tftp/deploy.py --prepared DIR   # read the relay against a prepared publication
```
