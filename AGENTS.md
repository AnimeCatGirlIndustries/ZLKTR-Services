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

## Leases and live installations

Every live checkout on the host uses the one store the machine names (`zlktr.store`;
[where it is set](docs/architecture.md#the-store-and-the-journal)). Set
`ZLKTR_HOLDER` to a short session name. Run `.venv/bin/xs lease status` first.
Use the executable directly for process ownership because uv stays as a parent.

```sh
xs lease run RESOURCE --for 'purpose' -- COMMAND
# For a bounded sequence instead
xs lease hold RESOURCE --for 'purpose' --minutes N
xs lease release RESOURCE
xs lease note RESOURCE KEY=VALUE   # under `lease run`: change the holder's notes
```

- `unit` covers changes and commands on the controller. `xs load` and `xs bootenv write`
  acquire it automatically. Hardware work, deployment, restarts and each NAND write
  require explicit direction. Leases only coordinate access.
- `kernel-build` is exclusive. `emulator` grants a slot for each of half the host's
  processors (four on eight) via `XS_LEASE_SLOT`, for machines on the counted clock.
  Use `zlktr-emu` for launches. A machine on the host's clock takes every slot
  (`--sole`); a run that asserts a time takes `--timed`: every slot, and only
  once no build that is not paused holds `build` and the host's load is under the limit.
- Exit 75 means busy, a disk with too little room or, for a timed run, a host that is not quiet: not run,
  never a failure. A line that begins `not started:` is the disk: make room, do not repeat the run.
  `xs lease status RESOURCE` gives 75 too, for busy alone. Queue with
  `--wait SECONDS` or continue other work. Never bypass a lease. Release holds before going idle.

The editable install reloads `xs serve` on source changes. Loader suites hash
`src/` and `tests/emulator/` at startup. Fast-forward a live checkout only after
checking for active campaigns. Run the U-Boot loader suite against delivery changes
before the next loader installation.
