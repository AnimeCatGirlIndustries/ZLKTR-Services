# Network

Use a direct LAN between the controller and the Services host. Host tests use
synthetic devices or loopback and require no controller network.

## Reaching the controller

The router supplies DHCP and resolves the controller name `xdj-xz`.
`xs unit ssh` and other controller verbs query the router directly. Configure
DHCP to advertise the Services host as the boot server. Give that host a stable
address through a reservation. The modern loader requests `xdj/boot.itb`.
The running image requests its own DHCP lease.

## macOS Local Network permission

Run network commands from an application with Local Network access. Check the
process that starts Python, particularly for login agents and terminal multiplexers.
An interactive SSH connection alone does not verify that Python has access.

## The TFTP server

Run one `xs serve` on UDP 69 using the shared store. It is refused at its start when
`XS_STORE` is not set, and says at its start which image it serves and from which store. Keep it running for network
boot. The editable installation reloads after source changes settle for five
seconds, active transfers finish and the updated code imports successfully.
Use an isolated checkout for development.

Check the journal's `tftp transfer` records for requested names, errors and hashes.
A missing selection returns a file-not-found error. A failed admission check refuses
the transfer. See [catalog admission](packaging.md#what-the-catalog-admits-and-gives-out).
