# Architecture

How `xs` is put together, and how its main mechanisms work. The detailed contracts are in
[packaging.md](packaging.md) (packages, kexec, the NAND writers), [boot-settings.md](boot-settings.md)
(what boots, the environment partition) and [network.md](network.md) (how the controller is found).
This document links to them rather than repeating them.

## Where it sits

The other projects build things and hand them over as files with manifests. This project never imports
their code.

| From | What | Where it is read from |
|---|---|---|
| The kernel project (ZLKTR-Linux) | The kernel, its device trees and `System.map` | The kernel store, named in a package spec by path and SHA-256 |
| The runtime project (ZLKTR-XZ) | Root filesystems, the system volume for the flash root, the deck program | The root store; the deck program as a file |
| The boot loader project (ZLKTR-UBoot) | A loader build (its contract and tools), and NAND packages for a loader copy or a kernel slot | The loader store, the build store's `loader/<build id>/`; packages as directories |
| The emulation project (ZLKTR-Emulation) | The emulated controller | Started by this project's kexec regression, and by the boot loader project's suites, which run this project's loader and slot code |

From there to the controller is this project's work. There are three ways an image reaches it:

1. **Network boot.** `xs package` makes a FIT, `xs image add` puts it in the catalog, `xs select` chooses
   it, and `xs serve` gives it to the boot loader by TFTP at the controller's next power-on.
2. **Kexec.** `xs load` puts the image in the running controller's memory and starts it now. Nothing is
   written to flash; a power cycle returns the controller to its boot settings.
3. **NAND.** From a recovery image, `xs bootloader`, `xs kernel` and `xs flashroot` write a loader copy, a
   kernel slot or the flash root, and `xs bootenv write` writes the environment partition. Loader copy 1
   alone can also be written from a running release ([packaging](packaging.md)).

## The command

Everything is one command, `xs` (`src/zlktr_services/cli.py`). `uv sync` installs it as `.venv/bin/xs`;
other programs call that path directly. `uv run xs COMMAND --help` lists each command's options.

| Command | What it does |
|---|---|
| `xs package SPEC --loader BUILD --out DIR` | Packages a kernel, its device tree and (when it has one) its initramfs into a FIT for one loader build |
| `xs image add/check/rename/remove/inspect` | The catalog's images; `inspect` checks a FIT or package without adding it |
| `xs list`, `xs select NAME`, `xs select --clear` | Which image the controller boots at its next power-on |
| `xs serve`, `xs export-tftp DIR` | The TFTP server; the same files written to a directory, for the emulator |
| `xs load NAME --plan`, `xs load NAME` | A read-only check of the running controller; a kexec load |
| `xs deck FILE`, `xs deck --back` | A development build of the deck program, run now without a kexec |
| `xs unit status`, `xs unit ssh` | What the controller runs; a shell on it |
| `xs bootloader capture/plan/install/restore/arm/restart` | One loader copy in the boot partition |
| `xs kernel plan/install/restore a\|b PACKAGE` | One kernel slot |
| `xs flashroot plan/install/update VOLUME`, `xs flashroot restore SAVED` | The root filesystem on the controller's own flash |
| `xs bootenv show`, `xs bootenv write --file BLOCK` | The environment partition, which holds the unit's identity |
| `xs lease run/hold/release/status` | The leases |

