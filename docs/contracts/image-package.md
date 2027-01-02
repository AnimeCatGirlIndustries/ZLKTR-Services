# An image's package

Status: Built.

Source: `src/zlktr_services/image/package.py`, `payload.py`, `words.py`, `loader.py`, `fdt.py`,
`zimage.py`, `util/render.py`.

`xs package` is the one packager of Linux images. It turns built files into the one file the loader
starts, a FIT. The kernel and its trees are xz-linux's, the roots zlktr-xz's. The loader's project
adds its memory checks around this command, and makes the packages for the flash itself
([loader-copies.md](loader-copies.md), [kernel-slots.md](kernel-slots.md)).

## Implements

None.

## Interfaces

```sh
xs package SPEC --loader BUILD --plan       # checks the inputs, prints what it would make
xs package SPEC --loader BUILD --out DIR
xs image inspect FILE|DIR
```

`--fdtput` names the host's tool that writes the command line into the tree. `--epoch` sets the
image's timestamp, 0 otherwise.

### The specification

A TOML file. A field that is unknown or missing is refused, and so are `format`, as every package is
a FIT, and `bootargs`, as the command line is the tree's.

| Field | Meaning |
|---|---|
| `schema = 2` | the form's version |
| `profile` | `recovery`, `utility`, `release` or `diagnostic`: a label |
| `target` | `hardware` or `emulator`. Agrees with the tree and with the word `emu` of its command line |
| `kernel_release` | the kernel's release, which the emulator's checks compare |
| `provenance` | the producer's revision, changes and record of the build |
| `inputs.kernel`, `.dtb`, `.system_map`, and `.initrd` where the image carries its root | each a `path`, from the specification's folder, and its exact `sha256` |

### The loader build

Named by its directory: a published one in the build directory's `loader/ID`, or one of the loader's
own suites'. Its `contract.json`, checked against the build's manifest, says all that `xs` needs of
the loader: the boot file it fetches, where the FIT is loaded, where each part goes and how large it
may be, the room for the unpacked kernel, the configuration it starts, whether it starts a FIT with
no root in it, and the flash's layout. `xs` has no layout of its own.

### What it makes

`boot.itb`, its source `boot.its` and `manifest.json`: `schema = 1`, `kind = linux`, the inputs'
provenance, the image's and each part's hash and length, its identity, the tools' and the packager's
hashes, and the loader build with its contract's hash. The image must lie inside the package's
directory.

## Behaviour

**The command line** has one home, the input tree's `/chosen/bootargs`, as the kernel's project
builds it. `xs` refuses a line only when it is not literal words, since it goes into device-tree
source and shell lines, or already carries a word that `xs` adds. From it `xs` reads `emu`, and a
profile as a label.

| Word | Added by | When |
|---|---|---|
| `zlktr.image=ID` | packaging, in a copy of the tree | always |
| `zlktr.source=tftp` | the loader | a network start |
| `zlktr.source=nand-a`, `nand-b` | the loader | a start from a kernel slot |
| `zlktr.source=kexec` | `xs load` | a replacement start |

**The identity** is the first 12 hex digits of a SHA-256 over the profile, the target, the release,
the command line and the inputs' hashes. So another line is another image.

**The FIT** has the ARM zImage, the tree and, where the image has one, a gzip root, each inline, not
packed, with its SHA-256. The default configuration, `conf-xz` by the loader's contract, names them
all. The build's own `mkimage` and `dtc`, checked against its manifest, make it twice, and the two
must be the same byte for byte. The kernel's memory, from `_text` to `_end` in its `System.map`,
must be what the zImage's own table says and fit the loader's room. A part too large fails; nothing
is cut.

**Admission** is the one check of an image, wherever it comes from: a FIT and nothing after it, each
part's hash, an ARM zImage, a tree for this unit, a command line as above with an identity, and a
target on which the tree and the line agree. Read through a package or its manifest, what the
manifest says must be what the image is. An image is known by its contents and never by its file's
name. The hashes find damage. They are no signature.

**The unit's Ethernet address** has one home in an image that runs: `local-mac-address` at the node
that the tree's `ethernet0` alias names. The loader writes it there at every start, and `xs load`
into the tree it hands on ([replacement-start.md](replacement-start.md)). No image carries one.

## Limits and budgets

The sizes are the loader contract's, a packed root's among them. A packaged root is one
gzip-compressed newc cpio. It is handed over by path and SHA-256, outside its producer's working
tree.

## How it is checked

`tests/unit/xs/test_payload.py`, `test_loader.py`, `test_zimage.py`, `test_render.py`, each with
made-up images. `XS_TEST_FULL_NAND=1` changes nothing here: the loader's contract is tested at the
board's sizes always.

## Open

Each is a check on the host, before any unit is touched.

| Open | |
|---|---|
| A contract whose regions of memory overlap is taken: each is only asked to lie in the RAM | `loader.py` |
| A command line with two identities is admitted, by the first | `words.py` |
| A tree whose partitions are not where the loader has them is packaged | `package.py` |
| A root is known by its gzip header alone: a cut archive, or one with no first program, is admitted | `payload.py` |
| A package's files are put in place one at a time, so a repackaging that is stopped leaves a new FIT beside an old manifest. They belong in one new directory, put in place whole | `package.py` |
| A release's identity does not name its system volume, so a kernel and a root that do not belong together are not refused as a pair | with the flash tool |
| Packaging needs the host's tools. On a new host, or one with no network, it is untried | |
