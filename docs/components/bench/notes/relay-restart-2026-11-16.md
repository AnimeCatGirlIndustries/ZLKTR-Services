# The relay restarted during a publication, 2026-11-16

A publication of a 33 MB image restarted the relay and left a truncated file under a
published name. Nothing else on it was damaged. The cause is inferred: the relay's log is
in RAM and went with the restart.

## What happened

| Local time | Event |
|---|---|
| about 12:20 | First `deploy.py --publish` of a 32.9 MB TFTP-only image. Staging and `install.sh` completed; the tool's read-back of the relay timed out at 30 s (hashing four 33 to 35 MB images on the router takes about 27 s without the new one) and it reported the publication not complete. Its stage, a whole copy of the publication, stayed in the relay's RAM, as every stage did then. A dry run afterwards read the new file with the right hash |
| about 12:40 | Second `--publish`, with the read limit raised. It put a second 33 MB stage in RAM beside the first, and `install.sh`, which then copied every file every time, wrote the 33 MB image over itself. The relay stopped answering during that copy |
| about 12:44 to 12:50 | The relay away, about six minutes; it returned with an uptime of seven minutes. The TFTP service started by itself; the fixed bench address was there; the selection was unchanged |
| 12:52 | Found by hashing every served file against its name: the new image was 2,469,888 bytes, owned by root, mode 0600, and the service refused to serve it. Every other file was whole. The truncated file was removed |
| 12:52 to 13:12 | Third `--publish` with the corrected install and one stage: installed, read back, a whole transfer checked; then the selection. Verified by hash on the relay after a flush with its file cache dropped |

Both mainline slot images and the captured stock kernel survived by the order of the copy
loop: the restart came while the loop was on the first large file it reached.

## What was wrong and what changed

- **`install.sh` copied every file on every run**, over the served names. It now leaves a
  file that is already there alone, writes a new one beside its name, flushes, and renames
  it; a copy that dies leaves no part of a file under a published name
  (`tests/e2e/relay_tftp/install_check.py`).
- **A stage was never removed**, so a second publication staged beside the first.
  `deploy.py` now removes its stage whatever the outcome, and refuses to stage when one is
  already there or when the relay's available memory is less than the stage and a margin.
- **The read-back limit** allowed for the first publications' few megabytes, not for a
  root of 35 MB images hashed on the router.
- **A dry run's "same" is read through the relay's file cache**: it does not show that a
  file reached flash. After a publication the files are flushed, and a check that matters
  drops the cache first.

The relay is the owner's router: a restart of it is an outage of his network. A publication
that fails is not retried without looking at the relay's memory and its `/tmp` first.

## Later

Three more restarts followed on 2026-11-17, one of them the owner's own; none repeats this
one's cause: [the restarts of 2026-11-17](relay-restarts-2026-11-17.md).
