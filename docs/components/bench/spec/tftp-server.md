# Relay TFTP service

## Purpose

Serve pinned boot artifacts from the relay and verify their contents after a real
network transfer. The service is independent of the controller's boot selection.
The [boot rehearsal](boot-rehearsal.md) owns the environment plan and its failure
cases; the [utility image](utility-image.md) owns the RAM root and SSH checks.
Measured transfers, input hashes and the reviewed startup-script evidence are
in the [readiness record](../reference/tftp-readiness-2026-11-14.json); the publications
are recorded in [tftp-publication-2026-11-15.json](../reference/tftp-publication-2026-11-15.json) and, for what
the unit boots now, [standing-selection-2026-11-15.json](../reference/standing-selection-2026-11-15.json).

## Interfaces

Source lives in [tools/relay-tftp/](../../../../tools/relay-tftp/).
`dnsmasq.conf` is a template: it defines the interface, service account and TFTP root,
and `prepare.py` fills in the relay's two addresses from the
[bench hosts](README.md#bench-hosts).
`xdj-tftp.init` is a separate OpenWrt procd service. It starts on relay boot and
restarts on process failure. It does not use the router's dnsmasq UCI service.

`prepare.py` validates the captured stock image and always publishes it. Of ours it
publishes what it is given, at least one of two sets. `--slot` is the
[slot image](../../kernel/spec/README.md#the-slot-image) U-Boot would be given for our
kernel; it is refused unless its checksums hold and it fits what the stock environment
reads of a slot. `--kernel-dir` with `--initrd` is the utility set, four separately named
files (utility zImage, hardware DT, emulator DT, utility initramfs); it requires built-in
Etnaviv in the kernel configuration and records the enabled Vivante device-tree nodes. Names contain twelve SHA256 hex digits; the manifest and `SHA256SUMS`
retain the full hashes and lengths.

Every input except the stock capture must be an artifact the
[build manifest](../../build/spec/README.md#the-build-manifest) names with exactly those
bytes; a file outside `build/`, one the manifest does not list, or one rebuilt since is
refused. The publication's manifest records the build under `build` (its `source`, the
kernel compiler, the build manifest's SHA256) and, under `prepared_at`, the checkout the
preparation ran in.
The utility parts are **not a U-Boot boot bundle**. The emulator DT is never a
hardware boot input.

From the repository root, after building the test kernel and utility root:

```sh
. ./.env
uv run python tools/relay-tftp/prepare.py \
  --stock unit/bench/boot-rehearsal/capture-final \
  --kernel-dir build/kernel/test \
  --initrd build/rootfs/utility/initramfs.cpio.gz \
  --slot build/slot/release/slot.img \
  --out build/tftp-server/deploy-01
tar -C build/tftp-server/deploy-01 -cf - . | \
  ssh "$BENCH_RELAY_SSH" 'umask 077; mkdir /tmp/xdj-tftp-stage && tar -xf - -C /tmp/xdj-tftp-stage'
ssh "$BENCH_RELAY_SSH" 'sudo -n sh /tmp/xdj-tftp-stage/install.sh /tmp/xdj-tftp-stage'
```

Use fresh preparation, staging and check directories. Before installation,
review the prepared config, manifest and `install.sh`. The installer checks the
file hashes and dnsmasq syntax. It refuses different pre-existing service files
or different contents at an already published filename. It installs only its
own service/configuration and versioned artifacts. Existing DNS, DHCP, firewall
and interface configuration are outside its scope.

The relay's `/etc/sysupgrade.conf` lists the service's configuration, init script, its
two `rc.d` links and `/srv/xdj-tftp`, so a firmware upgrade of the router that keeps
settings keeps the service and what it publishes; a factory reset does not. The list is
edited on the relay by hand: `install.sh` does not write it.

Check the service with `sudo -n ubus call service list '{"name":"xdj-tftp"}'`,
`sudo -n netstat -ulnp` and `sudo -n logread -e dnsmasq` on the relay.
Stop and disable it with `sudo -n /etc/init.d/xdj-tftp stop` and
`sudo -n /etc/init.d/xdj-tftp disable`; the files remain available for inspection.

### Deploying

`deploy.py` compares a prepared directory with what the relay holds and, only with
`--publish`, puts it there. It never contacts the unit.

```sh
uv run tools/relay-tftp/deploy.py --prepared build/tftp-server/deploy-01
uv run tools/relay-tftp/deploy.py --prepared build/tftp-server/deploy-01 --publish --out .tmp/tftp-server/deploy-01
```

Without `--publish` it reads the relay (the hash of every served file, of the service's two
files, and the service's process) and prints, per file, `add` or `same`. With `--publish`
it then stages the directory in a fresh directory in the relay's RAM, runs `install.sh`,
reads the relay again to confirm every prepared file is there with its hash, and runs the
transfer check below without `--controller`. `deploy.json` under `--out` records what was
added, the service's process before and after, and the check's result.

It refuses, before changing anything, when the prepared directory fails its own
`SHA256SUMS`, when a served name is on the relay with other contents, when either service
file on the relay differs from the prepared one, or when the service is not running.
Changing the service's own files is not something a publication does. A change on the
relay is made with the owner's agreement; reading it is not restricted.

### The unit's selection

A unit with the [standing selection](boot-rehearsal.md#the-standing-selection) asks for one
fixed name, `xdj/boot.img`. Publications stay as they are: files named by hash, added and
never changed. `deploy.py --select` makes `xdj/boot.img` a hard link to the slot image of a
publication already on the relay and writes `xdj/boot.json` beside it (the manifest, the
file, its hash and length); each is put in place by rename, so a reader gets the old file or
the new one. It then reads the name back and fetches it over TFTP. Publishing and selecting
are separate steps, each agreed with the owner; rolling back is selecting the earlier
publication. `--select` is given the publication's `deploy.json` (`--published`) and refuses unless that
publish passed its transfer check; `--select-without-transfer-check` overrides, by name. A transfer's limit
follows the file's size at 15 kB a second, half the slowest rate seen to the bench host (about 29 kB a second
on 2026-11-15, when a 90-second limit failed a good publication), and is never under 90 seconds. `select.json` under `--out` records what was selected and what was there before.

A slot image is published only after that exact file has passed, on the emulator against
a unit's stock boot capture: `images/slot/slotimg.py` (its checksums, and that it fits what
the stock environment reads), the release chain check
(`tests/e2e/emulator/chain_release.py`) from banks A and B, and
`tests/e2e/stock_boot/rehearse_nand.py --slot-image` on every case. The
[publication record](../reference/tftp-publication-2026-11-15.json) holds the counts under
`gate_before_publication`. The session that merges runs it; `deploy.py` does not.

A publication adds files and removes none. The checks and rehearsals of other components
name files by the path in a prepared manifest (the stock kernel, the slot image), so
removing an old publication, when there is a way to, must leave the files they name.

## Behaviour

Dnsmasq serves read-only TFTP on two addresses of the relay's bridge. `BENCH_RELAY_ADDRESS`
is the relay's DHCP lease on the home network, which the bench computer uses.
`BENCH_TFTP_ADDRESS` is a fixed address in a private bench subnet, defined on the relay
as the static interface `bench` on its bridge; a boot loader is given this one, with
`BENCH_TFTP_CLIENT` as its own address. The relay's vendor firmware releases the DHCP
lease whenever a port's link comes up, the unit's included, so the leased address is
not there when a boot loader starts its network; the fixed one is
([findings](../notes/relay-address-release-2026-11-15.md)). DNS is disabled,
no DHCP range is supplied, and no router advertisement is enabled. It drops to
the existing `dnsmasq` account. Secure TFTP mode requires served files to belong
to that account. Block-size negotiation is disabled for a consistent 512-byte
transfer with the vendor bootloader; at most four transfers run concurrently.
Logs go through procd to the router's RAM log.
These settings follow the [dnsmasq manual](https://dnsmasq.org/docs/dnsmasq-man.html).

The boot filename must be the exact path in the prepared manifest. There is no
mutable `latest` alias. Publishing an image does not change `bootcmd`, write a
controller partition, or reboot either machine. The service answers any client that
reaches one of its two addresses; it keeps no list of clients. An emulated machine's
requests reach it from the bench computer's address, not from the address a unit has.

## How it is checked

```sh
uv run python tests/e2e/relay_tftp/check.py \
  --manifest build/tftp-server/deploy-01/root/xdj/manifest-*.json \
  --out .tmp/tftp-server/check-01 [--controller] [--boot-utility]
```

The server and the controller come from the [bench hosts](README.md#bench-hosts).
The trusted manifest is local. The check fetches every file of the manifest from the real
server with curl and compares full hashes and lengths. Nothing connects to the unit unless
`--controller` is given. With it, on the controller, it
confirms `/dev/shm` is tmpfs, fetches each image a unit would load (stock kernel, utility
kernel, slot image, whichever the manifest holds) separately into a fresh RAM
directory with BusyBox TFTP, returns the bytes over SSH for hashing, and removes
its temporary file. It compares the boot selection before and after. It puts a
temporary file in the unit's RAM, so it is run with the owner's agreement. The
controller need not have `sha256sum` installed.

`--boot-utility`, for a publication that holds the utility set, runs the seven utility SSH checks on the downloaded kernel,
emulator DT and initramfs. QEMU starts Linux directly and supplies virtio
networking. `--qemu` selects the executable; `--identity` selects the utility
client's private key on the host. The key is never sent to the relay or guest.
Each transfer is bounded by 90 seconds; the utility check by 180 seconds.
`result.json` records hashes, lengths, durations, boot selection and the nested
utility result, including failures.

## Decisions

- **The checks use the relay's server; there is no local one.** The owner, 2026-11-15:
  "right now, e2e means it uses the tftp server, local isn't a requirement." A run in
  which an emulated boot loader fetches over TFTP therefore needs `.env` and the relay
  up, and is kept apart from the plain emulator check and the merge gates, which need
  neither.
- **The preparation is given each build artifact as an argument** and names none itself
  (only the build manifest has a default path), so the layout of `build/` can change
  without it. The kernel's side says before it renames
  anything under `build/kernel/<variant>/`, a device tree, or `devices()` in
  `kernel/dts/drivers.py`, which the preparation reads.
- **No pointer to the newest publication on the server.** Which publication a commit of
  the repository means is recorded in the repository, as a publication record. The one
  mutable name, `xdj/boot.img`, is the unit's selection, not the newest publication (the
  owner, 2026-11-15: TFTP boot is to be the unit's standing selection).

## Gaps

- **Seen, not studied:** the fixed address through the unit's link-up. The unit's U-Boot fetched over it at three
  power-ons on 2026-11-15; the relay's handling of the lease at those moments was not watched.
- **To measure:** why a transfer to the bench computer runs at about 60 to 80 kB a second
  (3.9 MB in 50 s, 4.4 MB in 71 s on 2026-11-15) against the check's 90-second limit per
  file: the 512-byte blocks, the bench computer's wireless link, or the relay.
- **Missing:** an explicit way to change the service's own files; removal of old
  publications (`bench.tftp-deploy`).
- **Not enforced:** the checks a slot image passes before it is published. They are run
  by hand and recorded; `deploy.py --publish` does not ask for their result
  (`bench.tftp-deploy`).
- **Not built:** a boot rehearsal that takes the staged filename from a prepared manifest.
  Agreed with the kernel's side on 2026-11-15: a rehearsal that stands for what a unit
  will be given names the manifest and is then refused `--filename`; the plain rehearsal
  keeps needing neither `.env` nor a prepared directory. Today
  [the rehearsal](boot-rehearsal.md#rehearse) is given the filename by hand
  (`bench.tftp-deploy`).
- **Undecided:** tagging and releasing `main`. There is no remote and no CI, so it would
  be a step at merge time: tag, build, publish, and record the publication in the tree.
  Proposed to the owner on 2026-11-15, who called such automation welcome and "not super
  important"; left until a publication has been booted (`bench.tftp-deploy`).
- **Not checked:** that an input was built from the commit the build manifest's `source`
  names. The manifest gives each artifact the
  [state](../../build/spec/README.md#the-steps-and-their-stamps) of the build that left it;
  the preparation does not read it yet, so it takes a stale or unrecorded artifact
  (`build.stamps`).
- **Unverified:** a slot image fetched and started by U-Boot over TFTP on the emulator (`emulator.fec`). On the
  unit it is done: the standing selection's boot of 2026-11-15.
- **Unverified:** that the service survives a firmware upgrade of the relay. The keep
  list names its files (`sysupgrade -l` shows them); no upgrade has been run.
- **Unverified on the emulator:** U-Boot's FEC/RTL8309 path fetching from this service: the launcher attaches its
  network backend to virtio, which stock U-Boot does not drive (`emulator.fec`). On the unit it fetches.
- **Done on the unit:** the utility's appended hardware DT, initramfs placement and captured-U-Boot handoff
  ([standing-selection-2026-11-15.json](../reference/standing-selection-2026-11-15.json)).
- **Unverified:** physical reset-to-stock recovery after an interrupted or
  failed nonredundant environment write (`bench.stock-tftp`, `bench.recovery`).
  The [NAND fault rehearsals](../../emulator/notes/nand-plan.md#the-boot-rehearsals-nand-cases-on-the-models)
  demonstrate that an erase failure can be reported as a successful save.
  Defaults also omit the flag that prevents stock settings/GUI initialization
  ([board reference](../../../boards/xdj-xz/boot-and-storage.md#text-configuration-and-supported-environment-tools),
  `bench.stock-defaults`).
- **Unverified:** physical Etnaviv binding and a 3D workload. Built-in driver
  coverage and enabled hardware nodes are static checks, not rendering proof
  (`bench.utility-gpu`, `emulator.gpu3d`).
