# The catalog

Status: Built.

Source: `src/zlktr_services/catalog.py`.

The images this host can give the unit, and the one it starts from the network.

## Implements

None.

## Interfaces

```sh
xs image add NAME FILE|DIR [--origin TEXT] [--check 'WHAT PASSED']...
xs image check NAME 'WHAT PASSED'
xs image rename OLD NEW
xs image remove NAME
xs list [--json]
xs select NAME
xs select --clear
xs export-tftp DIR
```

`catalog.json` has an entry for each image, and for the one name the loader asks for,
`xdj/boot.itb`, the image selected.

| In an entry | |
|---|---|
| `bytes`, `sha256` | of the boot file |
| `target`, `profile`, `image_id` | what [admission](image-package.md#behaviour) found. `xs list` shows `not recorded` for an entry without them |
| `manifest_sha256` | of its package's manifest, when it was added as one |
| `added`, `added_by`, `origin` | when, by which session, and where it came from in the adder's words |
| `checks` | what it is recorded to have passed, in words. A note: nothing asks for one |

An image is the directory `images/NAME/`: `boot.img`, and its package's `manifest.json`. A name is
lower-case letters, digits, dots, hyphens and underscores.

## Behaviour

`add` takes a boot file, a package's directory or its manifest, and only what admission passes,
whichever form it is given. The bytes inspected are the bytes stored, read-only.

Whatever takes an image out again (`select`, the server, `export-tftp`, `xs load NAME`) is given its
bytes by the catalog in one read, checked against the entry and inspected again, and uses those
bytes. So a file that was changed or is gone is refused, as is one that today's inspection does not
pass, and nothing done to the store meanwhile changes what is sent.

A selected image is not removed. A renamed one stays selected. `select --clear` gives the loader
nothing, and it goes on to what the unit has. A selection does not take the unit's lock: it is what
the next start from power fetches.

`export-tftp` writes the selected image under the same name into an empty directory, with a
manifest, for an emulated unit.

A change takes the catalog's lock alone and a read of an image shares it, so a reader has the
catalog and the file of one moment. An image's directory is made whole and renamed into place before
the catalog names it, and the catalog is written by rename. A command that dies on the way leaves at
most a directory the catalog does not name, which the next `add` or `rename` to that name clears.

## Limits and budgets

None but the disk's.

## How it is checked

`tests/unit/xs/test_catalog.py`, `test_cli.py`.

## Open

| Open | Done when |
|---|---|
| The exported tree through the loader and `zlktr-emu boot` | run, with the exact loader, kernel and root hashes, and the loader's result judged |
| An image whose identity word the present check refuses | packaged again from its first inputs |
