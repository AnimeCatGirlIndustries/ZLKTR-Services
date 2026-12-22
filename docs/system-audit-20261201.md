# zlktr controller tooling assessment

This is the audit snapshot of `31bcb27`. For current implementation work, start with the
[controller lifecycle development plan](controller-lifecycle-plan.md), which reconciles subsequent
changes at `5cfd7d8`. Findings, line references and test results below refer to the audited revision.

The goals are compatible. The system needs one definition of a release and one validation pipeline, with explicit profiles and delivery methods. It does not need every compiler, filesystem builder, emulator, and NAND writer merged into one implementation.

`zlktr-services` has a useful foundation for development and carefully bounded NAND operations. It is not yet a complete portable installer or a data-preserving system updater. The highest-priority work is connecting the existing contracts and closing validation gaps, rather than a wholesale rewrite or indiscriminate removal of stock support.

This assessment covers the services checkout at `31bcb273b36fc552acf3bab2761b74823b684b33`, dated 2026-12-01. Implementation and controller state were not changed. The report and synthetic reproductions are in a scratch clone on `audit/system-review-20261201`.

## Scope and evidence

The review covered the CLI, catalog, TFTP server, leases, image parsers and packager, delivery modules, stock build scripts, diagnostics, documentation, unit tests, and all four emulator delivery adapters. Sibling inspection followed the kernel build/store interface, root and system-volume builders, supervisor startup plans, and loader packaging and qualification interfaces. This is an audit of those integration boundaries, not a complete review of every driver or the deck's application code.

| Checkout | HEAD when inspected | Working state |
|---|---|---|
| zlktr-services | `31bcb273b36fc552acf3bab2761b74823b684b33` | Clean main; one checkout, no remote |
| xz-linux | `0c617a430203ef6e0600f8d4f1e6d16e143d2153` | Clean `xdj-xz/7.3`; source Makefile says 7.3.4 |
| zlktr-xz | `0a595198f1ca4329f3cb4201f1b0f32c93bbfde6` | Clean main |
| xz-uboot | `659f023ec53b8426c796e4a14c12e00f8e53c0d7` | Dirty: packaging, slot order, release qualification and related files were in progress |
| xz-emu | `cd973d7cf7b3eaef673cf8825125335c18f41535` | Clean main |

References to xz-uboot below describe the inspected working files, not a claim that those changes are committed or qualified. An xz-uboot fault campaign held an emulator slot during this review. No campaign was started or interrupted. The live TFTP listener was present on UDP 69. No SSH inspection, load, restart, or flash operation was performed on the controller.

Fresh checks in the scratch clone:

| Check | Result | What it establishes |
|---|---|---|
| `uv run pytest -q` | **263 passed in 46.26 s** | Existing host unit suite passes; no fresh controller or emulator qualification |
| `uv run ruff check` | **Passed** | Existing lint rules pass |
| `uv build --wheel --out-dir build/audit/dist` | **Passed** | A Python wheel can be built |
| Isolated import of extracted wheel with Python `-I -S` | **Passed** | `zlktr_services.cli` imports without the editable source checkout |
| `uv run python build/audit/probes.py` | **All findings reproduced** | Synthetic-file admission and packaging gaps described below; no device connections |

The [reproduction script](audit/probes-20261201.py) is audit evidence, not a new production test suite. It uses only synthetic fixture files and temporary stores and requires the audited revision's fixtures. The [evidence index](audit/evidence-20261201.json) records source hashes and observations. See the [evidence instructions](audit/README.md) for reproduction on that revision.

