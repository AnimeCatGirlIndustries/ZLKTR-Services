# Network

One flat home network. Every device takes its address by DHCP from the router; nothing on the
controller names an address.

| Device | Address | What it does here |
|---|---|---|
| Router | Static | DHCP for every device. Its DHCP answer to the controller names this computer as the boot server; the loader asks it for `xdj/boot.itb` by name. (The answer's file name, `xdj/boot.img`, was the stock loader's and is fetched by nothing.) Resolves the names of its DHCP clients: the controller is `xdj-xz`. |
| This computer | Reserved on the router | Runs `xs serve`, the TFTP server (UDP 69), on its Wi-Fi. |
| Relay | From the router | An OpenWrt router whose wired ports carry the network to the controller's Ethernet; its own link to the router is wireless (a client interface beside its access points). So only the relay-to-controller hop is wired, and a timing measured from this computer crosses two wireless hops. Nothing of this project runs on it. |
| Controller | By DHCP | At power-on its boot loader asks DHCP and fetches `xdj/boot.itb` from the server the answer names; the image it starts asks DHCP again for its own address. |

## Reaching the controller

`xs unit ssh` and every other `xs` verb find the controller by asking the router for `xdj-xz`. They
ask the router directly, because this computer's own resolver may be a VPN's that does not know local
names.

## macOS Local Network permission

macOS lets a program reach local addresses only if the app it runs under has Local Network
permission. Apple's own tools (`ssh`, `ping`) are exempt; the project's Python is not.

Processes inside the login zellij session run under zellij, which is started at login by a launch
agent rather than by Ghostty, and zellij has no such permission. So any `xs` verb that opens its own
connection to the controller must run from a Ghostty window outside zellij, where Ghostty's
permission applies.

## The TFTP server

`xs serve`, started once in a Ghostty window outside zellij, so that macOS's Local Network permission
applies to it. It keeps serving until that window is closed. When this checkout's code changes, it
starts itself again as the same process, so the permission still applies. It waits until the change
has settled for 5 seconds and nothing is being sent, and only restarts if the new code imports. Every
request is recorded in the journal as `tftp transfer`, including names it does not serve
(`error: not found`), so the name a request asked for says which loader made it. A transfer's record
carries the SHA-256 of the bytes it sent. A selected image whose file is not the one that was added is
not sent (`error: refused: ...`): [what the catalog gives out](packaging.md#what-the-catalog-admits-and-gives-out).
