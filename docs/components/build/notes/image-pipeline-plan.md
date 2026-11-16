# One way to build, publish and load an image: development plan

The owner, 2026-11-16: "We also need a easy way to manage and publish images. There should be
one script generating for kexec and tftp artefacts, and largely a similar process." This is the
investigation and the plan for task `build.images`. It records what is ahead; when a phase
lands, its text moves to the specs and leaves this file.

## What there is today

An image reaches the unit by two routes, and each has its own tools, inputs and records.

| Step | TFTP (the unit's standing selection) | kexec (from the running utility image) |
|---|---|---|
| Build | `make kernel VARIANTS=test`, `make rootfs VARIANTS=utility`, `make manifest` | the same |
| Assemble | copy `build/manifest.json` to `build/provenance/kernel-build.json` by hand; `images/utility/bundle.py` (the tree's command line, the image id, one multi-image) | nothing: `tools/bench/kexec_load.py` reads the three files from `build/` |
| Check | five commands by hand (`utility_image/check.py` twice, `bootm.py`, `kexec.py`, `stock_boot/rehearse_standing.py`) | `utility_image/kexec.py` |
| Deliver | `tools/relay-tftp/prepare.py` (needs a stock capture), `deploy.py --publish`, `deploy.py --select --published` | `kexec_load.py --load` |
| Record | a JSON under `docs/components/bench/reference/`, written by hand | `load.json` in `.tmp/`, copied by hand |

Counted on 2026-11-16, from a changed kernel to the unit booting it over TFTP: eleven commands
and one hand-written record. What that costs showed the same day:

- **Two descriptions of one image.** The bundle takes its kernel through a copied manifest, the
  kexec load from `build/` directly; both name the image by the same id (`images/identity.py`)
  only because each was made to. The utility bundle is in no build step, so `make status` and
  the build manifest do not know it.
- **Only one family fits.** A 3.0 vendor kernel (no device tree, ATAGs, a 30 MB root, its own
  compiler image) needed a recipe, a packer and a kexec loader of its own
  (`images/stock_observe/`, untracked; `tools/bench/kexec_stock.py`). The kernel step knows two
  variants of one source tree; a tracing variant is already asked for.
- **Nothing lists what exists.** What is built here, what the relay holds, which file is
  selected and what the unit is running are four separate reads; the relay's contents were
  pruned by hand and its selection changed three times in a night with no index.
- **A publication is several hand-ordered steps**, and an error between them reached the
  relay ([the restart of 2026-11-16](../../bench/notes/relay-restart-2026-11-16.md)).

## The owner's answers, 2026-11-16

- **One folder.** "We need to have these script in on folder, and ideally the artifacts as well
  since they are 4mb." Everything that defines, wraps, checks, publishes and loads an image
  lives under `images/`, and what it makes lives there too (below).
- **The 3.0 recipe** is this position's to bring into the tree from its own worktree, copying
  what it needs; a stock version of the image must exist for testing and verification.
- **Verification means booting.** "I thought tftp was actually being used by qemu ... actually
  verify these images boot." The check of a TFTP image is the whole route on the emulator: the
  captured U-Boot from a NAND image holding the unit's environment, the SoC's own Ethernet with
  a TFTP server at the bench server's address, the fetch, the kernel, and SSH into it. Shown
  working that day for the 3.0 base image; preloading the image into memory is not a boot.
- **Publications** are selectable; the relay's flash is the constraint, so pruning goes by free
  space.
- **A load or a boot of anything unstable** needs his all-clear first, in case the controller
  needs a reset.

## The folder

| Under `images/` | Holds |
|---|---|
| `image.py` | the one command: `build`, `check`, `list`, `publish`, `select`, `load`, `rollback`, `prune` |
| `table.py` | the images as data: kernel build, tree or ATAG set, root, command-line policy |
| `kinds/` | `mainline` and `legacy`: how each wraps for TFTP and for kexec, and what each is checked with |
| `roots/` | the root images' recipes: `utility/`, the 3.0 base and observation roots |
| `relay/` | what today is `tools/relay-tftp/`: prepare, install, publish, select |
| `load/` | what today is `tools/bench/kexec_load.py` and its 3.0 counterpart |
| `check/` | the emulator runs an image must pass, the real TFTP boot among them |
| `artifacts/<name>/<id>/` | what a build left: the three parts, `image.json`, `tftp.img`, `kexec/`; and each publication's and load's record |

`images/slot/` and `images/nand/` (the slot image's layout and the NAND image, which the boot
chain's checks also read) stay where they are and are used from here. The unit's access tools
(`unit_ssh.py`, `arm_standing.py`, the backup and capture tools) stay under `tools/bench/`: they
are about the unit, not about an image.

**Artifacts in the folder.** A mainline image is about 5 MB (kernel 3.4, tree 0.05, root 1.4).
Keeping them beside the scripts means the image the unit runs can be found by its id without
rebuilding. Two things decide whether they are tracked by git or only kept there, and both are
the owner's: every build adds its megabytes to the repository's history for good; and a 3.0
image is 33 MB and holds the factory's software and this unit's settings, which do not go into
a commit. Proposed: `images/artifacts/` is kept and ignored by default; `image.py keep ID`
commits one mainline image as a milestone (the one a publication record names); a legacy
image is never committed.

## The design

**An image is data.** One table (beside `tools/build/steps.py`, and read by it) names each
image: its kernel build, its device tree or ATAG set, its root image, and its command-line
policy. From that one definition a single generator leaves, under `images/artifacts/<name>/<id>/`:

| File | For |
|---|---|
| `kernel`, `tree` (or `atags`), `root` | the three parts, exactly as built |
| `image.json` | the id over the three, each part's hash and build state, the commit, the command line each route starts it with |
| `tftp.img` | the multi-image U-Boot fetches: built from those three parts |
| `kexec/` | what a load stages: the same three parts (for a 3.0 image, the entry-patched kernel and ATAGs) and the command-line template |

So the TFTP and kexec artefacts are two wrappings of one triple, made by one step, named by
one id, recorded in one file. The step is a build step like any other: stamped, in the
manifest, refused by its consumers when stale.

**Two kinds behind one interface.** `mainline` (our kernel: device tree appended, the id in
the tree's `bootargs`, the scheduling policy from the tree) and `legacy` (a 3.0 vendor kernel:
no tree, board id and ATAGs, the root placed clear of the decompressor, a patched entry for
kexec). Each kind knows how to wrap, what to check and what its command line is; the commands
above them do not.

**One command, the same verbs for both routes** (`images/image.py`, with make targets over it):

| Verb | Does | Changes |
|---|---|---|
| `build NAME` | the build steps the image needs, then the generator | `build/` only |
| `check NAME` | the emulator checks its kind and routes call for, in order | nothing |
| `list` | every image built here; what the relay holds and which is selected; what the unit runs: one table, each row with id, commit and state | nothing (reads) |
| `publish NAME` | prepare, the relay's memory guard, install, read-back from flash, transfer check | the relay: adds files |
| `select NAME` | points the unit's fixed name at a publication that passed | the relay: one link |
| `load NAME` | stages the image in the unit's RAM, checks, starts it by kexec, waits for its id | the unit's RAM |
| `rollback` | selects the previous publication | the relay: one link |
| `prune` | removes publications that are neither selected nor the previous one, listing them first | the relay: removes files |

Every verb that changes the relay or the unit writes one record in one place and one form, and
refuses without a passing `check` for that exact id. The relay and unit rules do not change:
each relay change is the owner's, announced; a load is the owner's word at the unit.

## Phases

Each lands on `main` by itself; the existing tools keep working until the phase that replaces
them, and are removed in that phase (docs rule 11).

| # | Phase | Lands |
|---|---|---|
| 1 | **The image table and the generator, mainline kind.** `utility` and `release` defined as data under `images/`; `images/artifacts/<name>/<id>/` with `image.json`, `tftp.img` and `kexec/`; the step in `steps.py` with stamps; `bundle.py` and the hand-copied provenance manifest go; `kexec_load.py` and `prepare.py` read `image.json` | `make image IMAGE=utility`; `make status` knows the image; one id from one place |
| 2 | **`check` and `list`.** The emulator set per kind as one command writing one result keyed by the id, the real TFTP boot (U-Boot's own fetch through the SoC's Ethernet) in it; `list` over the local builds, the relay (read) and the unit (read) | "what is latest, what is on there, what is it tied to" as one command |
| 3 | **`publish`, `select`, `rollback` as verbs over the existing relay tooling**, with the record written by the tool into `docs/components/bench/reference/` (one file per publication, generated) and the refusal without a passing check. The stock capture stops being an input of a publication | two commands from a built image to the unit's next boot; no hand-written record |
| 4 | **`load` as the same verb**, reading `kexec/` and `image.json`; the load record in the same form and place as a publication's | TFTP and kexec are the same process to its user |
| 5 | **The legacy kind.** The 3.0 base and observation profiles as image definitions: their kernel builds as steps (source, configuration fragment and compiler image named in the table), their wrapping and their kexec entry as the kind's; `images/stock_observe/` and `kexec_stock.py` folded in or left, as the owner says | a 3.0 image is built, checked, published and loaded by the same six verbs |
| 6 | **Kernel variants as data and `prune`.** A variant is a row (source, fragments, image), so a tracing variant is one entry; publications pruned by rule with the list shown first | no code change for the next development kernel; the relay does not fill |

Phases 1 to 4 are about four days of work for one position; 5 depends on what of the 3.0
recipe comes into the tree; 6 is small once 1 exists.

## The check of a TFTP image is one rehearsal, not two

The real boot runs U-Boot's own network stack, TFTP client and `bootm` with nothing
substituted; the debugger harness (`unit_capture/stock_boot/uboot_cpu.py`, used by
`tests/e2e/stock_boot/rehearse_standing.py`) stops U-Boot before its network exists and stands
in for ping, fetch and the kernel's start. Both rehearse the same path, so only one stays
(agreed with the emulator's position, 2026-11-16):

- The real boot becomes the rehearsal of what the armed unit does, in phase 2.
- The harness is kept only for the cases the real boot does not yet produce: the server absent,
  the file missing, a bad header or checksum, the fallback to NAND. Each is a matter of what
  the emulated TFTP server holds; each moves to the real boot as it is reproduced there.
- When the last has moved, the harness's standing rehearsal is removed.
- The machine's command line comes from `emulator/launch.py`, through an option for "network on
  the SoC's own controller" that the emulator's position adds; no script builds its own.

## Decisions for the owner

1. **Whether artifacts are tracked.** Proposed above: kept in the folder and ignored, with one
   mainline image committed per milestone on request, and no legacy image ever.
2. **What a publication must have passed.** Proposed: the emulator set for its kind on that
   exact id, the real TFTP boot included, enforced by the tool, with one named override.

## What this does not do

It does not make the transfer faster (the unit's own fetch of 33 MB takes over a minute; the
bench host's check of it ten), does not add a console to the unit, and does not change what is
safe to write: the environment is written by `arm_standing.py` and nothing else.
