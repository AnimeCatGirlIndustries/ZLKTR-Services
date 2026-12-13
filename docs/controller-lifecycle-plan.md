# Controller lifecycle development plan

Build one validated release definition from the existing producers, then use it for development delivery,
installation, data-preserving updates and stock restoration. Keep the specialized NAND writers and the
kernel/root/loader producer boundaries. Hardware and emulator images share the release definition with
explicit target differences.

Branch: `refactor/controller-lifecycle`. Implementation base: `5cfd7d88ca6a5b775adc29766656dc4cebf15462`.
Plan prepared 2026-12-02. This branch initially adds the plan, the dated audit and its synthetic evidence;
no implementation work below is marked complete by this documentation commit.

## Start here in the next session

Read `AGENTS.md`, this plan, then the relevant findings in the
[baseline audit](system-audit-20261201.md). The audit describes `31bcb27`; use the reconciliation below
for this branch's newer base. Do not run its archived reproduction against current fixtures and treat a
fixture/import failure as a production regression.

Development continues in the ZLKTR umbrella repository, where this project is the `xzii-services`
submodule. Resume there, from `main` (P1 is on it), on a new branch for the next package (`LIVE` is the
live checkout whose `xs` holds the leases):

```sh
cd xzii-services          # inside the ZLKTR checkout
git switch main && git pull --ff-only && git switch -c refactor/controller-lifecycle-p2
export ZLKTR_HOLDER=controller-lifecycle
uv sync
git status --short
git log -4 --oneline
"$LIVE/.venv/bin/xs" lease status
uv run pytest -q
uv run ruff check
```

Preserve any work already on the umbrella's checkout of this project. Fetch/reconcile
new main commits before implementation, and update this plan's status rather than redoing completed
work. Changes in sibling repositories must be read again before assuming an interface is unchanged.

**P1, catalog admission and TFTP integrity, is done** (see its section and the handoff table).
**Next slice: P2, local package and filesystem preflight**, which needs no producer coordination either.

## What changed after the audit

These are source observations at the plan's base, not fresh emulator or physical qualification.

| Commit / finding | Implemented since the audit | Work that remains |
|---|---|---|
| `dd7a470`; rendering concerns | `util/render.py` centralizes JSON, quoted shell words and FIT source rendering | Reuse it. Audit sibling-generated policy and inventories; do not introduce a competing template engine |
| `0f1cd5d`; NAND constants | Loader package contracts now supply NAND geometry; `image/nand.py` was removed | Check contract completeness, memory overlap and partition agreement; retain ordered-write/resume guarantees and verify producer admission of FCB contents |
| `5cfd7d8`; F2 | `flashroot.system_volume()` now requires a manifest and checks image hash, size, limit and layout against the running partition | Filesystem validation still uses the short header check. Add schema/types/path confinement, layout consistency and bounded UBIFS validation |
| `5cfd7d8`; F6 | Restore now checks `before_sha256` from the recorded save and original partition placement | Bind saves to the target/capture, record bad-block placement, and make the backup record durable before any erase |
| `5cfd7d8`; F10 | Flash-root uses recovery's mtd-utils; network fetchers and tool staging were removed | Bundle/verify recovery tool identities and remove remaining host/path assumptions, including the fixed loader-store root |
| F1 | Catalog/TFTP changes in this range concern rendering | Raw-file admission and request-time integrity remain P1 |
| F3, F4 | Loader-contract plumbing expanded | Whole memory-layout admission and complete release identity remain P2/P3 |
| F5, F7 | No complete update/stock-restoration transaction added | Remain P4/P5 |
| F8–F14 | Several details above were replaced | Revalidate sibling state and remaining scope through P3–P7; never restore removed helpers to satisfy an old test |

The baseline audit's **263 passing tests**, wheel-import result and synthetic observations belong to
`31bcb27`. They are evidence for that snapshot, not qualification for this branch. Branch validation is
recorded in the handoff section below.

## Design constraints

- One operator-facing workflow in `xs`, calling the existing producers. Modern kernel compilation stays
  in `xzk`; root/library/`/etc/` assembly stays in zlktr-xz; loader compilation and NAND encoding stay in
  xz-uboot. Services owns resolution, validation, packaging, delivery and lifecycle records.
- One resolved input lock before generation; one release manifest after outputs exist and before
  publication or installation. Bind producer manifests and output hashes, not free-form version text.
- One storage contract feeds image generation, writer preflight, emulator fixtures and documentation.
  Do not copy geometry or volume constants back into services.
