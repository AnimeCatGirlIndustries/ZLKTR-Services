# Reaching the unit

Status: Built.

Source: `src/zlktr_services/unit.py`, `delivery/remote.py`.

How `xs` finds the unit, runs commands on it and puts files there, and what it needs of the system
that runs there. In what it prints, `xs` calls the unit the controller.

## Implements

None.

## Interfaces

### Finding it

The unit takes its address by DHCP and sends the host name `xdj-xz`. `xs` asks the router for that
name: this host's default gateway, with `dig`, since the host's own resolver may be a VPN's. So no
address is written anywhere. It needs a router that names its DHCP clients, and nothing set there.

`XS_UNIT_SSH`, a JSON list, replaces the whole SSH command line, for a unit reached another way.

### What the running system provides

A root is held to this list. What the flash writers need besides is the recovery image's
([flash-writers.md](flash-writers.md)).

| | What | For |
|---|---|---|
| Name | `eth0` by DHCP, sending the host name `xdj-xz` | the router answers that name; nothing else finds the unit |
| SSH | root by public key over the network. The keys are built in from a path given at the build and never tracked | every command runs over it, and the loader's emulator suites |
| Commands | `sh cat uname readlink pidof awk df sha256sum mkdir rm mv chmod kill ls test umount nohup sleep` on PATH, and `kexec` (`-l` with `--dtb`, `--initrd`, `--command-line`; `-u`) | what the commands run |
| Kernel interfaces | `/proc`, `/sys`, `/sys/kernel/kexec_loaded`, `/proc/device-tree/model`, cgroup2 at `/sys/fs/cgroup` | a load's checks |
| RAM | `/tmp` a tmpfs with room for an image and 64 kB; `/run` a tmpfs | what is put there; the program's files |
| Supervisor | `/proc/1/exe` is `/sbin/supervisor`. On SIGTERM it restarts: it stops the program and every service, syncs, lets the drives go and, but on the recovery image, the flash root's volumes, and with a kernel loaded starts it, else restarts through the loader | [replacement-start.md](replacement-start.md) |
| Development | with `dev` on the kernel's command line the supervisor reads `/run/deck.path` at each start of the program, and starts a program again that SIGTERM ended with status 0 | [deck-program.md](deck-program.md) |
| Watchdog | `/dev/watchdog` opened and fed within 30 s of the kernel's start | the loader starts it, and the kernel feeds it only until then |

## Behaviour

One run of `xs` makes one SSH connection and sends every command through it, by a socket in
`/tmp/xs-ssh-UID`, a directory that is this user's alone or is not used. The router is asked at most
once a minute. After a load a new connection is made to an address asked for again, as the old one
went with its kernel. An image makes a new host key at every start, so the key is not checked.

Before any delivery `xs` asks what the unit is (an XDJ-XZ, real or emulated, by its tree's `model`),
for the words of its kernel's command line, and whether `/tmp` is RAM with room. A file put there is
checked by its SHA-256, or its MD5 where the system has no `sha256sum`, before anything uses it.

When a command runs out of time `xs` stops with `the controller did not answer within N s` and does
not try again. What it started on the unit may still run there. What clears up after a write is
tried, and its own failure passed over, so the message is why the write failed. The exit status is
3, but 1 from `bootenv write`, `flashroot install`, `flashroot update` and a restore from a
snapshot, which name the command that puts their save back. A load whose reading of the environment
runs out goes on without the Ethernet address.

## Limits and budgets

On the host's clock, and sized for the unit itself.

| What | Limit | Where |
|---|---|---|
| Making a connection | 8 s | `unit.py`, `OPTIONS` |
| The shared connection with no answer | about 8 s: three checks 2 s apart, given up at the next | `unit.py`, `SHARED` |
| The router's answer | 3 s a question, two names | `unit.py` |
| Putting a file in RAM | 60 s, and a second for each 100,000 bytes | `remote.py`, `stage` |
| The deck program started again | 20 s, looked at each second | `program.py`, `START_SECONDS` |
| The unit back after a load | 180 s, tried every 3 s, each try 10 s | `kexec.py`, `START_SECONDS` |
| Reading the device tree; loading the kernel | 60 s | `device.py`, `kexec.py` |
| A dump of a loader's or a kernel's partition | 120 s raw, 180 s corrected | `nand_io.py` |
| The writer, for one erase block; waiting for one left running | 120 s; 120 s and 30 more | `nand_io.py`, `WRITER_SECONDS` |
| The environment: read; erase; write | 120 s; 60 s; 60 s | `bootenv.py` |
| The flash root: dump, erase, format or write the partition | 1,800 s | `flashroot.py` |
| The flash root: a volume written; read or hashed whole | 600 s; 900 s | `flashroot.py`, `VOLUME_READ_SECONDS` |
| The flash root: attach; make a volume; detach at the end | 300 s; 60 s; 120 s | `flashroot.py` |
| Every other command, the detach after a failure among them | 30 s | `unit.run` |
| `xs unit ssh` | none | |

Under `XS_UNIT_SSH` the first two apply only if it names them.

An emulated unit can run far behind the host's clock, so a limit can run out there with nothing
wrong. The programs in `tests/emulator/` therefore give a connection 60 s and every command ten
times its limit here, at most an hour, and a load 900 s with each try 100 s (`machine.py`,
`load.py`). They use no shared connection. `xs` cannot count on the machine's own clock: it reaches
a machine only by SSH, and that clock is read over the emulator's monitor. The whole rule is the
umbrella's [emulator.md](../../../docs/development/emulator.md).

## How it is checked

`tests/unit/xs/test_emulated.py` for the limits on an emulated unit. Everything else is under each
command that uses it.

## Open

| Open | Done when |
|---|---|
| The unit found by mDNS in place of the router's DNS: every image announces its own `.local` name and its SSH service | `xs unit status` works on the utility, recovery and release images with a router that names no clients |
| One fixed host key in the images, so that it can be checked | the images carry one |
