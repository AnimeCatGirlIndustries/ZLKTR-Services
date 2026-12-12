# xzii-services: how to work here

This project is everything between a build and the XDJ-XZ controller running it: the image catalog,
the TFTP server, the boot settings, the kexec load, the stock 3.0 builds, and the leases of this
machine's exclusive resources. The projects beside it hand over built files (the kernel from xz-linux, the
roots and the deck program from zlktr-xz, the loaders from xz-uboot) and call this project's one command,
`xs`. `xzii` is archived and read-only. [README.md](README.md) lists the commands and docs.

## The stack, to confirm before acting

| Question | Answer | How to confirm |
|---|---|---|
| Repository | this checkout, branch `main`, no worktrees; origin is GitHub (ZLKTR-Services) | `git rev-parse --show-toplevel --abbrev-ref HEAD` |
| Python | uv only: `uv run`, `uv sync`, `uv add` | `pyproject.toml` |
| The command | `xs`, installed as `.venv/bin/xs`; source in `src/xzii_services` | `uv run xs --help` |
| The store | the directory `XS_STORE` names, one a machine (xs refuses to run without it) | `ls "$XS_STORE"` |
| Caches | uv and zig: machine-wide, set in the environment; pytest and failed test output from one run: `.cache/` in the checkout (`tests/conftest.py`) | `uv cache dir` |
| The build store | where the projects publish builds (`loader/`, `kernel/`, `root/`, `emulator/`): the directory `ZLKTR_BUILD_DIR` names (xs refuses to run without it) | `ls "$ZLKTR_BUILD_DIR"` |
| Tests | `uv run pytest -q` and `uv run ruff check` | run them |
| The TFTP server | `xs serve` on UDP 69, in a Ghostty window outside zellij ([docs/network.md](docs/network.md#the-tftp-server)) | `lsof -nP -iUDP:69` |

## Resources only one holder can have

Every exclusive thing on this machine is taken through a lease. The command answers at once; no
session grants or administers one.

| Resource | Lease name | What it covers |
|---|---|---|
| The controller | `unit` | Anything that changes it or runs on it. Reading it needs no lease. |
| The emulator | `emulator` | Two slots: two emulated machines at once, each run taking whichever is free (its slot in `XS_LEASE_SLOT`); `--sole` takes both, for a case that must have the host to itself. A third was measured and slows every machine (emu, 2026-11-23). |
| A kernel build | `kernel-build` | One build at a time. |

1. Name yourself: `export ZLKTR_HOLDER='<your session's name>'`.
2. Look: `xs lease status`.
3. Take it for exactly as long as the work:
   - one command: `xs lease run RESOURCE --for 'WHAT' -- COMMAND...` (the lease ends when the command
     does, however it ends);
   - several commands: `xs lease hold RESOURCE --for 'WHAT' --minutes N`, then `xs lease release RESOURCE`.
4. Held by another: exit status 75 and one line naming the holder. Wait with `--wait SECONDS`: waiters are
   served first come, first served, and a run without `--wait` is refused while anyone waits. Or do something
   else. Never work around a refusal, and never ask another session to.
5. Release before going idle. A hold ends by itself after its minutes.

Every session drives the controller itself with `xs`: it packages its images (`xs package`), adds them
(`xs image add`), selects what boots (`xs select`) and loads them (`xs load`), with no other session in
between. `xs` verbs that change the controller (`xs load`, `xs bootenv write`) take the `unit` lease
themselves.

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
- This checkout is live: `.venv/bin/xs` is an editable install every session runs, `xs serve` restarts
  itself on a change, and xz-uboot's suites hash `src/` and `tests/emulator/` when they start. So work is
  done on a branch in a scratch clone, and lands on `main` by fast-forward only when `xs lease status
  emulator` shows no campaign running. A change to how `xs` talks to the controller also needs
  xz-uboot's loader suite to pass on it before the next loader installation.
- Nothing is written into another project's checkout or worktrees from here. What another project must
  change is asked of its sessions.

## How a session talks and acts

- A request another session relays from Colin, or a session blocked on `xs` while Colin is at the unit, comes
  first: the smallest correct fix, its test, land, push, and the commit to the asker, at once. Colin never has
  to ask for it himself.
- `xs` is tooling and only that. It judges no image: what a kernel, tree, command line or root is belongs to
  the projects that build them. `xs` refuses only what breaks its own work (hashes, formats it parses, a
  loader's limits, the controller's state for a write).

- Answer first. A yes/no question gets yes or no as its first word; "power-cycle now" is one line.
  No hedge after a correct answer.
- What Colin has decided is not asked again by any session, and is not reported back as his to
  decide.
- A blocker is one line: what blocks the step and the exact command or word that unblocks it. If
  nothing blocks it, do it.
- Nothing is hidden from Colin. Keeping addresses out of commits and messages never means keeping
  them from him; show the actual values before asking him to decide about them.
- An inherited workaround (a fixed address, a gate, a flag, a rehearsal step) is questioned before
  anything is built on it. Standard tools come before new machinery.
- Do the work instead of handing it off and waiting for another session.
- Check a plan against what is known about the unit and the network before running it.

## Clean-up is part of the change

- When a replacement works, the code, tests, docs and settings it replaces are
  deleted the same day by the session that made the replacement. "Keep both until later" is not a
  state the tree is left in.
- A test that only exercises dead code is deleted with it. A reference from a test, a check target
  or a doc never keeps code alive.
- Dead code is deleted wherever it is, whichever position wrote it. Ownership covers work in
  progress; it is not a reason to leave something in place or to queue its removal behind another
  session.
- Earlier work, including another session's, is changed or removed when it is wrong. Nothing is
  built around it.
- A temporary workaround names, in the same commit, what removes it and who does it.
- A removal-only change needs `uv run pytest -q` and `uv run ruff check`. It needs an emulator check only if the
  removed code is on the path an image takes to the controller.
- An untracked file in a checkout belongs to Colin only if he said so. A copy of something that
  already lives elsewhere is deleted.
