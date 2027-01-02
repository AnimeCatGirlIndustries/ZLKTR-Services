# One change at a time

Status: Built.

Source: `src/zlktr_services/holding.py`.

One command at a time changes the unit. It keeps the sessions of one host apart, and is no guard
against one that goes round `xs`.

## Implements

None.

## Interfaces

| Takes the lock, for as long as it runs | Takes nothing |
|---|---|
| `xs load`, `xs deck` | `xs load --plan`, `xs unit status`, `xs unit ssh`, whatever is done in it |
| `xs bootloader install`, `restore`, `arm`, `restart` | `xs bootloader plan`, `capture` |
| `xs kernel install`, `restore` | `xs kernel plan` |
| `xs flashroot install`, `update`, `restore` | `xs flashroot plan`, `restore --plan` |
| `xs bootenv write` | `xs bootenv show` |

While one runs, another is refused before it asks the unit anything: exit status 75, and one line
that names the session, the component it was started in, what the command does, since when, and its
process. Nothing waits and nothing was changed.

## Behaviour

The lock is the operating system's (`flock`) on `leases/unit.lock` in the store. It ends with the
command, however that ends, so nothing has to judge whether it is stale. The file's text says whose
it is, for the one refused. Do not remove the file by hand.

It lasts for one command. Sessions that share a sitting of several agree on it between themselves.

What a command started on the unit can outlast it, when `xs` is killed or its connection ends. The
loader and slot writers look for their own block writer before they write, and the flash root's for
the mtd-utils it uses. Nothing else looks. After a write that was cut off, see that none of
`mtd-block-write`, `flash_erase`, `nandwrite`, `ubiformat`, `ubiattach` and `ubiupdatevol` runs
there before any other change.

Emulated machines and builds are not its business: they start at once.

## Limits and budgets

At most 65,536 bytes of the file's text are read.

## How it is checked

`tests/unit/xs/test_holding.py`.

## Open

None.
