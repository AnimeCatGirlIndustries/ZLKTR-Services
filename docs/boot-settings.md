# Boot settings

How the controller decides what to boot, and how those settings are read, changed, checked and undone.
Source: `src/xzii_services/delivery/bootenv.py`.

## What the settings are

The controller's boot loader is U-Boot 2009.08. Its settings are one block of 128 KiB at the start of
the NAND partition `env`: a checksum, then `name=value` strings. There is one copy.

## The network boot

Seven settings are ours. The rest of the block is the factory's and is not touched.

| Setting | Value | Why |
|---|---|---|
| `bootcmd` | `run netboot; run bootcmd_nand` | At power-on try the network; whatever happens there, the factory's boot from NAND follows. |
| `netboot` | `run bootargs_base netboot_args netboot_fetch netboot_start` | `run` stops at the first step that fails, so a failed fetch never reaches the start. |
| `netboot_args` | `setenv bootargs ${bootargs} rdinit=/init ip=none xzii.utility.mac=${ethaddr} xzii.source=tftp` | The image's command line: the factory's base words, the controller's Ethernet address, and no IP address, so the image asks DHCP for its own. |
| `netboot_fetch` | `dhcp ${loadaddr}` | Ask DHCP. The answer gives the controller its address, the server and the file's name; the file is fetched by TFTP. |
| `netboot_start` | `bootm ${loadaddr}` | Check the image's checksums and start it. |
| `autoload` | `yes` | Makes `dhcp` fetch the file the answer names. |
| `netretry` | `no` | A network attempt that fails ends, instead of starting again for ever. |

What it boots is whatever `xs serve` gives as `xdj/boot.img`: the legacy image chosen with `xs select NAME`,
from the next power-on. How the network supplies the rest: [network.md](network.md).

## The trial

The network boot for one power-on only. Two settings differ from the network boot:

| Setting | Value | Why |
|---|---|---|
| `bootcmd` | `run netboot_trial` | At the next power-on, run the trial once. |
| `netboot_trial` | `setenv bootcmd run bootcmd_nand; saveenv; run netboot; run bootcmd_nand` | Put the factory boot command back and save it first; then try the network; if that fails, the factory boot now. |

Whatever happens during that power-on, every later one is the factory boot.

## When the network boot fails

The controller boots the factory system from NAND. That is a failure to fix at once: put right what
is missing, then power-cycle.

| What is wrong | What the boot loader does | Time before the factory boot (emulator) |
|---|---|---|
| The file is not served | Factory boot | 1 s |
| Nothing answers DHCP, or no cable | Asks until it gives up, then the factory boot | 304 s |

## Commands

```sh
uv run xs bootenv show             # what the controller holds: netboot, trial, trial spent, stock, or other
uv run xs bootenv plan netboot     # what a write would change, with the reason for each setting
uv run xs bootenv write trial      # the network boot for the next power-on only
uv run xs bootenv write netboot    # the network boot for every power-on
uv run xs bootenv write stock      # nothing of ours: the factory boot only
uv run xs bootenv write --file F   # a saved block back
```

`write` needs the controller running an image built from `xzii`, whose device trees leave every NAND
partition writable: started with `xs load`, or booted from the network. It takes
the `unit` lease, records the write in the journal, and says each step as it does it:

| Step | What | Why |
|---|---|---|
| 1 | Read the block and save it in `store/bootenv/` | The way back is a file, made before anything changes. |
| 2 | Put the new block and `flash_erase` in the controller's RAM; compare SHA-256 | Nothing is erased until what will be written is known to have arrived whole. |
| 3 | `flash_erase` the first erase block of `env` | NAND is written only after an erase. |
| 4 | `nandwrite` the new block | |
| 5 | `nanddump` the block and compare it with what was sent | The write is done when the controller reads back exactly the new block. |

The controller's environment holds eight variables the boot loader's default environment lacks, so a
wipe loses them: `ethaddr` and `serial_num` (the unit's identity), `release`, the four `rev_*`, and
`ubifs_formatted`. The last must stay the literal `true`: without it the stock startup scripts format
the settings and GUI partitions (`/root/pdj/ubifs_funcs.sh`, from `apl_start` in NAND mode). So a write
is refused, after step 1 and before anything is sent, when the new block drops or changes any of them
that the controller holds. When the block there does not decode (it is lost already), there is nothing
to keep them from, and writing a saved block back is the restore. `xs bootenv show` lists which are
present.

Before step 1 it refuses, changing nothing, when the running image does not see a partition named
`env`, that partition has a bad block, or the running kernel keeps it read-only.

## Changing the settings

| # | Do | Known to have worked when |
|---|---|---|
| 1 | `xs serve` running; `xs select` the image to boot | `xs list` shows it selected |
| 2 | The controller runs a utility image (`xs load NAME`, or booted from the network) | `xs load` step 5: it answers by name |
| 3 | `xs bootenv write trial` | Step 5 of the write; `xs bootenv show` says `trial` |
| 4 | Power-cycle the controller | `xs unit status`: the selected image, `started by tftp`, its own address by DHCP; `xs bootenv show` says `trial spent` |
| 5 | `xs bootenv write netboot` | `xs bootenv show` says `netboot` |
| 6 | Power-cycle | As in 4, and `xs bootenv show` says `netboot` |

If step 4 fails, the controller is on the factory boot: fix what is missing, then repeat from 2.

## Going back

```sh
uv run xs bootenv write --file store/bootenv/<the file step 1 of the write named>
```

The same five steps, with the saved block. If step 5 ever reports a difference, the controller is
still running: do not power it off, and write the saved block back.

## Emulator checks

Each runs the controller's own captured U-Boot on the emulator project's machine (`../xz-emu`), with a
saved block of the controller's real settings, under the `emulator` lease. QEMU comes from xz-emu's build
named by `XZ_EMU` (a commit): a check refuses to start unless its `build.json` says that commit, an
unmodified checkout and the binary's hash. The kernel's files come from the kernel store, named by
`XZ_KERNEL` (a key or an `xz-linux` commit) and checked by the kernel project's `xzk require`. A check
prints what it ran.

| Check | Shows |
|---|---|
| `tests/emulator/netboot.py` | The network boot: DHCP, the fetch, the checksum check, the start, and the image up over SSH at a DHCP address. `--no-server` and `--no-network`: the factory boot, after the times above. `--trial`: the first power-on from the network leaves `trial spent`; the second is the factory boot. |
| `tests/emulator/bootenv_write.py` | `xs bootenv write netboot` against a utility image on the emulated NAND, then U-Boot's own boot from the NAND it wrote. |
