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
| Boot server from the DHCP answer's next-server field | the loader's boot command (xz-uboot `board/pioneerdj/xdj_xz/boot.c`); `network.md`, which asks for a reservation and a boot entry |
| The controller's name asked of the default gateway's DNS | `src/xzii_services/unit.py`: `route -n get default`, then `dig @gateway`; a VPN's default route asks the wrong machine, and a router that names no DHCP clients answers nothing |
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

## Until step 1 is on the unit

The router's boot entry holds the host's current address by hand. It is wrong again whenever
the host's address changes; `dig @<router> <host>` against the address in the entry shows it.
