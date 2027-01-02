# The store and the journal

Status: Built.

Source: `src/zlktr_services/util/store.py`, `util/journal.py`, `util/keep.py`, `util/redact.py`.

The store is the host's one record: the images and their catalog, the journal, what was saved before
each write to the unit's flash, and the lock of the command that is changing the unit. Every `xs` on
a host uses the same one. The build directory is where the other components publish what they build.

## Implements

None.

## Interfaces

### Where they are

A host names each once, in git's configuration, and `xs` reads it there. So a shell needs only `xs`,
and no profile names a store. How a host is set up is in the umbrella's
[stores.md](../../../docs/development/stores.md).

| | In git's configuration | In the environment, for one command |
|---|---|---|
| The store | `zlktr.store` | `XS_STORE` |
| The build directory | `zlktr.build` | `ZLKTR_BUILD_DIR` |

The configuration read is the umbrella's that has this checkout as a submodule, by way of the
submodule's main worktree for a linked one, else the checkout's own. With both in the environment no
git is asked, which is how a job without settings runs.

Refused: a directory that neither names, a name that is not absolute, and one that is not a
directory. `xs` makes neither: a mistyped name would start a second store in silence. A wrong build
directory is refused by the commands that use it.

### What is in the store

| Path | Holds | Contract |
|---|---|---|
| `catalog.json`, `images/NAME/` | the images and which is selected | [catalog.md](catalog.md) |
| `journal.jsonl` | what `xs` did or refused | below |
| `leases/unit.lock` | the lock of the command that is changing the unit | [one-change-at-a-time.md](one-change-at-a-time.md) |
| `bootenv/`, `bootloader/`, `slots/`, `flashroot/` | what was saved before a write, and each run's result | [flash-writers.md](flash-writers.md) |

It is never committed, and it is private: a saved environment block has the unit's identity, and a
saved partition may have the factory's software.

## Behaviour

**The journal** gets one line of JSON for each thing: `at`, `who`, `verb`, and what the verb adds. A
line is one append, so lines of commands that run at once do not mix. Who is the session's name in
`ZLKTR_HOLDER`, else `an unnamed session in WORKTREE`, the umbrella worktree it was started in;
never the user's login name, which every session shares. A failure is recorded where it can be: a
journal that cannot be written does not hide what failed. A reader passes over a line it cannot
read.

**A record names a path** by its place in the store or the build directory (`store:...`,
`build:...`), and any other by its name alone, never by where those directories are. An image's own
manifest is the exception: packaging writes in it where its specification and its inputs were.

**A file that something later depends on** is on the disk whole before its name is there: written
beside it, made durable, renamed, and the directory made durable. Each save before a write to the
flash is kept so, with the record that names it, before the first write. So a write that fails, a
unit that is gone and a host that loses its power each leave a save that restores.

**Addresses** are replaced in what is printed and recorded: an Ethernet or IPv4 address in the
results of `xs load --plan`, `xs kernel`, `xs flashroot` and `xs bootenv show`, in the message for a
unit that does not answer, in what SSH says of a command that failed, and in the reason an `xs load`
failed. No entry has the address of a machine that fetched an image or asked for the server.

**To move the store,** stop `xs serve` and every client, move the whole directory with its saves and
journal, and name the new place in the setting. A client whose environment still names the old one
is refused. Then `xs list`.

## Limits and budgets

| | |
|---|---|
| A question to git | 10 s |
| A run's directory | named by its start to the second, `YYYYMMDD-HHMMSS`; a second in the same second gets `-1` |
| The journal | grows by a line a thing. Nothing shortens it |

## How it is checked

`tests/unit/xs/test_store_setting.py`, `test_who.py`, `test_keep.py`, `test_isolation.py`.

## Open

| Open | Done when |
|---|---|
| Two failures can still print an address: `fdtput` failing in `xs load`, whose words hold the Ethernet address in six parts, and the end of the shared connection running out of time | the first is refused in words of its own, and the second is passed over |
