# Architecture

`xs` stands between a build and the unit that runs it. The other components hand over built files
with manifests. Services never imports their code, and its contracts never say how a file was built.

| From | What | Read from |
|---|---|---|
| xz-linux | kernels, their trees and `System.map` | the build directory's `kernel/`, named in a package's specification by path and SHA-256 |
| zlktr-xz | roots, the system volume of the flash root, the deck program | the build directory's `root/`; the program as a file |
| xz-uboot | a loader build, with its contract and tools; packages for a loader copy or a kernel slot | the build directory's `loader/`; packages as directories |
| xz-emu | the emulated unit | started by this component's own runs and by the loader's suites, which run this component's writers |

## Three ways to the unit

| Way | By | What it writes |
|---|---|---|
| A [network start](contracts/network-start.md) | `xs package` makes the image, `xs image add` and `xs select` choose it, `xs serve` gives it to the loader at the next start from power | nothing |
| A [replacement start](contracts/replacement-start.md) | `xs load` puts it in the running unit's memory and starts it now | nothing |
| The [flash](contracts/flash-writers.md) | from the recovery image, `xs bootloader`, `xs kernel`, `xs flashroot` and `xs bootenv write`, the last from the factory's system too | the unit's flash |

What the unit starts, and when, is [defined](../../docs/specs/system/what-the-unit-starts.md) once
for the project.

## The commands

`uv sync` installs `xs` as `.venv/bin/xs`, and other programs call that path. `xs COMMAND --help`
has each command's options.

| Command | Does | Contract |
|---|---|---|
| `xs package`; `xs image inspect` | makes an image from a specification, for one loader build; says what one is | [image-package.md](contracts/image-package.md) |
| `xs image add`, `check`, `rename`, `remove`; `xs list`; `xs select`; `xs export-tftp` | the images, and the one the unit starts from the network | [catalog.md](contracts/catalog.md) |
| `xs serve` | the server; `--check` and `--watch` say what the running one does | [network-start.md](contracts/network-start.md) |
| `xs load` | an image started now; `--plan` only checks | [replacement-start.md](contracts/replacement-start.md) |
| `xs deck` | a build of the deck program run now | [deck-program.md](contracts/deck-program.md) |
| `xs unit status`, `xs unit ssh` | what the unit runs; a shell or one command on it | [reaching-the-unit.md](contracts/reaching-the-unit.md) |
| `xs bootloader` | one copy of the loader | [loader-copies.md](contracts/loader-copies.md) |
| `xs kernel` | one kernel slot | [kernel-slots.md](contracts/kernel-slots.md) |
| `xs flashroot` | the flash root | [flash-root.md](contracts/flash-root.md) |
| `xs bootenv` | the environment partition | [environment.md](contracts/environment.md) |

| Exit status | Means |
|---:|---|
| 0 | done |
| 1 | refused, printed as `REFUSED: why`: something `xs` does not do, or stopped. A writer that stopped on the way says so, and what puts it right |
| 2 | called wrongly, or a failure it did not expect |
| 3 | the unit did not answer, or a command on it failed |
| 75 | not started: [another command is changing the unit](contracts/one-change-at-a-time.md) |

`xs serve` has one more, 70, when its answer to loaders ended. A command that a signal ended has the
shell's status for it, and `xs unit ssh` ends with SSH's. Of the commands that only look,
`xs load --plan` ends with 1 when something stands in the way, with its answer printed and no
`REFUSED`, and `xs serve --check` with 1 at a `FAULT`. `xs flashroot plan` ends with 0 either way:
read `ready` in what it prints. A file that is no environment block ends with 2.

## Where things are

Under `src/zlktr_services/`:

| Path | Has |
|---|---|
| `cli.py` | the commands, their arguments and how each ends. What they do is elsewhere |
| `catalog.py`, `holding.py`, `unit.py` | the catalog, the lock, the connection to the unit |
| `image/` | images on the host, with no unit: packaging, admission, the command line, the loader build's contract, the loader package's reader |
| `delivery/` | everything done on the unit, and `tftp/` and `bootserver/` for the loader |
| `util/` | what all of it shares: the store, the journal, keeping a file, hashes, refusals, taking addresses out, and the one writer of JSON, shell and device-tree text |

A refusal is one exception, `util/errors.py`'s `Refused`, whose text says why. What is run on the
unit is made of words by `util/render.py`, so no value becomes syntax.
