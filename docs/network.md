# Network

Use a direct LAN between the controller and the Services host. Host tests use
synthetic devices or loopback and require no controller network.

## Reaching the controller

The network's DHCP server gives the controller and the Services host ordinary leases.
Nothing on the router is set for either: no reservation, no boot entry, no host entry.
The loader requests `xdj/boot.itb` from the boot server that answers it
([below](#the-boot-servers-answer)). The running image requests its own DHCP lease and
sends the host name `xdj-xz`.

`xs unit ssh` and the other controller verbs ask the router's DNS for that name
(`src/zlktr_services/unit.py`): the default gateway, with `dig`. This is the one thing still
asked of the router, and it needs a router that names its DHCP clients;
[the plan](network-plan.md#steps), step 2, replaces it with mDNS.

## macOS Local Network permission

Run network commands from an application with Local Network access. Check the
process that starts Python, particularly for login agents and terminal multiplexers.
An interactive SSH connection alone does not verify that Python has access.

## The boot server's answer

`xs serve` also answers a loader's DHCP broadcast with where this host is: a proxyDHCP answer,
a BOOTP reply that gives no address and names the boot server
(`src/zlktr_services/delivery/bootserver/`). The lease still comes from the network's own DHCP
server, which holds nothing about this host or the controller.

| | |
|---|---|
| Who is answered | a client whose vendor class (option 60) is `zlktr.loader`, which the loader's boot command sets; the loader is the home of that word (`XZ_BOOT_CLASS` in its board source, `network.vendor_class` in its published contract), and the answerer here and the emulator's boot host each hold a copy; a discovery is offered, a request acknowledged. Nobody else: the network's server is theirs |
| What is said | the address this host has on the interface the question arrived on, in the next-server field; no client address |
| Where | one socket an interface, UDP 67, bound to that interface; the answer is broadcast from it to UDP 68 |
| A change of port, lease or interface | followed within 2 s, with no restart: the interfaces are read again and each change is said (`boot server: answering a loader on IF as ADDRESS`) |
| Record | each answer in the journal as `boot server answer` (interface, the address given, to what); the asking machine's address never |

A loader takes this answer only once it is built to (xz-uboot, the proxyDHCP option): until that
build is on a unit, the unit's loader reads only the lease's next-server field, which the
router does not give: [the plan](network-plan.md#until-step-1-is-on-the-unit) says what
that means.

The answer never stops in silence. A turn in which anything fails (an answer's journal record,
reading the host's interfaces) is said on the server's console, recorded as `boot server answer`
with `passed` false and the error, and the next question is answered all the same. Should the
answering itself ever end, the server says so, records `boot server ended` and stops with exit
status 70: a server that served files and answered no loader would look well and boot nothing.


## The TFTP server

Run one `xs serve` on UDP 69 using the shared store. It is refused at its start when
`XS_STORE` is not set, and says at its start which image it serves and from which store. Keep it running for network
boot. The editable installation reloads after source changes settle for five
seconds, active transfers finish and the updated code imports successfully.
Use an isolated checkout for development.

Check the journal's `tftp transfer` records for requested names, errors and hashes.
A missing selection returns a file-not-found error. A failed admission check refuses
the transfer. See [catalog admission](packaging.md#what-the-catalog-admits-and-gives-out).
