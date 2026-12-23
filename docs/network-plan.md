# Network: no device known to the router

The development plan for how the controller, the Services host and the desktop find each
other. [network.md](network.md) is the contract as built; this page is the open work, and is
deleted when its steps are done and their results are in the contracts.

## Objective

Every service finds and reaches the others by a standard method that needs nothing set on
the router beyond an ordinary DHCP server: the router holds no reservation, no boot entry,
no tag and no name for any device of ours. The Services host may change port, interface or
address at any time, and a second network with a different router works unchanged.

| Path | Standard method | Done when |
|---|---|---|
| The loader finds its boot server | proxyDHCP: the Services host answers the loader's DHCP discovery with the boot server, beside the router's lease | a unit on a router with no entry of ours fetches the selected image |
| Services finds the controller | mDNS: every image announces its own `.local` name and its SSH service | `xs unit status` works with the router's DNS serving no client names |
| A trial image reaches a running controller | kexec over SSH, from every image kind including release | `xs load` runs from the image on the flash |
| Deck and desktop | mDNS and DNS-SD, as built ([core's discovery](../../zlktr-core/docs/spec/discovery.md)) | the desktop follows the host's active interface |

## Findings (2026-12-21)

What failed, and why it was silent:

- The loader takes its TFTP server from one field of the router's DHCP answer and has no other
  way to learn it. The router therefore carried a boot entry with the host's address, and a
  reservation to keep the host at that address. The reservation named one interface; the host
  moved to another port, took an ordinary lease, and the boot entry pointed at nobody. A
  selected image was not fetched, the loader went on to its flash slots, and nothing reported it.
- A boot entry that names the server instead of its address does not resolve: the router's
  dnsmasq (2.92) resolves a boot server's name from fixed host entries only, never from a lease
  (`No IPv4 address found for <name>`). A name is no way round a fixed entry.
- The `xs serve` that was running had been started with `XS_STORE` unset. Since the store
  became a required variable it could neither find the selection nor write the journal: it
  bound its port, answered every request for the selected image with an access violation, and
  recorded nothing. The loader does not retry that answer. Fixed: a server with no store is
  refused at its start, and a started one says which image it serves and from which store.
- The release kernel on the flash has no kexec, so `xs load` is refused from the image a unit
  normally runs, and the network boot was the only way to start a trial image.

What depends on the router today:

| Dependency | Where |
|---|---|
| Boot server from the DHCP answer's next-server field | the loader on the unit (build 97c90f7b-ab). The loader in source takes the proxyDHCP answer (xz-uboot `board/pioneerdj/xdj_xz/boot.c`), and `network.md` asks nothing of the router for it |
| The controller's name asked of the default gateway's DNS | `src/zlktr_services/unit.py`: `route -n get default`, then `dig @gateway`; a VPN's default route asks the wrong machine, and a router that names no DHCP clients answers nothing |
| The desktop's interface kept by name | zlktr-desktop's settings: a change of port is not followed |

What does not: the deck and the desktop find each other by mDNS and DNS-SD on the link, and
speak the project's own 9P over TCP to the port the service record gives; no address is kept.
No file system is mounted over the network anywhere, and nothing uses a kernel 9P client.
The TFTP server listens on every address of its host.

The networks themselves are plain: one flat LAN, no VLAN in use, the relay a bridge with its
DHCP server off. The host's network services had name servers typed in by hand; those go back
to the ones DHCP gives.

## Steps

In order; each is whole when its "done when" holds and the contract page says so.

| # | Step | Component | Done when |
|---|---|---|---|
| 1 | The loader accepts a boot server from a proxyDHCP answer; `xs serve` gives that answer to a loader of ours and to nothing else | xz-uboot, Services | the emulator's network boot passes with no boot server in the DHCP lease; then on the unit with the router's boot entry deleted. One loader write |
| 2 | Every image announces `<name>.local` and `_ssh._tcp` from the supervisor; `xs` resolves the controller by mDNS | zlktr-xz, Services | `xs unit status` passes on utility, recovery and release images with no router name |
| 3 | kexec in the release kernel | xz-linux | `xs load --plan` reports ready from the flash image. One kernel-slot write |
| 4 | The desktop follows the active interface | zlktr-desktop | pairing survives the host changing port |
| 5 | `xs serve` cannot refuse in silence. Built: no start without the store. Open: `xs select` asks the running server for the image and reports what it got | Services | `xs select` against a stopped server, or one serving another store, says the image will not be fetched |
| 6 | The router and relay hold no entry for any device of ours | the networks | the boot entry, the controller's tag and the relay's reservation and names are gone; step 9 passes |
| 7 | The host's network services take their name servers from DHCP | the host | `scutil --dns` shows the router's, on every service |
| 8 | `network.md`, `boot-settings.md`, `packaging.md` and the loader's delivery page restated: no router configuration | Services, xz-uboot | the pages say what steps 1 to 3 built |
| 9 | Restart the router, the relay, the host's lease and the unit; then: the selected image fetched, the controller found by mDNS, deck and desktop paired across the relay | all | each observed once and recorded in the owning status page |

## Flash writes this plan makes

Two, each announced before it is made, each after its emulator suite passes on the same bytes:

- **The loader**, both copies (step 1). The loader's whole configuration is reviewed first, so
  that nothing historical or trivially wrong is left to force another write: the review's
  findings join this build or are recorded as declined.
- **A kernel slot**, the release kernel with kexec (step 3).

## The one loader build

From the review of the loader's configuration (build 97c90f7b-ab, whose source is what the
unit runs). Each row is settled in the build that is written, or recorded as declined.

| Item | What the review found | For this build |
|---|---|---|
| proxyDHCP | upstream's option needs no code and works with the boot command as it is; with it on, the lease's own next-server is no longer read. The loader accepts, between its discovery and the router's acknowledgement, a BOOTP reply from port 67 with its transaction id, its hardware address, a zero client address and the server in the next-server field | on; `xs serve` answers the discovery and the request |
| Which loaders `xs serve` answers | the loader's vendor class is U-Boot's default, which any U-Boot sends | a class of ours, set in the boot command, and the only one answered |
| The emulator's network boot | QEMU's DHCP gives the server only in the lease, which the option ignores: every emulator network case fails until the emulated network has a proxy answer | the emulator's suites get one; nothing falls back to the lease |
| The build's contract | checks the boot command and network values exactly | carries the option, its delay and the class, so a mismatch is refused |
| Display start | the backlight is lit one frame after the signal starts, and its enable rises with its dimming input, with no delay between; these values are compiled into the loader | settled from a measurement on the unit before the build ([the white frame](#the-white-frame-at-boot)) |
| The kernel's board tree | the loader carries a copy and refuses a build when they differ | imported again at the kernel revision that goes to the slot |
| Recovery | both copies read kernel_a first, so recovery is reached only over the network or when kernel_a fails | the second copy reads kernel_b first, so the existing restart into the second copy is the way into recovery |
| Console commands | fuse programming, and several unused loaders and commands, are built in | fuse programming off; the unused ones removed |
| Limits and constants | a 16 MiB bound on the kernel image; a fixed 60 s watchdog at the jump; a 1 s countdown; the unit's slot order is a build variant, not the default | the bound raised; the watchdog's margin checked against a flash root's attach; the unit's order the default |
| Names and comments | "development" in the version and banner; comments and docs that speak of the stock loader, `xdj/boot.img`, and timeouts the code no longer has | restated in the same change |

### Where the loader build stands (2026-12-21)

On xz-uboot `main` (landed from `topic/network-discovery`), not written to the unit:

| Row | State |
|---|---|
| proxyDHCP, the vendor class, the contract | done. The loader bound its lease and fetched from the boot host's answer (`auto-tftp-first`); with a lease, a bootable FIT on the network's own file server and no boot host it said `serverip not set` 0.1 s after the lease and read the slots (`auto-server-missing`) |
| The emulator's network boot | done on xz-emu `topic/network-discovery`: a boot host on the network `--tftp` gives, `--no-boot-host` for a network without one. The loader's run file still names the emulator's last tag; it takes the next tag |
| Console commands | done: fuse programming and twenty unused commands are out |
| Limits | the 16 MiB bound (`CONFIG_SYS_BOOTM_LEN`) is on the kernel image inside the FIT, which is a self-unpacking zImage of 2.1 to 3.6 MB in the current kernel's three variants (store key b7f6960f): kept, with more than four times the largest. The room the kernel unpacks into is the contract's own region, checked at packaging. The watchdog's 60 s and the unit's slot order are settled with recovery's slot order |
| The board tree | done: imported again from the kernel at the revision the slot kernel is built from. Only a comment differed; the loader's tree is the same bytes |
| Recovery's slot order | done: one build holds both orders and picks by its entry. A plain start (the first copy, or the ROM's own fallback from a first copy it could not read) reads kernel_a, then kernel_b. A restart that named the second copy reads kernel_b, then kernel_a. The `--slot-order` build variant and its `-ab` build id are gone. On the emulator: with a kernel in both slots the named second copy booted kernel_b and did not read kernel_a (`auto-slot-recovery`); the first copy with nothing served read A, then B, and stopped (`primary-stop`); the release booted from kernel_a (`release-slot-a`) |
| The watchdog | kept at 60 s: the release from kernel_a reached its flash root 6.0 s after power-on on the emulator (`release-slot-a`). Not measured on the unit under this build |
| Names | done: the version is `2026.10-xdj-xz` and the board line `Pioneer DJ XDJ-XZ`; the comments that spoke of a stock loader's file are restated |
| Full suites | done on loader build fa124c35 (xz-uboot `topic/network-discovery`, published to the loader store): diagnostic, utility, recovery and release passed in full on the emulator. The rollout rehearsal starts from the published build the unit holds, installs this one into copy 2 and then copy 1, writes recovery, the system volume and the release, boots the release from kernel_a warm and from power-on, and restores every write. Not run on the unit |
| Display start | open: waits for what a cold start shows, white before the magenta or between the magenta and the deck's picture |

The whole recovery suite, and the other images' suites, are run on the build that is written.

### The white frame at boot

Open. The loader's display code has not changed since 2026-12-06, so a white frame that began
later is the kernel's takeover or the program's first mode set; the loader's own start (the
backlight one frame after the signal, enable with dimming) remains a candidate for a white
flash at power-on. Closed by: where in the boot the white appears, read on the unit against
the boot stages and the kernel's log.

## Until step 1 is on the unit

The router holds no boot entry and no reservation: both were removed on 2026-12-21 and are not
put back. A unit whose loader reads only the lease (build 97c90f7b-ab) therefore finds no boot
server, fetches nothing and starts from its flash slots; it does not take the proxyDHCP answer
(with the option off, a reply that gives no address is dropped). Network boot returns with the
loader write of step 1.
