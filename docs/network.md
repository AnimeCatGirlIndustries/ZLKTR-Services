# Network

One flat home network. Every device takes its address by DHCP from the router; nothing on the
controller names an address.

| Device | Address | What it does here |
|---|---|---|
| Router | Static | DHCP for every device. Its DHCP answer to the controller names this computer as the boot server and `xdj/boot.img` as the file. Resolves the names of its DHCP clients: the controller is `xdj-xz`. |
| This computer | Reserved on the router | Runs `xs serve`, the TFTP server (UDP 69), on its Wi-Fi. |
| Relay | From the router | An OpenWrt router whose wired ports carry the network to the controller's Ethernet. Nothing of this project runs on it. |
| Controller | By DHCP | At power-on its boot loader asks DHCP and fetches the file the answer names; the image it starts asks DHCP again for its own address. |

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
permission applies. System daemons are outside the permission, which is why the TFTP server is one.

## The TFTP server

`xs serve` runs as the system daemon `xzii.xs-serve` (`service/xzii.xs-serve.plist`): started at boot,
restarted if it stops, as the user `colin`, errors in `store/serve.log`. Installed once with:

```sh
sudo install -m 644 -o root -g wheel service/xzii.xs-serve.plist /Library/LaunchDaemons/ && sudo launchctl bootstrap system /Library/LaunchDaemons/xzii.xs-serve.plist
```

Running: `sudo launchctl print system/xzii.xs-serve`. Stopped and removed:
`sudo launchctl bootout system/xzii.xs-serve && sudo rm /Library/LaunchDaemons/xzii.xs-serve.plist`.
