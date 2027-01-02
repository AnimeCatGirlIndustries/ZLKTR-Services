# Documents

How `xs` is built and what each of its parts does. What it is for and how it is started is in the
[README](../README.md); the rules of working here are in [AGENTS.md](../AGENTS.md).

| Document | Holds |
|---|---|
| [architecture.md](architecture.md) | where Services sits, the three ways an image reaches the unit, the commands and how each ends, and where each thing is in the source |
| [development.md](development.md) | the tests and the host's network, and the checkout that a running `xs serve` uses |
| [plan.md](plan.md) | what comes next |

## Contracts

What each part does, in the form the umbrella's
[guide](../../docs/development/documentation.md#a-components-contract) gives a contract. All are
built.

| On the host | Holds |
|---|---|
| [store.md](contracts/store.md) | the store and the build directory, the journal, and how a file is kept |
| [image-package.md](contracts/image-package.md) | the specification, the FIT, its identity, and what makes an image admitted |
| [catalog.md](contracts/catalog.md) | the images, and the one that is selected |
| [network-start.md](contracts/network-start.md) | `xs serve`: telling the loader where this host is, and giving it the image |

| On the unit | Holds |
|---|---|
| [reaching-the-unit.md](contracts/reaching-the-unit.md) | how it is found, what its system must provide, and every time limit |
| [one-change-at-a-time.md](contracts/one-change-at-a-time.md) | the lock |
| [replacement-start.md](contracts/replacement-start.md) | `xs load`: an image started now, by kexec |
| [deck-program.md](contracts/deck-program.md) | `xs deck`: a build of the deck program run now |

| Writing its flash | Holds |
|---|---|
| [flash-writers.md](contracts/flash-writers.md) | what all four writers share |
| [loader-copies.md](contracts/loader-copies.md) | one copy of the loader |
| [kernel-slots.md](contracts/kernel-slots.md) | one kernel slot |
| [flash-root.md](contracts/flash-root.md) | the installed system's partition: laid out, updated, put back |
| [environment.md](contracts/environment.md) | the partition that has the unit's identity |
