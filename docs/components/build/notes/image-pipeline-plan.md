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

## The design

**An image is data.** One table (beside `tools/build/steps.py`, and read by it) names each
image: its kernel build, its device tree or ATAG set, its root image, and its command-line
policy. From that one definition a single generator leaves, under `build/images/<name>/`:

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

**One command, the same verbs for both routes** (`tools/image.py`, with make targets over it):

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
| 1 | **The image table and the generator, mainline kind.** `utility` and `release` defined as data; `build/images/<name>/` with `image.json`, `tftp.img` and `kexec/`; the step in `steps.py` with stamps; `bundle.py` and the hand-copied provenance manifest go; `kexec_load.py` and `prepare.py` read `image.json` | `make image IMAGE=utility`; `make status` knows the image; one id from one place |
| 2 | **`check` and `list`.** The emulator set per kind as one command writing one result keyed by the id; `list` over the local builds, the relay (read) and the unit (read) | "what is latest, what is on there, what is it tied to" as one command |
| 3 | **`publish`, `select`, `rollback` as verbs over the existing relay tooling**, with the record written by the tool into `docs/components/bench/reference/` (one file per publication, generated) and the refusal without a passing check. The stock capture stops being an input of a publication | two commands from a built image to the unit's next boot; no hand-written record |
| 4 | **`load` as the same verb**, reading `kexec/` and `image.json`; the load record in the same form and place as a publication's | TFTP and kexec are the same process to its user |
| 5 | **The legacy kind.** The 3.0 base and observation profiles as image definitions: their kernel builds as steps (source, configuration fragment and compiler image named in the table), their wrapping and their kexec entry as the kind's; `images/stock_observe/` and `kexec_stock.py` folded in or left, as the owner says | a 3.0 image is built, checked, published and loaded by the same six verbs |
| 6 | **Kernel variants as data and `prune`.** A variant is a row (source, fragments, image), so a tracing variant is one entry; publications pruned by rule with the list shown first | no code change for the next development kernel; the relay does not fill |

Phases 1 to 4 are about four days of work for one position; 5 depends on what of the 3.0
recipe comes into the tree; 6 is small once 1 exists.

## Decisions for the owner

1. **Where the 3.0 work lives.** Phase 5 needs `images/stock_observe/` in the tree in some
   form. It is his, untracked in the main checkout; a copy with the base profile is on branch
   `stock-base-profile-wip`.
2. **What a publication must have passed.** Proposed: the emulator set for its kind on that
   exact id, enforced by the tool, with one named override.
3. **How many publications the relay keeps.** Proposed: the selected one, the one before it,
   and the newest of each other image; the stock kernel only while a task needs it.
4. **Whether `load` may run without him at the unit** once an image of that definition has
   loaded there before. Today every load is his word; the plan changes nothing unless he says.

## What this does not do

It does not make the transfer faster (the unit's own fetch of 33 MB takes over a minute; the
bench host's check of it ten), does not add a console to the unit, and does not change what is
safe to write: the environment is written by `arm_standing.py` and nothing else.
