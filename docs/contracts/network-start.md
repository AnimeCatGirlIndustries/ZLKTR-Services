# A network start

Status: Built.

Source: `src/zlktr_services/delivery/tftp/server.py`, `tftp/ask.py`,
`delivery/bootserver/answer.py`, `bootserver/listen.py`, and `serve` in `cli.py`.

`xs serve` tells the loader where this host is, and gives it the selected image by TFTP.

## Implements

The host's half of spec:system/what-the-unit-starts#network-first "The loader first asks the network
for an image, where a cable is in and a host offers one". The loader's half, and what it does at
each failure, is its own
[architecture.md](../../../xz-uboot/docs/architecture.md#boot-order-and-fallback).

## Interfaces

```sh
xs serve [--address ADDRESS] [--port PORT]
xs serve --check
xs serve --watch
```

One `xs serve` runs on a host, with the host's one store. It is refused at its start when no store
is named, and says then which image it gives and from which store.

### Where this host is

The loader asks by DHCP. The lease comes from the network's own server, which knows nothing of this
host or the unit. `xs serve` answers the same broadcast with a second, proxyDHCP answer: a BOOTP
reply that gives no address and names the boot server.

| | |
|---|---|
| Who is answered | one whose vendor class (option 60) is `zlktr.loader`, which is the loader's word (`network.vendor_class` in its contract; the emulator's boot host has a copy too). A discovery is offered, a request acknowledged. Nobody else is answered: the network's server is theirs |
| What is said | the address this host has on the interface the question came in on, as the next server |
| Where | a socket an interface, UDP 67, bound to it. The answer is broadcast from it to UDP 68 |
| A cable moved, a new lease | followed within 2 s, and said |
| Recorded | `boot server answer`: the interface, the address given, to what, and `passed`, false with the reason for a turn that failed. Never the asking machine's address |

### The file

Read requests on UDP 69, for one name, `xdj/boot.itb`. Anything else gets a TFTP error. RFC 1350 in
octet mode, with an OACK for the options a client asks for:

| Option | |
|---|---|
| Block size, RFC 2348 | 8 to 65,464 bytes; the loader asks for 1,468, one Ethernet frame. 512 without it |
| Window, RFC 7440 | that many blocks before an acknowledgement. A gap is answered by sending again from the block after the last one acknowledged. 1 without it |
| Transfer size, RFC 2349 | the image's length |

| The selected image | The answer |
|---|---|
| is as it was added and passes inspection | its bytes |
| none is selected | file not found |
| is refused by the [catalog](catalog.md), or the store cannot be read | access violation |

The loader tries neither error again and goes on to what the unit has.

### Asking the running server

`--check` starts nothing. It asks the server itself, by a read request with the option
`zlktr.check`, which is answered with the SHA-256 of what would be sent. That is compared with the
selection in this store. No image is sent and nothing is recorded.

    up: xdj/boot.itb is NAME (SHA-256's first 12)
    last fetched: NAME, whole, 2027-01-01T11:37:53-0500

| First line | Exit |
|---|---|
| `up:` with the selected image, or with nothing when nothing is selected | 0 |
| `FAULT: nothing answers`, after two questions of 3 s each | 1 |
| `FAULT: the server refuses` the image selected in its store | 1 |
| `FAULT: the server gives` another image, or none: it has another store | 1 |
| `FAULT: what answers ... does not answer a check`: another program, an older server, or one that failed at it | 1 |
| `FAULT: this cannot be looked at`, with the reason | 1 |

The second line is the newest fetch in the journal, whoever made it. One that was `NOT WHOLE` says
why, and does not change the exit status. `--watch` looks every 10 s until it is interrupted and
prints only what has changed, with the time. `xs select` prints the first line after each selection,
and ends with 0 whatever it says. The answer to the loader's broadcast is not looked at.

## Behaviour

The catalog is asked at every request, so a selection holds from the next one with no restart. Each
transfer has its own thread and port, and sends the bytes it was given from memory. Each is recorded
as `tftp transfer`: the name, whether it went whole, its bytes and SHA-256, the blocks and how many
were sent again, or why it was refused. The client's address is never recorded.

**When this checkout's code changes** the server starts itself again as the same process, which
keeps macOS's permission ([development.md](../development.md#the-macs-local-network-permission)):
once the files have stayed the same for 5 s, nothing is being sent, and the new code imports and
takes the same arguments. Code that does not is said once, and the old goes on. So the checkout it
runs from can be brought forward under it. It ends only when new code imports and then refuses to
serve.

**The answer to the loader never stops in silence.** A turn in which anything fails is said,
recorded, and the next question is answered all the same. Should the answering itself end, the
server says so, records `boot server ended` and ends with status 70: one that gave files and
answered no loader would look well and start nothing.

## Limits and budgets

| | |
|---|---|
| A window with no progress | sent at most 8 times in a row, 1 s apart, and then given up |
| The host's interfaces | read again every 2 s; 1 s after a turn that failed |

## How it is checked

`tests/unit/xs/test_tftp_server.py`, `test_serve_check.py`, `test_bootserver.py`, over the host's
loopback. With a loader: the suites of xz-uboot, on the emulator.

## Open

| Open | Done when |
|---|---|
| The router and the relay have no entry for any device of ours, and the host's name servers come from DHCP | a restart of the router, the relay and the unit, and a new lease of the host, end with the selected image fetched and the unit found |
