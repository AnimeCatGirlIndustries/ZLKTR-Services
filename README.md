# ZLKTR-Services

What stands between a build and the XDJ-XZ that runs it. The other components hand over built files:
the kernel, the roots, the deck program and the loader. This one puts them on the unit, with one
command, `xs`:

- it makes one image of a kernel, its device tree and a root, the file that the loader starts;
- it keeps a catalog of images, and gives the selected one to the loader over the network;
- it starts an image on the running unit now, by kexec, with nothing written to its flash;
- it writes the unit's flash (a copy of the loader, a kernel slot, the flash root, the environment),
  saving what is there before it is replaced, unless a save is what it puts back, and reading back
  what it writes;
- it lets one command at a time change the unit.

**An image that is wrong can leave a unit that does not start.** Have the factory's flash saved, and
a way back checked, before anything is written. When a unit may be written is the umbrella's
[trials on the unit](../docs/development/unit.md#before).

## Layout

| Path | Has |
|---|---|
| `src/zlktr_services/` | `xs`. [Where things are](docs/architecture.md#where-things-are) in it |
| `tests/unit/` | the unit tests: no unit, no emulator |
| `tests/emulator/` | the same code run against an emulated unit |
| `docs/` | [the documents](docs/README.md): the architecture, a contract for each part, development and the plan |

## Build and test

It needs Python 3.12 or later and [uv](https://docs.astral.sh/uv/). Packaging and `xs load` also
call the device-tree tool `fdtput` from your `PATH`, and some tests `dtc` and U-Boot's `mkimage`.

```sh
uv sync --locked         # puts xs into .venv/bin/xs, in each checkout
uv run xs --help         # every command; uv run xs COMMAND --help for each
uv run pytest -q tests/unit/xs/test_catalog.py  # one area
```

The rest of the tests, and what they cover, are in [development.md](docs/development.md).

`xs` finds the host's store by itself once the host
[names one](docs/contracts/store.md#where-they-are). The commands and how each ends are in
[architecture.md](docs/architecture.md#the-commands).

## License

MIT: [LICENSE](LICENSE).
