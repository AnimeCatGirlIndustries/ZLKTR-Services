# Services development

Read [README.md](README.md) and the affected contract. Work on a branch in an isolated
checkout. For changes across components use one umbrella worktree with its own clones.
State required access up front. Complete, test, commit and push authorized work, reporting
the tested revision and gaps. If blocked, give the exact command or decision needed and
continue independent work.

## Design and verification

- Start with a failing example in `tests/unit/`. Run the affected pytest node or file
  first. Use compact synthetic data. Exercise full geometry for layout or writer
  changes and the affected emulator path for delivery changes. See the README for commands.
- Keep shared Services utilities in `src/zlktr_services/util`. Producers define image
  content. Services checks formats, hashes, loader constraints and write preconditions.
  Preserve each writer's backup, refusal and read-back behavior.
- Update the owning spec with code. Describe behavior and limitations directly.
  Remove replaced paths and dead tests while preserving coverage of failure cases.
  Keep captures, logs, device identifiers and private paths outside the repository.

## The store, the controller and live installations

Every live checkout on the host uses the one store the machine names (`zlktr.store`;
[where it is set](docs/architecture.md#the-store-and-the-journal)). Set
`ZLKTR_HOLDER` to a short session name, which the journal and a refused command show.

- Reading the controller asks for nothing: what takes nothing from a running program and
  clears nothing. Hardware work, deployment, restarts and each NAND write require
  explicit direction.
- [One command at a time changes the controller](docs/architecture.md#one-command-at-a-time-changes-the-controller).
  Another is refused with exit 75: nothing was run or changed, so it is not a failure.
  Run it again once the named command has ended. That lock lasts for one command, and `xs unit ssh`
  has none: agree by message on a sitting of several commands or on a change made over ssh.
- Emulated machines and builds start at once. Use `zlktr-emu` for launches.

The editable install reloads `xs serve` on source changes. Loader suites hash
`src/` and `tests/emulator/` at startup. Fast-forward a live checkout only after
checking for active campaigns. Run the U-Boot loader suite against delivery changes
before the next loader installation.
