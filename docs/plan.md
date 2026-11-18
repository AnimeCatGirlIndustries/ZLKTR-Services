# Plan

What is being built, in order, and where each part stands. Updated in the same change as the work.

## Now: the controller boots from the network by DHCP

Done: the controller's boot settings take everything from DHCP and fetch from this computer; no
address is stored on it. Procedure, checks and the way
back: [boot-settings.md](boot-settings.md#cutover).

| Step | What | Status |
|---|---|---|
| 1 | TFTP server on this computer: `xs serve`, `xs select` | Done. The controller fetched the selected image from it whole, hash matching (2026-11-17). |
| 2 | Relay's TFTP service off | Done (2026-11-17). |
| 3 | `xs load`: run an image on the controller by kexec, no address on its command line | Done. Shown on the controller: up by DHCP, answering by name, 10 s after the start. |
| 4 | `xs bootenv show`, `plan`, `write trial`, `write netboot`, `write --file` | Done. Used on the controller. |
| 5 | The new settings on the emulator: boot, file not served, nothing answers, the trial | Passed. The trial: first power-on from the network, leaves `trial spent`; the second is the factory boot. |
| 6 | `xs load --writable env`: the image's own tree with only `env` writable, for that load | Done. The controller checked to allow writes to `env` alone. The permanent utility tree in `xzii` is Firmware/Emulator's. |
| 7 | The write on the emulator, end to end | To do: `tests/emulator/bootenv_write.py` with `--writable env` and `launch.deck`. |
| 8 | Cutover on the controller | Done, 2026-11-17. Trial at 20:57, `netboot` written at 20:59, second power-on at 21:01: started by tftp, address by DHCP, settings `netboot`. |
| 9 | Relay: remove its TFTP files, its fixed bench address; give it a static address on the home network | After 8. |
| 10 | `xs serve` as a system service, so it does not depend on a terminal | Next. Needs one `sudo` to install. |

## Next

| Part | What | Why |
|---|---|---|
| Kernel store | `xs kernel build`, `xs kernel fetch KEY`: one build of each set of inputs, kept on this drive | Every `xzii` worktree stops carrying and building the kernel source. |
| Packaging | Kernel, tree and root into the boot image with `mkimage`; image identity | `xzii` hands over built files only; one standard tool makes what the boot loader fetches. |
| Boot-chain check | `xs check NAME`: the emulator boot of an image, recorded against its id | `select` and `load` then need a real check, not `--unchecked`. |
| Stock 3.0 images | The stock and capture builds as image kinds of the same commands | One loader and one packer for both kernels. |
| Clean-up | `tools/`, `services/`, `images/stock_observe/`, `probes/`, `tests/e2e`, `docs/components` deleted as their replacements land | Nothing imports `../xzii` any more. |

## Later

The USB-drive payload (how SSH gets onto a stock unit), and serving the image from the controller's own
storage.

## Settled

| Question | Answer |
|---|---|
| What `xzii` hands over | Built files: kernel, device trees, root. Everything from there to the controller is here. |
| Network | One flat home network. DHCP for everything; static addresses for the router and the relay only. No bench subnet. |
| Boot settings | Seven variables, no addresses; the router's DHCP names the server and the file. |
| Kernel variants | `utility` (development and bench: `env` writable, kexec, may run the deck program) and `release`. |
| Exclusive resources | `xs lease`: the controller, the emulator, a kernel build. |
| A failed network boot | A development failure, fixed at once. The controller falls through to the factory boot; reboot once the network is back. |
