# Controller verification

Arrange one operator and one person or session directing the trial. Get explicit
authorization for the exact hardware actions. Reserve the [unit lease](../AGENTS.md#leases-and-live-installations)
for the trial. A host test, emulator run or lease alone grants no hardware access.

## Prepare

- Define the behavior under test, expected observation, time limit and stop condition.
  Record the software revisions, image hashes, existing boot selection and recovery path.
- Verify the intended build started before asking for input. After power-on, confirm
  a fresh uptime and the selected image. For stock observations follow the
  [stock capture procedure](stock-capture.md).
- Give the operator one action at a time and state when recording is active. Mark each
  action in the capture. Avoid repeating a completed action unless the evidence failed.

## Choose the affected checks

| Area | Observation |
|---|---|
| Controls | Record the control, direction, press and release times, and corresponding decoded events. Distinguish the jog rim, touch, wheel LEDs and LCD. |
| Audio | Identify deck, track, sample rate and elapsed time. Record any interruption or click at PLAY, cue, pitch change or track end. For a sustained test choose a track longer than the trial. |
| Display | Compare the expected waveform, position marker and control state with the panel during playback and seek. |
| Network | Check discovery, pairing, reads and recovery separately. Verify identity is present without printing its contents. |

## Finish

Restore the agreed selection and verify it. Release the lease. Preserve logs and
captures privately with timestamps, input revisions and observed results.
Separate operator observations from instrument readings. Put reproducible findings
and material limits in the owning specification.