- TOML inputs and JSON manifests have distinct roles. DTS, kernel configuration and filesystem formats
  retain their native representations. Consistency means shared data and serializers, not one syntax
  imposed on unrelated formats. Extend `util/render.py` only for a demonstrated need.
- Recovery, utility, release and stock observation are explicit products/profiles. Initramfs versus
  UBIFS and kexec versus persistent delivery are legitimate distinctions.
- Initial provisioning may replace the stock layout. A routine update must preserve config/data and
  pair the kernel with the correct system root. Two kernel slots are not automatically whole-system A/B.
- Stock restoration means restoring a named captured baseline, including identity/settings and all
  affected firmware regions. A settings reset and an observation build are separate operations.
- Keep target-specific DTBs/drivers where required. Use actual drivers when the emulator models the
  hardware; identify targets explicitly, not by the incidental presence of a virtio node.
- Remove replaced implementations, names, fixtures and docs in the same change. Do not add compatibility
  paths for the old contract. Migrate the current producer/consumer pair together.

## Ordered work packages

Each package is a reviewable series of commits with its own regression checks. Status starts **pending**.
P1 and P2 can be completed before producer coordination; P3 defines the contracts needed by P4–P6.

### P1 Unify admission and immutable catalog delivery

**Done.** How it works now: [what the catalog admits and gives out](packaging.md#what-the-catalog-admits-and-gives-out).
The custom TFTP server stays and is built on (Colin, 2026-12-02; it may be split out later): a standard
server serves a directory and can neither check the catalog at a request nor record a transfer without the
client's address. A transfer is served from memory, the bytes the catalog checked. Left for P3: the release
manifest that the kept package manifest becomes part of. Left for P2: a package directory published whole (F12).

Audit: F1, parts of F4/F12. Files: `cli.py`, `catalog.py`, `image/payload.py`,
`delivery/tftp/server.py`, and their unit tests.

1. Route boot files, directories and manifests through the same Linux payload validator before catalog
   mutation. Preserve the validated manifest/provenance alongside the admitted object.
2. Bind TFTP, export and kexec reads to the bytes admitted by the catalog. Detect changed/missing files
   before serving and close the race between checking a pathname and consuming its contents.
3. Publish catalog objects completely before exposing them. Define behavior for selection/rename/remove
   concurrent with an existing transfer; keep readers on one coherent object.
4. Keep the current boot name and deliberate no-selection behavior. Evaluate standard immutable-file
   serving options before expanding custom TFTP machinery.

Done when malformed raw files cannot be added/selected; changed files cannot be served/exported/loaded;
legitimate packages work through every input form; and concurrent catalog operations neither mix bytes
nor produce an incomplete published object. A test must exercise the request path, not only `select()`.

### P2 Complete local package and filesystem preflight

Audit: F2/F3/F8/F12. Files: `image/{loader,package,payload}.py`, `delivery/flashroot.py`, tests.

1. Validate complete memory regions and phase-specific overlap rules in canonical loader admission;
   remove redundant adapter policy once xz-uboot consumes it. Connect partition agreement to modern-image
   admission, with the stock carrier's deliberate lack of NAND declared explicitly.
2. Validate manifest schemas, value types and path confinement. For system volumes, check unique volume
   names, valid positive sizes, ordering/remainder policy, geometry and capacity before touching a device.
3. Validate actual UBIFS structure/geometry/features against the manifest. Validate bounded gzip/newc
   contents and required init paths. Establish limits before decompressing untrusted or malformed inputs.
4. Make `--plan` perform every input/tool/size check available before generation. State which final
   checks require generated bytes. Publish generated outputs as one complete immutable package.
5. Preserve the loader/slot step-order, protected-region, raw/ECC read-back and resume guarantees while
   consuming producer contracts. Do not reintroduce the deleted NAND-format implementation merely to
   reproduce the old audit's source layout.

Done when overlapping loads, inconsistent partitions, path escape, malformed archives, invalid UBIFS,
incomplete contracts and known oversize inputs fail before generation where knowable, and always before
device mutation. Valid stock/recovery/utility/release packages retain their intended behavior.

### P3 Bind a complete release and its root inventory

Audit: F4/F8/F11. Owners: services with xz-linux, zlktr-xz and xz-uboot interfaces.

1. Specify the versioned input-lock and release-manifest schemas and implement strict readers. Include
   source/input digests, producer manifests, tools, board/target/profile, loader contract and boot order,
   kernel/config/DTBs, root mode, storage layout, and expected outputs.
2. Add the system-volume reference to a flash-root release. Distinguish artifact digest, producer build
   ID and whole-release ID. Bind runtime identity to the resolved root as well as kernel/FIT.
3. Consume zlktr-xz's file inventory: type, destination, mode, ownership, symlink target and content hash,
   plus supervisor/deck/library identities and required runtime tools. Record config/application/library
   schema versions and migration expectations for persistent data.
4. Define release/utility/recovery file sets in the existing producer. Release must not simply inherit
   utility credentials/tools accidentally. Use one filesystem description for its intended encodings.
5. Separate deterministic input/inventory guarantees, exact-artifact verification and reproducible clean
   rebuilds. Keep UBIFS/root limitations explicit until producer checks demonstrate their removal.

Done when one command resolves and validates the complete release without guessed paths or copied
constants; changing the root changes release identity; mismatched producer/kernel/root claims are refused;
and an offline bundle retains all manifests necessary to explain its contents.

### P4 Make development updates preserve persistent storage

Audit: F5/F12. Depends on P2/P3; supervisor changes belong to zlktr-xz.

1. Specify provisioning versus system-only update operations and the allowed source states. Keep whole
   partition formatting explicit and absent from ordinary update paths.
2. Design orderly recovery entry from utility/release with config/data mounted: application save/stop,
   supervisor restart inhibition, unmount/sync, watchdog behavior and recovery boot. Do not weaken the
   current kexec mount refusal before that protocol is implemented and demonstrated.
3. Implement a persisted transaction linking kernel and system root with prepare, apply, verify,
   activate and commit states. Choose rollback storage based on measured capacity and recovery needs;
   document recovery for every interruption point before exposing the operation.
4. Verify boot ID, kernel/root/supervisor/deck identity and readiness/heartbeat. Give `xs deck` a matching
   development-artifact contract and success criteria, with an explicit return to the image's binary.

Done when repeated updates preserve config/data byte content or intentionally documented migrations,
kernel/root mismatches refuse before activation, loss of power/connection has a demonstrated recovery
route, and success means the expected application is healthy rather than merely that SSH answered.

### P5 Complete backup and stock restoration

Audit: F6/F7. Depends on P2/P3; integrate with P4's transaction records.

1. Define a private capture contract binding expected hashes, controller identity, original layout,
   geometry, bad-block placement and capture method. Public bundles contain no unit-derived material.
2. Save and durably record recoverable before-state before the first erase. Preserve that record even
   if staging, writing, cleanup, SSH or final read-back fails. Current `result.json` is written in the
   install's `finally`; do not rely on it becoming available only after the destructive work.
3. Orchestrate the existing specialized loader, slot, environment and flash-root restores in a proven
   order that retains a bootable recovery path. Define resumable versus operator-assisted states.
4. Keep stock observation as a named diagnostic producer. Integrate its build invocation/lease/input
   checks without replacing the vendor ABI or claiming a rebuilt observation kernel is exact stock.

Done when wrong, modified, incomplete or wrong-device captures refuse before erase; interruption cases
retain usable recovery records; and complete stock restoration is verified through its actual boot
route with the intended firmware and preserved identity/settings.

### P6 Qualify the release on both targets and package portable tooling

Audit: F9/F10/F13. Depends on P1–P5 for full lifecycle acceptance.

1. Keep fast component tests, but label them separately from acceptance. Run exact admitted bundles
   through ROM → loader → TFTP/NAND → root → supervisor → deck. Exercise installed CLI and catalog paths,
   not only mocked Python entry points.
2. Compare paired-target manifests and normalized DTB differences against an explicit allowlist. Check
   identical userspace/kernel artifacts wherever required and declared driver/capability differences.
3. Replace remaining archived-xzii qualification dependencies through the owning sibling sessions;
   converge exported TFTP-tree handling on one contract while preserving deliberate fault fixtures.
4. Define supported hosts and explicit state/toolchain/store/device configuration. Remove requirements
   for this machine's directory layout and router resolver. Keep network operations on direct LAN.
5. Package recovery tools and every install-time dependency for offline use. Verify installed-wheel and
   fresh-host behavior without editable imports, sibling source trees or downloads during installation.

Done when the matrix below passes for exact recorded artifacts, host support is documented and tested,
and an installer can inspect/provision/update/restore from the bundle plus a private device record.

### P7 Remove leftovers and finish operational documentation

Audit: F14 and documentation corrections. Perform this within each replacement, with a final sweep.

Review `bootenv.newest_saved`, the standalone TFTP probe and the unexposed stock resume branch for actual
uses. Wire useful validation into production or delete it and its exclusive tests. Keep documented
diagnostics that still have a purpose. Correct obsolete `xs load` spec-input and future-tense `xs deck`
descriptions. Document commands, artifact contents, persistence/erasure behavior, failure states and
recovery in one current runbook. Generate parameter tables from contracts where practical.

Done when source, CLI help, examples and docs agree; no replacement leaves two supported ways to do the
same thing; and each remaining variant explains the hardware/runtime requirement that justifies it.

## Validation and landing

| Change | Required evidence |
|---|---|
| Admission / contract changes | Targeted malformed/mismatch tests, valid roundtrips, full `uv run pytest -q` and `uv run ruff check` |
| Catalog/TFTP | Real request-path integrity and concurrency tests, exported-tree equality and installed CLI checks |
| Producer/root changes | File inventory and library closure, profile contents, clean-build comparison with explicit reproducibility scope |
| Persistent lifecycle | First provision; repeated update preserving data; source recovery entry; interruption/resume; rollback; complete stock restoration |
| Controller communication change | xz-uboot loader suite against this services source before the next loader installation |
| Release acceptance | Exact artifact/source/model hashes, target delta, full boot route and runtime health; physical observations labeled separately |
| Removal-only changes | Full pytest/Ruff; emulator check when removed code lies on the image-delivery path |

All resource use follows `AGENTS.md`. Host unit tests use isolated stores. A scratch clone's private
`store/leases` is not the machine's shared lock: controller/emulator/kernel-build work must use the live
services lease store. Where a scratch `xs` drives an authorized resource operation, point `XS_STORE` at
the canonical store for that operation and invoke `.venv/bin/xs` directly from programs. Do not publish
test catalog selections into the shared store as a side effect of host tests.

Run no hardware trial merely because a plan describes it. This handoff contains no authorization for a
NAND write, selection change or power cycle. Implement and validate locally, then follow the existing
session authorization and repository rules for physical work. Do not write into sibling checkouts.

Land by fast-forward only after reconciling main, required tests passing, and the canonical
`xs lease status emulator` showing no campaign running. Keep qualification tied to exact source and
artifact hashes. Do not reset main or replace another session's work to make the fast-forward succeed.

## Handoff status

| Item | Status |
|---|---|
| Branch | `refactor/controller-lifecycle`, landed on `main` at `0a618dc` (2026-12-12) and pushed to origin; the plan was written on `5cfd7d8` |
| Completed | Plan, baseline audit, portable evidence files, source reconciliation; P1 |
| P1 | Done: `catalog.py`, `delivery/tftp/server.py`, `image/payload.py`, `cli.py` (image add, list, load), their tests and docs. Every input form of `xs image add` is inspected; select, the TFTP server, `export-tftp` and `xs load NAME` take an image's bytes in one read, check them against the entry and inspect them again. Entries record no inspection that is relied on: one an older `xs` added is given out on the same terms (`xs list`: `not recorded`), so the live catalog was never rewritten |
| P1 validation | `uv run pytest -q`: 406 passed; `uv run ruff check`: passed; the request path tested with a TFTP client on localhost against the server `xs serve` runs. After landing: the live `xs serve` restarted itself on it, and a localhost request for `xdj/boot.itb` with nothing selected was answered "not found". Reviewed in a clean clone by the xzii-services session (406 passed). xz-uboot's full loader campaign passed on `0a618dc` (loader `97c90f7b`, kernel `bb0d9356`; rollout from the unit's snapshot 1/1, utility 1, diagnostic 20, release 2, release-ab 2, recovery 24, recovery-ab 10; recorded in ZLKTR-UBoot `2ebb0841`). No physical trial |
| Live catalog at landing | 66 images, none selected. 6 pass inspection; 60 are refused (`payload needs one zlktr.image identity`): they were packaged before `3a16354` renamed the identity word from `xzii.image=`, which `xs load` and `xs image inspect` already refused. Using one again means packaging its inputs again |
| Next concrete task | P2: loader memory overlap and partition agreement in `image/loader.py`; manifest schema and path confinement; UBIFS and initramfs validation. P1 leaves for P2 a package directory published whole (F12), and for P3 the release manifest the kept package manifest becomes part of |
| P2–P7 | Pending |
| Open decisions | None |

After each implementation commit, update this table with the completed package/slice, commit, test
commands/results, exact qualification artifacts, remaining issue and next executable step. Record
sibling dependencies as concrete producer/consumer contract changes; continue independent local work
while those are resolved. Keep unresolved technical choices with their measured constraints and
decision, rather than sending settled aims back to Colin.
