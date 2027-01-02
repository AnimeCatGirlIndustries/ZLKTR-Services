# Services

Read the [contract](docs/README.md#contracts) of what you change. Work on a component branch, in an
umbrella worktree.

## The code

- Other components decide what an image holds. Services checks forms, hashes, what the loader states
  and what must be true before a write, and imports no other component.
- Keep what each [writer of the flash](docs/contracts/flash-writers.md#behaviour) does: what it
  saves first, what it refuses, and that it reads back.
- What is run on the unit, and what is written as JSON or device-tree text, is made by
  `util/render.py`. No address of the unit, or of a machine that asks, is printed or recorded:
  `util/redact.py`. The journal names a file by `util/store.py`'s `relative`, with no path of the
  host's.
- What several commands need is in `src/zlktr_services/util/`.
- A form or a record is changed outright, with its contract, and nothing is kept for an older
  checkout.
- Never committed: images, the store (`store/`), anything made from the unit's own software or
  settings (`build/`, `unit/`), and any address or serial number of a unit or a network.

## The store and the unit

Every checkout on a host uses the one [store](docs/contracts/store.md). Set `ZLKTR_HOLDER` to a
short name for your session: the journal and a command that is refused show it.

- Reading the unit asks for nothing: what takes nothing from a running program and clears nothing.
  Work on the hardware, a restart, a deployment and a write to the flash need explicit direction, as
  [trials on the unit](../docs/development/unit.md#before) have it. A free unit is not one.
- [One command at a time](docs/contracts/one-change-at-a-time.md) changes the unit. Another ends
  with status 75: nothing was run, so it is no failure. Run it again when the named one has ended.
  The lock lasts for one command and `xs unit ssh` has none: agree by message on a sitting of
  several, or on a change made over SSH.
- Emulated machines and builds start at once, by `zlktr-emu`.

## Check and land

- Start with a failing test in `tests/unit/`, run the one file first, make it pass and simplify.
  Keep the cover of what fails.
- After a change to a layout or a writer run all at [the board's sizes](docs/development.md#tests),
  and after one to what is done on the unit the emulator's run for it. Run the loader's suite before
  the next loader is written to a unit.
- `uv run ruff check`.
- A running `xs serve` and the loader's suites read this source. Look at what runs before a
  [live checkout](docs/development.md#the-running-server) is brought forward.
- Push the branch, have a fresh reviewer read the commits, answer each finding, and land with the
  umbrella's `tools/land zlktr-services COMMIT --review NAME`. Delete the branch here and on origin
  once it is on main.
