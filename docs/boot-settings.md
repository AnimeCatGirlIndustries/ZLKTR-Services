# Boot settings

How the controller decides what to boot, how those settings are changed, and how a change is checked
and undone. Source: `src/xzii_services/delivery/bootenv.py`, `src/xzii_services/unit.py`.

## What the settings are

The controller's boot loader is U-Boot 2009.08. Its settings are one block of 128 KiB at the start of
the NAND partition `env`: a checksum, then `name=value` strings. There is one copy.

## The network boot

Seven settings are ours. Everything else in the block is the factory's and is not touched.

| Setting | Value | Why |
|---|---|---|
| `bootcmd` | `run netboot; run bootcmd_nand` | At power-on try the network; whatever happens there, the factory's boot from NAND follows. |
| `netboot` | `run bootargs_base netboot_args netboot_fetch netboot_start` | `run` stops at the first step that fails, so a failed fetch never reaches the start. |
| `netboot_args` | `setenv bootargs ${bootargs} rdinit=/init ip=none xzii.utility.mac=${ethaddr} xzii.source=tftp` | The image's command line: the factory's base words, the controller's Ethernet address, and no IP address. The image asks DHCP for its own. |
| `netboot_fetch` | `dhcp ${loadaddr}` | Ask DHCP. The answer gives the controller its address, the server and the file's name; the file is fetched by TFTP. |
| `netboot_start` | `bootm ${loadaddr}` | Check the image's checksums and start it. |
| `autoload` | `yes` | Makes `dhcp` fetch the file the answer names. |
| `netretry` | `no` | A network attempt that fails ends, instead of starting again for ever. |

No address, netmask, gateway, server or file name is stored on the controller. The network supplies them:

| Who | Does what |
|---|---|
| The router's DHCP | Gives the controller an address, and names the boot server (this computer) and the file `xdj/boot.img`. |
| This computer | Serves the selected image under that name: `xs serve`, `xs select NAME`. |
| The image | Takes its own address by DHCP. `xs` finds it by the name `xdj-xz`, asked of the router. |

## The trial

For one power-on only, two settings change:

| Setting | Value | Why |
|---|---|---|
| `bootcmd` | `run netboot_trial` | At the next power-on, run the trial once. |
| `netboot_trial` | `setenv bootcmd run bootcmd_nand; saveenv; run netboot; run bootcmd_nand` | Put the factory boot command back and save it first; then try the network; if that fails, the factory boot now. |

Whatever happens during that power-on, every later one is the factory boot. After a good trial,
`xs bootenv write netboot` makes the network boot permanent.

## When the network boot fails

The controller boots the factory system from NAND. That is a failure to fix at once, not a state to
work in: put right what is missing, then power-cycle.

| What is wrong | What the boot loader does | Measured on the emulator |
|---|---|---|
| The file is not served | Factory boot at once | 1 s |
| Nothing answers DHCP, or no cable | Asks until it gives up, then factory boot | 304 s |

## Changing the settings

```sh
uv run xs bootenv show             # what the controller holds: netboot, stock, or other
uv run xs bootenv plan netboot     # what a write would change, with the reason for each setting
uv run xs bootenv write trial      # the network boot for the next power-on only
uv run xs bootenv write netboot    # the network boot for every power-on
uv run xs bootenv write stock      # take everything of ours out: the factory's boot only
```

`write` runs on the controller under our Linux image, and says each step as it does it:

| Step | What | Why |
|---|---|---|
| 1 | Read the block and save it in `store/bootenv/` | The way back is a file, made before anything changes. |
| 2 | Put the new block and `flash_erase` in the controller's RAM; compare SHA-256 | Nothing is erased until what will be written is known to have arrived whole. |
| 3 | `flash_erase` the first erase block of `env` | NAND is written only after an erase. |
| 4 | `nandwrite` the new block | |
| 5 | `nanddump` the block and compare it with what was sent | The write is done when the controller reads back exactly the new block. |

It takes the `unit` lease for its duration and records the write in the journal.

Before step 1 it refuses, changing nothing, when: the running image does not see a partition named
`env`; that partition has a bad block; or the running kernel keeps it read-only.

## Knowing it worked

1. `write` ends with `5. read back and compared`.
2. `uv run xs bootenv show` says `this is: netboot`.
3. Power-cycle the controller. `uv run xs unit status` then shows the selected image, `started by tftp`,
   and `its address: its own, by DHCP`; the journal shows the transfer of `xdj/boot.img`.

## Cutover

From the fixed-address settings to the network boot. Each step says how it is known to have worked.

| # | Do | Known to have worked when |
|---|---|---|
| 1 | `xs serve` running; `xs select` the image to boot | `xs list` shows it selected |
| 2 | `xs image add` the utility image; `xs load` it | `xs unit status`: the utility image, its own address by DHCP |
| 3 | `xs bootenv write trial` | Step 5 of the write; `xs bootenv show` says `trial` |
| 4 | Power-cycle the controller | `xs unit status`: the selected image, `started by tftp`, address by DHCP; `xs bootenv show` says `trial spent` |
| 5 | `xs bootenv write netboot` | `xs bootenv show` says `netboot` |
| 6 | Power-cycle again | As in 4, and `xs bootenv show` still says `netboot` |

If step 4 fails, the controller is on the factory boot and its settings already say so: find and fix
what is missing (server, DHCP, cable), `xs load` the utility image again, and repeat from 3.

## Going back

```sh
uv run xs bootenv write --file store/bootenv/<the file step 1 named>
```

The same five steps, with the saved block. If step 5 ever reports a difference, the controller is still
running: do not power it off, and write the saved block back with that command.

## Checked on the emulator

Both run the controller's own captured U-Boot on `xzii`'s emulator, with a saved block of the
controller's real settings.

| Check | Shows |
|---|---|
| `tests/emulator/netboot.py` | With the network-boot settings: DHCP, the fetch, the checksum check, the start, and the image up over SSH at a DHCP address. With `--no-server` and `--no-network`: the factory boot, after the times above. |
| `tests/emulator/bootenv_write.py` | `xs bootenv write netboot` against our image on the emulated NAND, then U-Boot's own boot from the NAND it wrote. |
| `tests/emulator/netboot.py --trial` | The trial: the first power-on boots from the network and leaves `trial spent`; the second is the factory boot. |

## Not possible yet

The kernel in today's images keeps every NAND partition read-only, `env` included, so step 3 is
refused on the emulator and would be on the controller. `write` needs the utility kernel with `env`
writable; `show` and `plan` work now.
