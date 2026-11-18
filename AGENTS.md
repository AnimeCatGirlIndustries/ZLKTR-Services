# xzii-services: instructions for a session working here

This project is everything between "a build" and "the XDJ-XZ on the bench running it": the image
catalog, the TFTP server, the boot environment, the kexec load, the stock 3.0 builds, and the leases
of this machine's exclusive resources. `xzii` (the checkout beside this one) is development; it hands
over built files and calls this project's one command, `xs`.

## The stack, to confirm before acting

| Question | Claim | How to confirm |
|---|---|---|
| Repository and checkout | `/Volumes/PMD/Projects/xzii-services`, branch `main`, no worktrees, no remote | `git rev-parse --show-toplevel --abbrev-ref HEAD` |
| Python | uv only: `uv run`, `uv sync`, `uv add` | `pyproject.toml`: managed interpreters only |
| The command | `xs`, installed as `.venv/bin/xs`; source in `src/xzii_services` | `uv run xs --help` |
| The store | `store/` in the checkout (ignored): leases, the journal, later images and kernel builds | `ls store` |
| Caches | uv and zig: `/Volumes/PMD/.cache`, machine-wide from `~/.zshenv`; pytest: `.cache/` in the checkout | `uv cache dir`; `pyproject.toml` |
| Tests | `uv run pytest -q` (seconds; no bench, no emulator) and `uv run ruff check` | run them |

## Resources only one holder can have

Every exclusive thing on this machine is taken through a lease. Nothing is asked of a session, and
no session grants one: the command answers at once.

| Resource | Lease name | What it covers |
|---|---|---|
| The controller | `unit` | Anything that changes it or runs on it. Reading it over SSH needs no lease. |
| The emulator | `emulator` | One emulated machine on this host at a time. |
| A kernel build | `kernel-build` | One build at a time. |

Not yet under a lease: UDP port 69 on this machine. The TFTP server that holds it today was started
by hand; check with `lsof -nP -iUDP:69` before starting another.

The process:

1. Name yourself: `export XZII_HOLDER='<your session's name>'`.
2. Look: `xs lease status`.
3. Take it for exactly as long as the work:
   - one command: `xs lease run RESOURCE --for 'WHAT' -- COMMAND...` (the lease ends when COMMAND does,
     however it ends);
   - several commands: `xs lease hold RESOURCE --for 'WHAT' --minutes N`, then `xs lease release RESOURCE`.
4. Held by another: exit status 75 and one line naming the holder. Wait with `--wait SECONDS`, or do
   something else. Never work around a refusal, and never ask another session to.
5. Release before going idle. A hold ends by itself after its minutes.

A lease is the operating system's lock on `store/leases/RESOURCE.lock`, inherited by the command, so
a dead process holds nothing. It keeps cooperating sessions apart; it is not a permission. What needs
Colin's word still needs it with a lease in hand: any write to the controller's storage or boot
environment, anything lasting on the router, and a load or boot of an image that may need a reset.

Another program calls `.venv/bin/xs` directly, never through `uv run`: `uv run` stays as a parent of
what it starts, and `lease run` has to become the command.

## Never in a commit or a message

An address, serial number or Ethernet address of the controller or of any host of the bench.
Anything made from the controller's own software or settings (`/build`, `/unit`, `/store` are ignored).

## How work is done here

- One current way to do each thing. When something is replaced, the old code, names, settings and
  tests go in the same change; nothing is kept for compatibility.
- Docs say what is true now. A change to behaviour updates every place that describes it; history
  belongs to git.
- Shared code lives in `src/xzii_services/util`; each way of delivering an image has its own module.
- A workaround is a reason to stop and ask Colin whether there is a direct way.
- Nothing is written into the `xzii` checkout or its worktrees from here. What `xzii` must change is
  asked of its sessions through "xzii - Orchestrator".

## Being replaced

`tools/`, `images/stock_observe/`, `services/`, `rehearsals/`, `probes/`, `tests/e2e`, `tests/unit/tools`,
`tests/unit/services` and the docs under `docs/components` are what this project started from; they
import `xzii`'s Python from `../xzii`. Each goes when its replacement in `src/xzii_services` is shown
working. Do not extend them.
