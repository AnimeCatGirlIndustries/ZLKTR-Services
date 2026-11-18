# xzii-services: how to work here

This project is everything between a build and the XDJ-XZ controller running it: the image catalog,
the TFTP server, the boot settings, the kexec load, the stock 3.0 builds, and the leases of this
machine's exclusive resources. `xzii` (the checkout beside this one) is development; it hands over
built files and calls this project's one command, `xs`. [README.md](README.md) lists the commands and docs.

## The stack, to confirm before acting

| Question | Answer | How to confirm |
|---|---|---|
| Repository | `/Volumes/PMD/Projects/xzii-services`, branch `main`, no worktrees, no remote | `git rev-parse --show-toplevel --abbrev-ref HEAD` |
| Python | uv only: `uv run`, `uv sync`, `uv add` | `pyproject.toml` |
| The command | `xs`, installed as `.venv/bin/xs`; source in `src/xzii_services` | `uv run xs --help` |
| The store | `store/` in the checkout (ignored) | `ls store` |
| Caches | uv and zig: `/Volumes/PMD/.cache` (set in `~/.zshenv`); pytest: `.cache/` in the checkout | `uv cache dir` |
| Tests | `uv run pytest -q` and `uv run ruff check` | run them |
| The TFTP server | `xs serve` on UDP 69 | `lsof -nP -iUDP:69` |

## Resources only one holder can have

Every exclusive thing on this machine is taken through a lease. The command answers at once; no
session grants or administers one.

| Resource | Lease name | What it covers |
|---|---|---|
| The controller | `unit` | Anything that changes it or runs on it. Reading it needs no lease. |
| The emulator | `emulator` | One emulated machine on this computer at a time. |
| A kernel build | `kernel-build` | One build at a time. |

1. Name yourself: `export XZII_HOLDER='<your session's name>'`.
2. Look: `xs lease status`.
3. Take it for exactly as long as the work:
   - one command: `xs lease run RESOURCE --for 'WHAT' -- COMMAND...` (the lease ends when the command
     does, however it ends);
   - several commands: `xs lease hold RESOURCE --for 'WHAT' --minutes N`, then `xs lease release RESOURCE`.
4. Held by another: exit status 75 and one line naming the holder. Wait with `--wait SECONDS`, or do
   something else. Never work around a refusal, and never ask another session to.
5. Release before going idle. A hold ends by itself after its minutes.

`xs` verbs that change the controller (`xs load`, `xs bootenv write`) take the `unit` lease themselves.

A lease is the operating system's lock on `store/leases/RESOURCE.lock`, inherited by the command, so a
dead process holds nothing. It keeps cooperating sessions apart; it is not a permission.

Another program calls `.venv/bin/xs` directly, never through `uv run`: `uv run` stays as a parent of what
it starts, and `lease run` has to become the command.

Programs that open their own connections to the controller must run where macOS allows local network
access: [docs/network.md](docs/network.md#macos-local-network-permission).

## Never in a commit or a message

An IP address, serial number or Ethernet address of the controller or of any device on this network.
Anything made from the controller's own software or settings (`/build`, `/unit`, `/store` are ignored).

## How work is done here

- One current way to do each thing. When something is replaced, the old code, names, settings and
  tests go in the same change; nothing is kept for compatibility.
- Docs state how the system works now. A change in behaviour updates every place that describes it;
  history belongs to git.
- Shared code lives in `src/xzii_services/util`; each way of delivering an image has its own module.
- A workaround is a reason to stop and ask whether there is a direct way.
- Nothing is written into the `xzii` checkout or its worktrees from here. What `xzii` must change is
  asked of its sessions through "xzii - Orchestrator".
