# Boot settings

What the controller boots, and the one settings block it still has: the environment partition, which
holds the unit's identity. Source: `src/zlktr_services/delivery/bootenv.py`.

## What boots at power-on

Both loader copies in the boot partition are the modern U-Boot from xz-uboot ([packaging](packaging.md#loader-copies)).
At power-on it asks DHCP and fetches `xdj/boot.itb` by TFTP: whatever `xs serve` gives under that name,
the FIT chosen with `xs select NAME`, from the next power-on. With nothing served, or no network, it boots
kernel_a, then kernel_b, from NAND ([kernel slots](packaging.md#kernel-slots)); after a restart that named
the second loader copy, kernel_b first. How the network supplies
the rest: [network.md](network.md). What the loader does on each failure: xz-uboot's
delivery page (its `docs/delivery.md`).

No setting on the controller chooses any of this: the modern loader keeps no saved environment.

## The environment partition

The NAND partition `env` holds the factory loader's environment: one block of 128 KiB at its start, a
checksum, then `name=value` strings. There is one copy. No loader writes it any more; it is read for the
unit's identity: the modern loader takes the Ethernet address from it, and zlktr-xz's supervisor `ethaddr`
and `serial_num`.

It holds eight variables the factory loader's default environment lacks, so a wipe loses them: `ethaddr`
and `serial_num` (the identity), `release`, the four `rev_*`, and `ubifs_formatted`. The last must stay
the literal `true`: without it the stock startup scripts format the settings and GUI partitions
(`/root/pdj/ubifs_funcs.sh`, from `apl_start` in NAND mode).

## Commands

```sh
uv run xs bootenv show             # the identity and the kept variables; --all for every variable
uv run xs bootenv write --file F   # a saved block back
```

`write` needs the controller running a system whose kernel leaves the partition writable and which has
`flash_erase`: the recovery image (xz-linux's trees leave every NAND partition writable; started with `xs load`,
or booted from the network) or the factory system. It holds the controller while it runs,
records the write in the journal, and says each step as it does it:

| Step | What | Why |
|---|---|---|
| 1 | Read the block and save it in `store/bootenv/` | The way back is a file, made before anything changes. |
| 2 | Put the new block in the controller's RAM; compare its SHA-256 (or MD5 on the factory system) | Nothing is erased until what will be written is known to have arrived whole. |
| 3 | `flash_erase` the first erase block of `env` | NAND is written only after an erase. |
| 4 | `nandwrite` the new block | |
| 5 | `nanddump` the block and compare it with what was sent | The write is done when the controller reads back exactly the new block. |

A write is refused, after step 1 and before anything is sent, when the new block drops or changes any of
the eight variables that the controller holds. When the block there does not decode (it is lost already),
there is nothing to keep them from, and writing a saved block back is the restore.

Before step 1 it refuses, changing nothing, when the running image does not see a partition named
`env`, that partition has a bad block, the running kernel keeps it read-only, or the running system has no
`flash_erase`.

If step 5 ever reports a difference, the controller is still running: do not power it off, and write the
block step 1 saved back with the same command.