The existing flash-root emulator run of 2026-11-30 was also inspected (run by the zlktr-services session, `xs flashroot` on xz-emu started directly, on a copy of stock's NAND partition contents). Its builds: kernel `510055db` for the utility and release images, zlktr-xz root `eb8fb1ac`, system volume image `9b97eb3c` (3,936,256 bytes). The plan found the `ubi` partition (230 MiB) ready with 0 bad blocks. The install passed in about 2 minutes: the whole partition formatted, volumes `system` 67,170,304, `config` 8,507,392 and `data` 152,371,200 bytes, the image written by volume update and read back. The release image (no initramfs) then attached UBI, mounted `ubi0:system` read-only and ran the supervisor, which started the deck. The restore wrote the saved partition back and read it back equal to the save, in 3 min 49 s. That run used these older kernel/root artifacts and direct emulator startup. It is not qualification of this entire current source snapshot, a cold-boot installer, sustained audio performance, or physical NAND behavior.

## What exists now

| Responsibility | Current owner and entry point | Assessment |
|---|---|---|
| Modern kernel/config/DTBs | xz-linux: `xzk build`, internally `xz/build.sh` | Good single producer; clean source, input-derived build keys, artifact hashes, kernel-build lease |
| Utility/recovery root, libraries, `/etc/` | zlktr-xz: typed descriptions in `zbuild/root.zig` and `recovery.zig` | Shared assembly with package pins and program hashes; final filesystem inventory is incomplete |
| System UBIFS volume | zlktr-xz: `zig build system-volume` | Reuses utility root; validates UBIFS geometry at producer; release contents remain unfinished |
| Supervisor/deck | zlktr-xz build and runtime plans | Shared binaries/plans with explicit utility/recovery/release behavior |
| Loader build and boot contract | xz-uboot | Supplies memory map, tools and NAND packages; additional checks still live in its packaging adapter |
| Linux FIT | services: `xs package SPEC --loader BUILD` | One FIT constructor; initrd is optional according to root mode and loader contract |
| Image admission/catalog/TFTP | services: `xs image`, `select`, `serve`, `export-tftp` | Different admission strengths on different entry paths |
| Temporary full-image trial | services: `xs load` | Shared kexec implementation, clean-runtime preflight, RAM upload verification and boot-ID check |
| Temporary deck replacement | services: `xs deck` | Implemented already; RAM-only supervisor override |
| Loader/kernel-slot writes | services: `xs bootloader`, `xs kernel` | Bounded operations with ordered writes, read-back and resume support |
| Initial flash-root layout | services: `xs flashroot install` | Backup, whole-partition format, volume creation and read-back; not an ordinary root update |
| Stock observation | services: `python -m stock.build` | Separate legacy kernel/root producer, modern FIT envelope through the same packager |
| Stock restoration | Loader/slot restore packages, environment block restore, flash-root before-image restore | Useful primitives; no integrated, device-bound restoration transaction |
| Emulator qualification | xz-uboot suites plus services delivery adapters; zlktr-xz component tests | Substantial reuse, but not one end-to-end qualification entry point |

Recent services changes have already removed the old selectable Linux envelope format, implicit loader defaults, duplicated boot-word rules, fixed MTD numbering in delivery lookups, and several duplicated hash/staging functions. The current packager is FIT-only. Initramfs and flash-root boot are legitimate root modes, not redundant implementations to delete.

The existing module split is worth retaining. Loader control blocks, a FIT kernel slot, an environment block and a UBI volume have different write invariants. Combining them into a generic writer would obscure those invariants. Common input validation, staging, target discovery, reporting and transactions can be shared without flattening the delivery implementations.

## Findings

Priority 1 means a current correctness gap or a missing prerequisite for safe repeated installation/update. Priority 2 means integration, portability or qualification work. Priority 3 means cleanup and documentation. None is a claim that a reviewed defect was exercised on the physical controller.

### F1 Priority 1 TFTP bypasses catalog integrity checks

`catalog.select()` checks the stored file against its catalog hash. `catalog.export()` and the catalog path through `xs load` also check it. `server.selection()` instead calls `catalog.selected()`, which only checks that the path exists. A file modified after selection can therefore be returned for the next TFTP request despite no longer matching the catalog.

There is a second admission bypass: `cli.image_add()` inspects a package directory or JSON manifest, but accepts a raw file without payload inspection. Selection recognizes FIT using only its four-byte magic. A fake FIT consisting of the magic and arbitrary text was successfully added and selected in the audit. After modifying the stored file, the catalog detected the mismatch while the TFTP resolver still returned its changed contents. This reproduces the resolver behavior; no network transfer was performed.

The README promise that a changed file is never given out is stronger than the implementation. Make every input form use the same admission, preserve the admitted manifest, and have TFTP/export/load consume a verified immutable object. Verification and the bytes served must refer to the same object, including across concurrent catalog operations.

Evidence: `cli.py:86`, `catalog.py:77,151,181,191`, `delivery/tftp/server.py:144`; reproduction results `raw_fake_fit_*` and `tftp_resolver_returns_changed_bytes`.

### F2 Priority 1 Flash-root input validation is much weaker than its producer

`flashroot.check_image()` checks only a minimum length of 24 bytes, UBIFS magic, first-node type, and an upper size limit. A 24-byte buffer containing the two expected fields passes. No producer manifest is required. The writer does not validate superblock CRC, filesystem geometry, compressor, feature compatibility, expected root contents, or the image's relationship to a kernel/release.

The zlktr-xz producer already validates substantially more UBIFS structure and emits geometry, image hash, source and parent-root metadata. Those guarantees are lost at the services handoff because the command takes a bare path.

Read-back verifies that the supplied bytes were written; it cannot prove they form a mountable or appropriate filesystem. Require a system-volume manifest and verify its claims against the actual filesystem before any format operation. Apply the same checks to externally supplied packages, not only images made by the expected producer.

Evidence: `delivery/flashroot.py:86,113,156`; zlktr-xz `tools/root_image.zig:301` and `tools/ubifs.zig`; reproduction `24_byte_nonfilesystem_accepted_as_ubifs`.

### F3 Priority 1 The canonical packager does not enforce the whole loader contract

`loader.check()` ensures regions are within RAM, but does not reject overlapping regions. `package.package()` checks component lengths individually. The audit moved the FDT region onto the kernel region: contract validation and FIT packaging both succeeded with identical load addresses.

The xz-uboot adapter has an additional range check, but direct `xs package` is a documented entry point and does not get it. This is a real split in safety policy. The adapter also retains address constants outside the new contract.

`loader.agrees()` compares loader partitions to a DTB, but its only found callers are unit tests. Modern Linux packaging does not invoke that comparison. Slot delivery checks the incoming tree against the running table for the touched/attached partitions, which is useful but is not equivalent to validating every packaged modern image against the selected loader's layout. The stock shim's carrier tree needs an explicit exception because it intentionally has no physical NAND driver/table.

Move layout validation into the canonical contract admission and make every consumer use it. Describe any intentional memory reuse by boot phase rather than either allowing all overlaps or forbidding legitimate reuse without analysis. Connect the existing partition check to production admission.

Evidence: `image/loader.py:31,74`, `image/package.py:93`, `delivery/slot.py:100`; xz-uboot `xzboot/fit.py:13,28,36`; reproduction `overlapping_*`.

### F4 Priority 1 There is no manifest for a complete bootable release

The Linux package spec pins kernel, DTB, System.map and optional initrd. It does not reference the kernel producer's manifest/config/driver audit or the root producer's manifest. `kernel_release` and `provenance` are supplied text; the map/header comparison verifies memory extent, not complete source or ABI provenance.

For a flash-root release, the FIT has no initrd and there is no field binding it to a particular system volume. Different supervisor/deck/root contents can therefore sit behind the same FIT identity. The current image ID also deliberately excludes the loader contract: the audit produced different FIT bytes with the same image ID after changing load addresses. That ID is useful as an input/policy label, but it is not a full release identity.

`payload.read()` checks image bytes, component records and selected boot-policy fields. It does not validate all loader, tool or input claims in the sidecar. Changing `inputs.kernel_release` and `loader.contract_sha256` left admission successful. Catalog addition then copies only the boot file, discarding the package manifest and its chain of evidence.

Introduce one resolved release manifest binding loader contract, kernel manifest/config/DTBs, root or system-volume manifest, supervisor/deck and libraries, filesystem layout, runtime expectations, and qualification results. Keep distinct identifiers for artifact bytes, source/input builds, and the complete release. Retain the manifests in the catalog.

Evidence: `image/package.py:22,93`, `image/payload.py:76`, `catalog.py:77`, `cli.py:86`; reproduction `altered_loader_and_release_claims_admitted` and `same_identity_despite_changed_load_addresses`.

### F5 Priority 1 Routine updates currently collide with persistent data

`xs flashroot install` always formats the entire `ubi` partition, then creates `system`, `config` and `data`. Running it again is another destructive layout operation, not a system-only update. A whole-partition backup is valuable, but does not turn that behavior into a data-preserving updater.

There is one system volume and no transaction joining it to the selected kernel slot, no boot-success commit, and no automatic whole-release rollback. Two kernel slots alone do not provide whole-system A/B rollback when both depend on one mutable system volume.

The new persistence layout also exposes a development workflow gap. Utility now attaches UBI and mounts config/data. `kexec.clean_runtime()` and `quiesce.plan()` reject those mounts; `--stop-deck` releases only disconnected USB mounts. Thus a utility image on laid-out flash cannot use the documented kexec handoff without first taking another route into recovery. A release root mounted from UBIFS is also intentionally rejected. Preserve this refusal until an orderly persistent-storage handoff exists.

Separate initial provisioning from system update. The update transaction must preserve config/data, establish recovery access, install a compatible kernel/root combination, verify it after boot and retain a defined way back after any interruption. Choose a measured rollback design for the available NAND capacity rather than assuming another system volume fits all future releases.

Evidence: `delivery/flashroot.py:156`, `delivery/quiesce.py:42`, `delivery/kexec.py:44`; zlktr-xz `src/supervisor/plan.zig:198`.

### F6 Priority 1 Restore files are insufficiently bound to their capture

Flash-root installation records a `before_sha256`, but `restore()` accepts a bare file and computes a new hash from whatever bytes it receives. It does not compare against the saved result, bind the backup to a particular controller/capture, or verify a recorded bad-block map. Its geometry check compares the file length to the current number of good blocks. That detects a changed count, not the identity/placement of those blocks or an unrelated same-sized backup.

A same-length damaged or wrong backup can therefore pass admission before erase. The streamed restore also depends on continued host/network availability during a large NAND write. Loader/slot resume semantics do not automatically apply to this path.

Define a private backup manifest with expected hash, target identity binding, original partition map, capture method, geometry and bad-block information. Check it before erasing, and document exactly which interrupted states can be recovered. Persist recovery evidence durably before destructive steps. Keep device-specific material out of public releases and tracked documentation.

Evidence: `delivery/flashroot.py:145,208`. This finding follows the code path; a destructive restore was not attempted.

### F7 Priority 2 Stock restoration and stock observation need separate contracts

The stock observation producer builds a patched vendor 3.0.101 kernel with matching modules, disables physical NAND access, copies captured software/settings into RAM and adds a DTB-to-ATAG shim. Its FIT envelope is already the modern one. It is not an exact factory restore image, and its need for an old compiler and userspace ABI is legitimate.

The restore primitives are separate: loader-copy restore packages, kernel-slot restore packages, the environment block and the original flash-root region. There is no single command/manifest that establishes the complete original state, sequences those restores, and verifies a final stock boot. Restoring only the data region cannot establish stock restoration if loaders or kernel slots remain changed.

Retain exact captured factory assets and identity/settings under the private backup contract. Define stock restoration as restoring a named captured baseline; a user-settings factory reset is a separate operation. Keep the observation image only as an explicit diagnostic product with its own producer contract. It should not become an alternate implementation of modern root assembly.

Evidence: `stock/build.py`, `stock/build_root.py`, `stock/package.py`, `stock/README.md`; `delivery/{bootloader,slot,bootenv,flashroot}.py`.

### F8 Priority 2 Release filesystem policy is unfinished

zlktr-xz's system-volume builder explicitly derives the filesystem from the utility root. It removes `/init`, adds mount points and creates `/dev/console`, but retains the utility shell, SSH binaries and authorized keys. The release supervisor plan does not start the utility services, so presence of those files is not evidence that SSH is running in release mode. It is nevertheless not the intended release content policy.

Use one root description system with explicit release, utility and recovery file sets. Give each final image an inventory of files, directories, modes, ownership, symlink targets and hashes, plus library dependencies and required tools. Include configuration/data schema versions and migration policy for persistent application/library data. Services should verify that inventory's identity through the producer contract instead of inventing another `/etc/` or library assembly path.

The initramfs check in services is also only a gzip prefix check: the synthetic unit fixture's invalid gzip bytes package successfully. Add bounded archive validation and required-path checks or consume a verifiable inventory from a trusted producer with archive verification at admission. Avoid treating a hash pin alone as proof of expected contents.

Evidence: zlktr-xz `zbuild/root.zig`, `zbuild/system.zig:19`, `tools/root_image.zig:220`; services `image/package.py:53`, `image/payload.py:65`; reproduction `invalid_gzip_fixture_packaged`.

### F9 Priority 2 Emulator parity is partial and should be stated precisely

The four services emulator adapters call production delivery functions and replace SSH routing. That is a good design. They assume a leased machine supplied by a caller; they do not independently qualify the full provisioning/boot lifecycle, CLI admission, catalog selection or the live TFTP server. For example, the TFTP integrity defect can exist while a checked exported tree boots successfully.

zlktr-xz also creates smaller synthetic initramfs images and direct starts for component tests, alongside real utility/recovery root checks. These fast tests should remain, but their results must be labeled separately from release acceptance. The existing flash-root console proves a root mount and startup, not the entire cold-boot delivery route.

The emulator tree inherits the hardware tree, changes boot words/model, adds virtio nodes and disables unsupported blocks. Current supervisor Ethernet selection is FEC, and the inspected release console reports FEC; do not describe virtio as the current runtime network driver solely from the tree's comment. Services nevertheless infers the package target from the presence of a virtio node, while remote target discovery uses the model string. That couples target identity to an incidental device declaration.

Keep hardware-specific and emulated-device drivers where needed. Require the same release inputs, userspace and storage semantics, with a declared and tested target delta. Use an explicit target/capability contract. Prefer the real driver when the emulator models the device; do not create alternate drivers merely to make the targets different.

Evidence: `tests/emulator/*.py`, `image/package.py:44`, `image/payload.py:69`, `delivery/remote.py:25`; zlktr-xz `zbuild/emulator.zig:415,471,585`, `src/board/root.zig`; xz-linux `imx6q-xdj-xz-emu.dts`.

### F10 Priority 2 Host portability is configuration and distribution work

The wheel builds and imports; core Python packaging is not broken. Its contents are the services package and metadata, without the stock producer, diagnostic tools or emulator adapters.

The runtime still assumes a POSIX host (`fcntl`, process tools), macOS-style default-route discovery, router DNS for one hostname, external `ssh`/`dig`, and a checkout-derived store unless `XS_STORE` is set. Build workflows additionally depend on Docker and tools such as `fdtput`; the latter is recorded after resolution rather than supplied by the loader build. Documented caches/store paths and sibling executable locations are tied to this development environment. The stock producer builds a mutable base-container tag and runs outside the `xs` CLI/kernel lease orchestration.

Define supported host platforms and explicit workspace, state, toolchain and device configuration. Verify the tool bundle and all required artifacts before an offline install starts. An installer should consume a complete bundle without sibling source checkouts, Docker or a live package mirror. Development build orchestration can still use those tools. Preserve direct-LAN operation.

Evidence: `pyproject.toml`, `unit.py:40,77`, `util/store.py:12`, `lease.py`, `image/package.py:93`, `delivery/flashroot.py:65`; stock `build.py` and `Dockerfile`; xz-linux `xz/src/xzk/{cli,store}.py`.

### F11 Priority 2 Reproducibility currently has different scopes

Services generates the FIT twice from the same staged inputs and compares bytes. That establishes envelope reproducibility. It does not establish reproducibility of the inputs.

The root builder documents that cpio inode/device fields vary between containers. The system-volume builder explicitly records `reproducible: false` because UUIDs and inode change times vary. The stock container base/dependency set is not fully pinned. The current published artifact hash is still valuable: exact bytes can be verified even when a rebuild produces another hash.

Record these scopes separately. Make final root inventories deterministic, pin the build environment, and test clean rebuilds at the producer level. If UBIFS byte reproducibility remains deferred, state that explicitly in the release manifest rather than inheriting the FIT's `reproducible: true` as a system-wide claim.

Evidence: `image/package.py:111`; zlktr-xz `zbuild/root.zig:405`, `zbuild/system.zig:37`, `tools/root_image.zig:293`; `stock/Dockerfile`.

### F12 Priority 2 Preflight and completion evidence are inconsistent

`xs package --plan` calls `load_spec()` and reads the loader contract. It does not check the selected tools, all final component reservations or generated FIT bounds. An oversized component can therefore pass the input plan and fail during generation. Some checks inherently need generated bytes, but all knowable input/tool/size prerequisites should be checked first and the distinction made explicit.

Package output files are replaced individually, not published as one complete immutable directory. A concurrent reader can encounter a new image with an old manifest; hash checking should refuse it, but this is avoidable transient failure. Existing packages can also be overwritten in place.

`xs load` confirms a changed boot ID and image/source command-line words, not the actual kernel release, root identity, supervisor version or application health. `xs deck` validates an ARM ELF prefix and observes a new PID/path, without a producer manifest, full ABI check or readiness/heartbeat confirmation. These are useful development success criteria but insufficient installer completion criteria.

Journal coverage is also narrower than the README claim of every operation/refusal: generic CLI refusals are printed without a common journal record. Some late cleanup/read-back failures can prevent a result file being written. Unify structured outcomes and preserve the primary failure and a durable recovery record.

Evidence: `cli.py:261,448`, `image/package.py:93`, `delivery/kexec.py:81`, `delivery/program.py:33,47`, `delivery/flashroot.py:201`, `delivery/slot.py:156`.

### F13 Priority 2 Qualification retains archived integration code

The services production package imports nothing of the archived deck project. The inspected xz-uboot emulator framework still snapshots/imports that project's monitor and NAND tooling and copies required built tools/fixtures. Its `tftp_put()` also constructs a TFTP manifest independently in the exported-tree format. Thus the larger system has not fully completed the archive boundary even though services itself has.

Move the necessary qualification interfaces to their current owners and consume one exported-tree contract. Keep deliberate fault-fixture generation distinct from the production path. This is sibling work, and the inspected xz-uboot files were actively changing; it should not be treated as an instruction to remove them from this checkout.

Evidence: xz-uboot `xzboot/emulator.py:51,60,106,157`, `xzboot/release.py`, and `xzboot/fit.py`.

### F14 Priority 3 There is targeted cleanup rather than evidence for a broad purge

| Item | Evidence and disposition |
|---|---|
| `bootenv.newest_saved()` | No caller found in the services tree; remove with any obsolete presentation path after checking intended external use |
| `loader.agrees()` / `partitions()` | Only test usage found for the partition-agreement path; the requirement is useful, so connect it to real admission rather than retaining test-only safety code |
| `probes/tftpget/tftpget.zig` | Standalone diagnostic with no found integration/build/test entry; document a continuing diagnostic purpose or retire it after comparing standard tools |
| `stock/build_kernel.sh` `RESUME` branch | Not exposed by `stock.build`, whose containers are ephemeral; verify any deliberate manual workflow before removing it |
| `stock/netconsole.py` | Documented diagnostic, not evidence of dead code merely because the main build does not invoke it |
| Stock shim, legacy module build, capture hooks | Active diagnostic implementation and tests; not redundant modern-boot formats |
| Recovery, utility, release, diagnostic | Legitimate different runtime policies; keep one assembly/contract system for them |
| Loader versus slot versus UBI writes | Distinct media invariants; keep specialized writers with common infrastructure |

No dead-code deletion was made during the audit. Finding a test reference is not proof of production use, and finding no static caller is not proof that a standalone command has no operator use.

## Documentation corrections

The docs are useful and unusually explicit about many NAND failure cases. The principal issue is synchronization across recent changes.

| Location | Current discrepancy | Needed correction |
|---|---|---|
| `docs/packaging.md:22` | Says `xs load` accepts and packages a TOML spec | Current CLI requires packaging first with a loader build |
| `docs/packaging.md:32` | Says application-only replacement awaits supervisor support | `xs deck` and the supervisor path override already exist |
| README catalog description | Says changed files are never served | Fix F1 and keep the guarantee, rather than weakening it silently |
| `docs/plan.md:19` | Says every producer handoff requires its manifest | Distinguish loader contracts from raw kernel/root/UBIFS inputs until F4 is implemented |
| `docs/plan.md` | Omits several current paths from its status inventory | Include deck replacement, flash-root provisioning, release without initrd and update limitations |
| `docs/boot-settings.md` and packaging | Describe one deployed slot order | Separate the deployed unit's known state from a bundle's loader-contract order; sibling A-first work is uncommitted |
| `stock/README.md:122` versus later sitting/cold-start references | Says neither route has booted stock on hardware | Reconcile against the exact physical records; do not infer a successful boot from a sitting plan |
| `bootenv.write()` refusal text | Sends the user to a utility image built from the archived deck project | Name the present kernel/root producers |
| Flash-root restore description | Says it refuses changed bad blocks | State the actual count-only test until backup/map admission is improved |
| FIT reproducibility language | Can be read as a whole-image-build guarantee | Name the layer and distinguish producer reproducibility |

Document one supported development flow, one installation/update flow, and one restoration flow, with machine-readable contracts as their source of parameter values. Keep physical observations dated and linked to exact artifact/source identities. The runbook must explain where config/data live and which commands erase them.

## Proposed ownership and contract design

Retain the current producer boundaries:

- **xz-linux** owns kernel compilation, configuration, DTBs, driver declarations and kernel manifests. `xzk build` remains the single modern-kernel producer; an umbrella command calls it rather than implementing another compiler path.
- **zlktr-xz** owns supervisor/deck, root file sets, libraries, `/etc/`, runtime configuration and persistent-data schemas. Initramfs and UBIFS are serializations of explicitly described trees.
- **xz-uboot** owns loader compilation, loader contracts and ROM/NAND encoding.
- **zlktr-services** owns release resolution, canonical FIT packaging/admission, catalog/export, device preflight, delivery/update/restoration transactions and their records.
- **xz-emu** owns the machine model. Qualification runs production bundles and production delivery code against it, with explicit emulated-target deltas.

Add one operator-facing orchestration entry point in `xs` for the complete workflow. It should call the established producers through declared executable/artifact interfaces. Its command names and schema are design work; they are not existing features.

Use two related records:

| Record | Known when | Required content |
|---|---|---|
| Resolved build plan / input lock | Before build or image generation | Source revisions/input digests, producer/tool versions, package pins, target/profile, loader/board/storage contract, root description, expected outputs, permitted target differences |
| Release manifest | After outputs exist, before publication/install | The input lock's digest; every artifact's role/path/size/hash; producer manifests; kernel/root/application compatibility; file inventory; tool bundle; expected runtime identity/health; qualification and recovery requirements |

Rebuilding an artifact cannot require knowing its output hash in advance. The pre-build lock pins what produces it; publication records the output hash; installation verifies that output against the release manifest before writing.

One versioned manifest family can have typed component records. It need not force kernel configs, device trees, POSIX filesystems and shell scripts into the same file format. TOML for authored inputs and JSON for resolved manifests is coherent. The current problem is independently authored policy and weakly connected schemas, not merely the existence of both formats.

For generated text, use typed descriptions and serializers for structured formats, literal files for static `/etc/` content and scripts, and a small shared renderer only where substitution is necessary. Do not add a general template engine just to replace a few strings. Avoid manually concatenating JSON/TOML and repeating boot/storage policy in Python, Zig, shell and docs. The producer's description should generate the file inventory as well as the image.

The resolved release should include at least:

| Area | Binding |
|---|---|
| Platform | Board identity/revision constraints, target and supported capabilities |
| Loader | Build/contract digest, boot file/config, boot order and permitted memory placement |
| Kernel | Producer manifest, version, config, System.map, DTBs, built-in driver audit and ABI expectations |
| Root | Initramfs or UBIFS kind, producer manifest, file inventory, supervisor/deck and shared-library hashes |
| NAND/storage | Partition map, page/erase/UBI geometry, volume sizes/names, immutable versus mutable policy |
| Persistent data | Config/application/library schema versions, migration and preservation rules |
| Delivery | Required recovery tools, allowed source states, write plan and post-write checks |
| Qualification | Exact artifact hashes, service/model versions, tested boot route and allowed target delta |
| Recovery | Required private backup contract and interruption/retry/rollback rules |

A public release bundle contains distributable components. A separate private installation record binds it to a controller and its original captures. Hash verification detects changed bytes; publisher authentication for distributed installers needs its own explicit trust policy, without assuming that this requires changing the current boot format.

## Emulator and controller acceptance

Parity should mean the same release definition, code, userspace contents, partition/volume semantics and delivery implementation. DTBs and any necessary drivers can differ according to a small declared target profile. Hardware-only electrical, display, timing and power-loss behavior still needs bounded physical checks.

Keep two test levels:

| Level | Appropriate checks | What it may claim |
|---|---|---|
| Component tests | Synthetic initramfs, direct kernel starts, mocks and parser/property tests | Logic, protocol and isolated runtime behavior |
| Release acceptance | Exact release artifacts; ROM → loader → exported FIT or NAND slot → real root → supervisor → deck | The named release's boot/delivery behavior on the named target/model |

Required integration cases are: first provision over stock; repeated system-only update with config/data unchanged; recovery entry from a running persistent system; interruption and resume at each persistent stage; kernel/root mismatch refusal; bad or missing backup refusal; TFTP corruption after selection; offline boot; rollback; complete stock restoration; and runtime identity/health confirmation. Qualify the exact installed wheel/bundle and its CLI as well as functions called by test adapters.

For paired hardware/emulator builds, compare kernel and root hashes where they are intended to match, compare normalized DTB differences against the allowlist, and bind both to one parent release. An emulator pass on a separately assembled test root must not substitute for that comparison.

## Refactoring sequence

| Stage | Work | Completion criterion |
|---|---|---|
| 1 Close admission gaps | F1–F3; strict FIT/UBIFS/root checks, complete loader-layout checks, manifest retention | Every accepted input form reaches the same validator; malformed/changed artifacts fail before serving or destructive work |
| 2 Connect producer contracts | Versioned input lock/release manifest, single storage contract, complete identities and inventories | One release resolves without guessing paths, copying constants or supplying unverified version text |
| 3 Separate lifecycle operations | Provision, data-preserving update, recovery entry, verified restore/rollback | Repeated updates preserve config/data; every interrupted stage has a demonstrated recovery path |
| 4 Finish release contents | Explicit release root; runtime compatibility/readiness; deterministic inventories | Release contains only declared files and reports the expected kernel/root/supervisor/deck identity |
| 5 Unify qualification | Exact bundle through production boot/delivery; target-delta assertions; current emulator ownership | Results identify what was tested and cannot qualify another root or stale source tree |
| 6 Package portable tooling | Explicit host config/state/tools, offline bundle, installed-package tests and runbooks | Fresh supported host can inspect/install/restore without the development checkout layout |
| 7 Remove superseded paths | Old constants, parsers, manual assembly commands and their exclusive tests/docs | Each replacement leaves one current implementation and documentation agrees with it |

Cleanup belongs in each replacement change, not in a deferred compatibility layer. Each stage has concrete acceptance criteria so that a replacement can be reviewed and its superseded path removed in the same change.

The strongest existing parts are the modern kernel producer, canonical FIT construction, bounded loader/slot writers, resource leases and production-code emulator adapters. The main unfinished part is the release lifecycle that connects them to the filesystem and persistent data. Preserve those strengths and refactor the contracts and lifecycle around them.