Every command ends with one of these exit statuses: 0 done; 1 refused (something `xs` does not do, or
stopped before doing, printed as `REFUSED: why`); 2 failed; 3 the controller did not answer; 75 not
started: a lease is held by another, a disk has too little room, or the host is not quiet
([leases](#leases)).

### The store and the journal

The store is this computer's state, one a machine, so every `xs` on it shares one set of leases. The build store
is where the projects publish what they build. Records written by a run name a path inside either by its place there (`store:...`,
`build:...`), never by where the directory is. It holds the catalog (`catalog.json` and `images/NAME/boot.img`), the
leases (`leases/`), the journal, and what each NAND write saves (`bootenv/`, `bootloader/`, `slots/`,
`flashroot/`). It is never committed.

Where it is set (`src/zlktr_services/util/store.py`). Services has no default: a store inside a
checkout is another set of leases for each worktree, so the store is outside every checkout
and absolute. A machine names it once, with the build store, in git's configuration
(`zlktr.store`, `zlktr.build`), and `xs` reads it there itself: in the umbrella that holds
this checkout as a submodule (a linked worktree of the submodule reads the same umbrella), else
in the checkout. So a shell needs only `xs`, from the environment's own activation or by its
path; no shell profile or source step names a store. `XS_STORE` and `ZLKTR_BUILD_DIR` in the
environment override the setting for that command, and a job with no settings (CI) sets them.
A command `xs lease run` starts is given both as `xs` resolved them when it takes the lease; a
command started under a lease already held, by its token, keeps the environment it has. Without
both in the environment `xs` needs a git that will read the checkout. Refused: a directory named
by neither, a name that is not absolute, and a store that is not an existing directory. A build
store that is not one is refused by the verb that uses it, not by `lease run`, which only passes
its name on. `xs` makes neither: on a new host make the store first, and the umbrella's
`tools/prepare-machine` makes the build store. The umbrella's
[development guide](https://github.com/AnimeCatGirlIndustries/ZLKTR/blob/main/DEVELOPMENT.md)
says where a machine sets them.

To relocate the store, stop all clients and `xs serve`, confirm every lease is free,
and move the whole directory including lock files, saves and journal. Name the new place
in the machine's setting (`zlktr.store`) before restarting; a client whose environment still
names the old one is refused. Verify the catalog and lease status.
Keep published builds separate from these records.

The journal, `journal.jsonl` in the store, gets one line of JSON for each thing `xs` did or refused: when,
who, what, and the details (`src/zlktr_services/util/journal.py`). Lines from commands running at once do
not mix, because each is one write. Who is the holder name in `ZLKTR_HOLDER`, or the user's login name.
No journal entry records the TFTP client's address. The results of `xs load --plan`, `xs kernel`,
`xs flashroot` and `xs bootenv show`, and the message for an unreachable controller, pass through a redactor
that replaces IP and Ethernet addresses (`src/zlktr_services/util/redact.py`). The store is private all the same:
a saved environment block holds the unit's identity (its Ethernet address and serial number), and a NAND
capture holds the controller's own software.

### Reaching the controller

`src/zlktr_services/unit.py`. The controller takes its address by DHCP, and the router gives that address
the name `xdj-xz`. `xs` asks the router itself for that name (this computer's default gateway, with `dig`),
so no address is written anywhere. One run of `xs` makes one SSH connection and sends every command
through it. `XS_UNIT_SSH` can replace the whole SSH command line, for a controller reached another way.
If the controller does not answer, a command exits with status 3.

`src/zlktr_services/delivery/remote.py` holds what every delivery asks first: what the controller is (an
XDJ-XZ, real or emulated), the words of its running kernel's command line, and whether its `/tmp` is RAM
with room enough. It also puts files in the controller's RAM and checks each one arrived whole, by
`sha256sum` (or `md5sum` where that is all the system has), before anything uses it.

#### Time limits

What `xs` allows the controller over SSH. Every limit is on this computer's clock and is sized for the
controller itself. An emulated machine keeps its own clock and can run at a fraction of the host's pace, so on
one a limit can run out while nothing is wrong (the umbrella's development guide, "Emulator time", row 12).

| What | Limit | Where |
|---|---|---|
| Making a connection | 8 s | `unit.py`, `OPTIONS` |
| `xs`'s own shared connection with no answer | about 8 s: three checks 2 s apart, given up at the next | `unit.py`, `SHARED` |
| Putting a file in RAM | 60 s, and a second for each 100,000 bytes | `remote.py`, `stage` |
| The deck program started again | 20 s, looked at each second | `program.py`, `START_SECONDS` |
| The controller back after a kexec load | 180 s, tried every 3 s, each try 10 s | `kexec.py`, `START_SECONDS` |
| Reading the device tree; loading the kernel for kexec | 60 s | `device.py`, `kexec.py` |
| A dump of a loader or kernel partition | 120 s raw, 180 s corrected | `nand_io.py` |
| The writer, for one erase block; waiting for one left running | 120 s; 120 s and 30 more | `nand_io.py`, `WRITER_SECONDS` |
| The boot environment: read; erase; write | 120 s; 60 s; 60 s | `bootenv.py` |
| The flash root: dump, erase, format or write the partition | 1,800 s | `flashroot.py` |
| The flash root: a volume written; read or hashed whole | 600 s; 900 s | `flashroot.py`, `VOLUME_READ_SECONDS` |
| The flash root: attach; make a volume; detach at the end | 300 s; 60 s; 120 s | `flashroot.py` |
| Every other command but `xs unit`'s own, which has none; the detach after a failure among them | 30 s | `unit.run` |

`XS_UNIT_SSH` replaces the whole SSH command line, so the first two apply under it only if it names them. The
emulator runs in `tests/emulator` name the first and not the second. The tightest on an emulated machine are
then the connection's 8 s, a kexec try's 10 s and the program's 20 s.

When a command runs out, `xs` stops with "the controller did not answer within N s" and does not try it again; what it
started on the controller may still be running there. What clears up after a write is tried and its own failure
passed over, so the message is why the write failed. The exit status is 3, but 1 from `bootenv write`, `flashroot install`, `flashroot
update` and the restore of a whole-NAND snapshot, which name the command that puts their save back. A connection that is
lost says "on the controller, ... failed". The kexec wait and the program's start have their own messages (exit 3 and exit 1). One is
passed over: a load whose reading of the boot environment runs out goes on without the Ethernet address.

What has been seen: one kexec load ran out its 180 s (2026-11-18, the store's journal). The journal cannot show the
rest, since most commands write no failure to it. No log the loader's cases kept from 2026-12-21 to
2026-12-27 has one; the longest connection and login they measured on an emulated machine was 6.0 s.

`xs` cannot count these on the machine's clock: it reaches a machine only by SSH, as it does the unit, and the
machine's clock is read over the emulator's monitor. A runner that has the monitor can bound the whole of `xs` on it.

## Leases

`src/zlktr_services/lease.py`; how a session takes one is in [AGENTS.md](../AGENTS.md).

Several sessions work on this machine at once, and three things can only have one user at a time:
the controller (`unit`), the emulator (`emulator`) and a kernel build (`kernel-build`). Each has a lease.
A resource is any name asked for: the umbrella's tools take a fourth, `build`, for a wide build, and nothing
in this project takes it.

- A lease is the operating system's lock (`flock`) on one file, `leases/RESOURCE.lock` in the store.
- `xs lease run RESOURCE --for WHAT -- COMMAND` takes the lock and then becomes the command: the lock is
  inherited, so the lease lasts exactly as long as that process. A process that dies holds nothing, and
  nothing ever has to judge whether a lease is stale. A place's lock file is not removed by hand. A run that
  had a free place's file open when it was removed takes the one made in its stead, so no two runs get the
  place; but an `xs` from before this rule keeps the removed one, and the holder of a held place keeps a
  lock no later run meets, whichever `xs` it has.
- `xs lease hold ... --minutes N` holds a lease across several commands; it ends by itself after N minutes,
  or with `xs lease release`.
- When another holds it, `run` exits with status 75 and one line naming the holder. With `--wait SECONDS`
  it queues instead; waiters are served first come, first served, and a run without `--wait` is refused
  while anyone waits.
- The emulator has a place for each of half the host's processors, rounded up (four on eight processors), so
  that many emulated controllers can run at once; each run takes a free place. The figure is for machines on
  the counted clock, which take one host thread each; its measurement is beside the rule in `lease.py`. A
  machine on the host's clock takes four threads, so it takes every place: `--sole`, or `--timed` when its
  cases assert a time.
  Machines in every place beside a full build cost time: each took about twice as long, and no result changed
  in the one sample taken. So the
  ten minutes the umbrella allows a targeted check are judged on a host with no full build beside it. The
  load average they leave can also refuse a `--timed` run that follows them, until it has fallen.
- Every `xs` on a host has to count the same places, so do not set `PYTHON_CPU_COUNT`, which Python takes
  for the processors. An `xs` from before this rule counts two, and nothing in the store tells it otherwise.
  Until every checkout has the rule:
  - its `--sole` and `--timed` hold places 1 and 2 only and are not alone when a newer `xs` has given out a
    third; only the load limit or a build that is not paused may still stop its timed run;
  - its `status` calls a free place 3 or 4 a leftover file and prints an `rm` for it. Do not run that: a
    newer run may have taken the place since, and a later run would then be given the same place;
  - while it waits, a newer run without `--wait` is refused even when place 3 or 4 is free;
  - on a host of one or two processors, which has one place, it can start a second machine, and a newer
    `--sole` or `--timed` is not alone beside that one.
- A run of the emulator, `build` or `kernel-build` is not started on a disk with too little room, so that a
  full disk stops a start and not a run. What each needs is `ROOM` in `lease.py` (5 GB for a machine, 8 GB for
  a build), with what the figures come from. The disks are those with `TMPDIR`, `/tmp`, the store and the
  build store. They are read when `run` is called and again when its turn comes, before the command starts;
  a refusal exits 75 at once, whatever `--wait` says, with one line that begins `not started:` and names the
  disk, what it has free and what is needed. Waiting does not make room: a caller that repeats a run on 75
  stops at that line. `unit` is never asked, nor is a command under a lease its caller holds. A disk that
  cannot be read is passed over, and said when `run` is called. What the check does not see: a disk that fills after the start,
  a timed run's wait for a quiet host included, and work started without a lease. `status` does not ask it.
- A timed run, one whose cases assert a time, takes the emulator with `--timed`. That is `--sole`, and then,
  holding every place, it starts only on a quiet host. First, no build that is not paused holds `build`, the
  wide builds' lease that the umbrella's `tools/wide` takes. A timed case failed beside a build capped at two
  jobs and passed alone (2026-12-25), so a job cap is not asked about: the build's holder watches the
  emulator's lease, stops its command while any holder there has `timed`, and then says so with
  `xs lease note build paused=1`. Before it resumes it takes the key out with `paused=` and then looks at the
  emulator's lease once more: a timed run that started on the note it has just removed is still there. Any value means
  paused. Services cannot see whether the command really stopped; and a `paused` whose process is gone is not
  believed, since nothing is left to keep the build stopped. Every holder of `build` has to do this, or each
  timed run beside it is refused. Second, the host's 1-minute load is under the limit: a figure for each
  processor (`LOAD_PER_PROCESSOR` in `lease.py`, 1.0, a first figure from one workstation and not a measured
  threshold) times the host's processors. How busy the disks are is not read: no figure for it is both cheap
  and the same on macOS and Linux.
  It waits `TIMED_WAIT_SECONDS` (120) at most, shown by `status` as waiting for a quiet host, then gives the
  emulator back and exits 75 with nothing run. The cost is the emulator held idle for up to that wait;
  waiting before taking it would let another machine start in between. Without `--timed` the load is never
  read. Under a holder's token a timed command goes through only when that holder is itself timed; inside
  any other lease it would be neither alone nor asked the load, and it is refused (exit 2).
- Exit 75 from a run always means not run. Its last line on standard error and the journal's `lease refused`
  entry say why: `reason` is `held` (with `held_by` and `waiting`), `disk` (with `free` and
  `needed`, in bytes), `load` (with `load` and `limit`) or `build` (with `held_by`). A refusal for the
  disk is 75 even where that disk is so full that neither its entry nor its line can be written. A timed run that starts has the reading it started on as `load` in its
  `lease taken` entry. A load that cannot be read ends the run as a failure (exit 2), nothing run.
  The gate cannot see load that arrives after the start.
- A command started under a lease finds a token in its environment (`XS_LEASE_<RESOURCE>`), so it can start
  further commands under the same lease.
- `xs lease note RESOURCE KEY=VALUE...` changes the notes of the lease the command runs under, the ones
  `status` shows with the holder; `KEY=` takes a key out. Only a command carrying that lease's token does
  it (exit 2 otherwise), and a hold gives its caller none. Note changes are made one at a time, and a note
  holds 65536 bytes at most. The journal has a `lease note` entry.
- `xs lease load --json` prints the load a timed run would read now and the limit it starts under, as
  `{"load": x, "limit": y, "processors": n, "wait": s}`; `wait` is the longest a timed run holds the emulator
  before it starts or gives it back (`TIMED_WAIT_SECONDS`). It takes no lease, reads no store and exits 0,
  or 2 with nothing on standard output when the load cannot be read. A
  runner writes the load into its result at a run's start and end and adds `wait` to how long it waits for
  a machine, so the limit and the bound are stated only here.
- `xs lease status [RESOURCE]` prints one line for each place, each of the emulator's slots on its own, saying
  its holder or `free`, then who waits. With a resource named its exit status is 0 when a run now would be
  given a place and 75 when it would be refused one: every place held, or anyone waiting, since a waiter is ahead
  of a newcomer. A command that carries the holder's token goes through all the same; the status is a
  newcomer's. Listing every resource always exits 0, and `--json` keeps its shape.
- A lock nobody holds is free whatever its file still says, so status never calls a lease stale and never
  changes or removes a lock file (a dead waiter's ticket is removed by whoever finds it, status included).
  Two things it does say: a holder whose process is gone while something it started keeps the lock, with the
  `lsof` line that names the process; and a lock file that is no place of the resource (a slot from when it
  had more), which is no lease and is left for a person to remove.

The commands that change or run something on the controller take the `unit` lease themselves: `xs load`,
`xs deck`, `xs bootloader install/restore/arm/restart`, `xs kernel install/restore`, `xs flashroot
install/update/restore` and `xs bootenv write`. Reading the controller takes no lease: the read-only `plan` of each
writer, `xs bootloader capture`, `xs load --plan`, `xs unit` and `xs bootenv show` run without one.

A lease keeps cooperating sessions apart. The holder's name is an environment variable anyone can set, so it
is not a security boundary.

## Packaging

`src/zlktr_services/image/package.py`; the contract is [packaging.md](packaging.md#payloads).

`xs package SPEC --loader BUILD --out DIR` turns built files into the one file the boot loader starts, a
FIT.

**The spec** is a small TOML file: a profile, a target (hardware or emulator), the kernel release, a
provenance note, and the inputs, each by path and SHA-256. The inputs are the kernel (an ARM zImage), its
device tree, its `System.map`, and an initramfs when the image starts from one. An input whose bytes differ
from its SHA-256 is refused.

**The command line** has one home: the input tree's `/chosen/bootargs`. `xs` judges no image by it: it
refuses a line only when it is not literal words or already carries the identity or source `xs` adds
(`src/zlktr_services/image/words.py`), and reads `emu` and the stock word from it. The spec's profile is a
label it records. A FIT holds an initramfs when the spec gives one; a release that boots from flash has none,
for a loader whose contract boots that.

**The loader build** is named by its directory, usually a published build in the loader store. Its
`contract.json` (`src/zlktr_services/image/loader.py`), checked against the build's manifest, says
everything the loader decides: where the FIT is loaded, where each part goes and how large it may be,
the room for the unpacked kernel, the FIT configuration it starts, and whether it boots a FIT without an
initramfs. The build's own `mkimage` and `dtc` make the FIT, each checked against the manifest.

**The FIT** is made twice and compared byte for byte, so packaging is reproducible. The image's identity is
12 hex digits of a SHA-256 over the profile, target, release, command line and input hashes. Packaging
adds it to the command line in a copy of the device tree as `zlktr.image=`. The finished FIT is checked
again by the same admission code that checks any image (`src/zlktr_services/image/payload.py`): the
SHA-256 of each part, the zImage, the device tree, the command line. The manifest beside it records the
inputs, the tools' hashes, the loader build and its contract's hash.

## The catalog and selection

`src/zlktr_services/catalog.py`.

The catalog is `catalog.json` in the store: for each image its length, SHA-256, what inspection found it
to be (target, profile, image identity), the SHA-256 of its package's manifest, when it was added, by whom,
where it came from and the checks it is recorded to have passed; and which image is selected for the one
name the boot loader asks for, `xdj/boot.itb`.

- `xs image add NAME FILE|DIR` takes a boot file, a package directory or its manifest, and only what the
  admission code passes, whichever form it is given. The bytes inspected are the bytes stored, read-only, in
  `images/NAME/boot.img`; a package's manifest is kept beside them. No recorded check is asked for.
- `xs select NAME` refuses an image whose file is not the one that was added. `xs select --clear` serves
  nothing, so the loader's fetch fails and it boots from its NAND slots.
- Whatever takes an image out again (`xs select`, the TFTP server, `xs export-tftp`, `xs load NAME`) is
  given its bytes by the catalog in one read, checked against the entry and inspected again, and uses
  those bytes.
- A change holds the catalog's lock alone and a read of an image shares it; an image's directory is made
  whole and renamed into place before the catalog names it, and the catalog is written by rename. Two
  commands at once lose nothing, and a reader has the catalog and the file of one moment. `xs select` does
  not take the `unit` lease.

The details: [what the catalog admits and gives out](packaging.md#what-the-catalog-admits-and-gives-out).

## The TFTP server and its journal

`src/zlktr_services/delivery/tftp/server.py`.

`xs serve` answers read requests on UDP port 69. It serves exactly one name, `xdj/boot.itb`, and gives the
image currently selected for it, reading the catalog at every request, so a new selection takes effect
with no restart. Anything else gets a TFTP error. The protocol is RFC 1350 read requests in octet mode,
with the options a client asks for answered by an OACK: the block size (RFC 2348; the loader asks for 1468,
one Ethernet frame), the window size (RFC 7440: that many blocks before an acknowledgement, a gap answered by
sending again from the block after the last acknowledged) and the transfer size (RFC 2349). A client that asks for
none gets 512-byte blocks, one at a time. Each transfer runs in its own thread on its own port, and a window is
sent again after a second with no progress, up to eight times in a row.
At every request the catalog reads the selected file once, checks it against its entry and inspects it;
the server sends those bytes from memory, so nothing done to the store while a transfer runs changes what it
sends. A file that is not the one that was added, or does not pass inspection, is answered with a TFTP
access violation, which the boot loader does not retry: it goes on to its NAND slots.

Every transfer is written to the journal as a `tftp transfer` entry: the name, whether it passed, the
bytes and their SHA-256, the blocks and how many were sent again, or why it was refused. The client's address is never written. When this
checkout's code changes, the server restarts itself as the same process once the files have stayed the same for 5 s,
nothing is being sent and only if the new code imports and takes the server's arguments; that keeps macOS's local network permission
([network.md](network.md#macos-local-network-permission)). So the checkout it runs from can be fast-forwarded and
synced under it, and it then runs the new code; nobody has to stop or start it. It ends only if the new code
imports and then refuses to serve; its last line says why.

`xs export-tftp DIR` writes the selected image under the same name, with a manifest, for an emulated
controller's TFTP.

## Kexec loads

`src/zlktr_services/delivery/kexec.py`; the steps are in [packaging.md](packaging.md).

`xs load NAME` starts an image on the running controller now. `xs load NAME --plan` makes the same checks
and changes nothing.

1. The image is admitted (the same FIT checks as packaging). Its target must be the running controller's
   (hardware or emulator), the running kernel must have kexec with nothing loaded, and `/tmp` must be RAM
   with room for the image.
2. Without the supervisor (the recovery image) the runtime must be clean: no mounted storage (a device under
   it) but read-only UBI volumes, and no deck program. Under the supervisor its own restart lets everything go.
3. The kernel, device tree, command line and initramfs (when there is one) go into the controller's RAM,
   each checked by hash, and `kexec -l` loads them. The tree carries the unit's Ethernet address in
   `local-mac-address` at the node its `ethernet0` alias names, as the loader writes it at every start.
4. The new kernel's command line is the image's own plus `zlktr.source=kexec`. Nothing of the running
   command line carries over.
5. Under the supervisor, `xs` asks PID 1 to restart (SIGTERM): the supervisor stops the program and every
   service, syncs, lets the sticks and the flash root's `config` and `data` go, and restarts into the loaded
   kernel by kexec. Without it, `kexec -e` starts it. `xs` then waits up to 180 seconds for the controller to answer by name with a new
   boot id, the image's identity and the kexec source word.

`xs deck FILE` is lighter: on a development image, it copies a deck program into the controller's RAM and
asks the running program to stop; the supervisor starts the new one (`src/zlktr_services/delivery/program.py`).

## The NAND writers

The controller's flash holds the boot partition (two loader copies and their FCB control blocks), the
environment partition, two kernel slots (`kernel_a`, `kernel_b`) and the flash root (`ubi`). Each has a
writer. What they share:

- **From recovery.** The loader, slot and flash-root writers run only when the controller runs a recovery
  image: its kernel attaches nothing at boot, and its root carries the tools (a bounded block writer,
  `mtd-block-write`, and mtd-utils).
- **Partitions by label.** A writer finds what it writes by name in the running kernel's table
  (`/proc/mtd`), and where each partition starts from the running kernel's own device tree
  (`/sys/firmware/fdt`), never by a fixed number or address (`src/zlktr_services/delivery/device.py`).
- **Geometry from the package.** A loader or slot package names the loader build it was made with. `xs`
  reads that build's contract from the loader store and takes the page and erase sizes, the partitions'
  sizes and the boot partition's layout from it; it keeps no NAND layout of its own. The package's
  partition must be where the running kernel has it.
- **Saved first, read back after.** Each writer saves or captures what is there before anything changes,
  and reads back what it wrote. The loader and slot writers write one erase block at a time with the
  bounded writer, read each block back raw, and at the end compare the whole partition, and the regions they
  must not change, with what they expect; an interrupted write resumes from the same package. The flash
  root is formatted and filled through UBI, and read back through UBI. The environment is one block, erased,
  written and read back.
- **The `unit` lease** is taken by the command.

| Writer | Source | Its own checks, in short |
|---|---|---|
| Loader copy: `xs bootloader` | `src/zlktr_services/delivery/bootloader.py`, `image/bootloader.py` | Copy 1 is written while every FCB points at copy 2, so the boot ROM always has a whole copy to start; the other copy must read through ECC first; this copy must read back through ECC before any FCB changes; the loader must fetch the boot file `xs` serves; the recovery tools must match the hashes the package was qualified with |
| Kernel slot: `xs kernel` | `src/zlktr_services/delivery/slot.py` | Only the named slot is written; the slot must match the package outside its blocks; a FIT's own device tree must agree with the running table about the slot and every partition the new image attaches |
| Flash root: `xs flashroot` | `src/zlktr_services/delivery/flashroot.py` | The layout comes from the system volume's manifest and must match the running table; nothing may be attached to the partition; install takes only a chip not laid out, update only a laid-out one, which keeps config and data and proves it; the image must read back through UBI; a restore takes only a save an install, update or restore recorded, or a whole-NAND snapshot whose data matches its record; a partition written back leaves its pages of 0xFF erased |
| Environment: `xs bootenv write` | `src/zlktr_services/delivery/bootenv.py` | A new block may not drop or change the eight variables a wipe loses (among them the unit's identity); it runs on the factory system or a recovery image, and needs their `flash_erase` |

The step-by-step contracts are in [packaging.md](packaging.md#loader-copies),
[packaging.md](packaging.md#kernel-slots), [packaging.md](packaging.md#the-flash-root) and
[boot-settings.md](boot-settings.md#the-environment-partition).

## Tests

`uv run pytest -q` runs the unit tests in `tests/unit/`. They use stand-in controllers that answer the
commands `xs` sends, and touch no controller or emulator. Among them is the writers' cut matrix: every step of
both loader copies' packages and every block of a slot install and restore, each stopped five ways (before the
erase, torn, erased, after the first page, before the last page). The writer must find the partition where the
cut left it, the same package must finish it, and every interrupted boot partition must still give the boot
ROM a whole loader copy.

For ordinary runs the loader and slot stand-ins divide byte counts by 32, preserving page and
block counts, placement relative to other blocks and the ratio of data to spare bytes. The UBI
tests keep board-sized pages and erase blocks in a short partition with a nonzero offset. The
loader contract tests always use board dimensions. Run `XS_TEST_FULL_NAND=1 uv run pytest -q`
to exercise all cases at board size when checking geometry, offsets or size limits. Neither
mode reads captured flash. Each checkout has its own temporary root. Pytest removes passing
cases and keeps failed cases for one run. Use `--durations=10` to identify slow cases.

`tests/emulator/` holds small programs that run the real delivery code against an emulated controller:

- `kexec_run.py` starts a machine itself (it takes the emulator lease through the emulation project's
  launcher), on a utility kernel and root, and loads the recovery images it is given in turn: the utility to
  recovery handoff, then recovery to recovery. Each must come back by name with a new boot id and a clean
  runtime.
- `bootloader.py` and `slot.py` run in the boot loader project's suites, which start the emulator from its
  boot ROM and keep one cut-and-resume per package kind.
- `flashroot.py` runs against a machine started on a recovery image with a copy of a NAND chip.
- `flashroot_run.py` starts its machines itself, on a copy of a laid-out chip: an update cut half way through the
  volume's write, once with the controller still answering and once with it gone, each undone by `xs flashroot
  restore` and every volume compared with what it held before.

## What is proven, and what is not

[plan.md](plan.md) lists what works. In short, from this tree's records:

- Network boot, the catalog and selection, packaging and kexec loads are listed there as working.
- Both loader copies on the controller are the modern loader; the boot loader project holds the install
  record.
- The loader, slot and flash-root writers pass on the emulator; for the loader and slot writers that
  includes power cuts and write failures partway through.
- The flash root has been laid out on a real controller (an install, 2026-12-05); an update has run on the
  emulator only ([packaging.md](packaging.md#the-flash-root)).
  This tree does not record a kernel-slot write on a real controller; the boot loader project's records
  would hold one.
- A release image booting its root from the laid-out flash has run on the emulator
  ([packaging.md](packaging.md#the-flash-root)); it has not been shown on a real controller here.
