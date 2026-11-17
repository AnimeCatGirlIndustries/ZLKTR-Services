# The relay restarted four more times, 2026-11-17

The relay went away four times in twelve hours after [the restart of
2026-11-16](relay-restart-2026-11-16.md). The last was the owner's own restart. The cause
of the other three is not established. This note puts the five timelines side by side, says what each leaves open, and proposes one change to the tools for the owner to
decide. Nothing on the relay was changed to investigate.

## The five restarts

| When (local) | What was running through it | What was not | How it is known |
|---|---|---|---|
| 2026-11-16, about 12:44 | A second publication: two 33 MB stages in its RAM and a 33 MB copy onto flash | No TFTP read of a large file | [The earlier note](relay-restart-2026-11-16.md) |
| Between 2026-11-16 23:41 and 2026-11-17 06:31 | Nothing of ours, as far as any position knows. The unit was running our 7.x utility image | No publication, selection or transfer | The TFTP service's process id: it is in the same narrow range after every start of the relay, and it differed between the two reads |
| 2026-11-17, about 06:38 | `deploy.py --select`, about seven minutes into its fetch of the selected 35 MB image back over TFTP to the bench computer; another position's SSH through the relay to the unit, minutes before | No stage in RAM (a selection copies nothing to the relay) | The relay reported its uptime afterwards |
| 2026-11-17, about 10:36 | The unit had just been power-cycled by the owner and was starting; nothing of ours was running on the relay. The unit's boot fetch of the selected 35 MB image would have begun within seconds | No publication or selection | The relay reported eight minutes of uptime at 10:44:30; its preserved console, below |
| 2026-11-17, about 10:50 | The owner restarted it by hand and unplugged the USB cable between the unit and the relay | | The owner; nine minutes of uptime at 10:59 |

The 10:36 restart is the one with a record. From 10:35:50 the relay's console shows the
unit being power-cycled by the owner: the unit's USB side (a three-port hub and a USB
network adapter, on the relay's USB port) and its Ethernet link went away; eight seconds
later the hub returned and the adapter registered as a network interface on the relay.
The console's last line is under a second after that, at 10:36:01. The relay kept that
console across the restart (`/sys/fs/pstore/console-ramoops-0`); it holds no
panic, fault, watchdog or out-of-memory text, and 221 of its 8,180 bytes are altered, as a
log kept in RAM is after the supply is interrupted. The relay is set to restart three
seconds after a kernel fault, and a fault would have left its text there.

## What each leaves open

- **A long TFTP read is not shown to be the cause.** The same fetch-back of a 33 to 37 MB
  image completed five times on the evening of 2026-11-16, and the unit fetched such an
  image over TFTP four times that evening, with the relay up for ten hours. One restart
  fell inside such a read, one as the unit's own fetch was about to begin or had just
  begun, one with nothing running.
- **The USB cable between the unit and the relay** was unplugged by the owner at about
  10:50. The 10:36 restart came within a second of the unit's USB network adapter
  appearing on the relay, which is the nearest thing to a trigger in any of the records.
  But the cable had been connected since the unit arrived, through every clean boot of the
  evening before, so it is not the cause by itself. The one reset of the unit since (the traced press of the power
  switch, about 11:23) left the relay up. One reset is not a result.
- **The relay's own log** is in RAM and does not survive a restart, and `logread` did not
  return within 90 s on two reads after the 06:38 restart. The preserved console is the
  only record that crosses a restart, and it holds only the last few kilobytes.

## What a restart damaged

The selection's record, `xdj/boot.json`, was empty after the 06:38 restart: the selection
writes it by rename but does not flush it, and the relay went down before it reached
flash. The selected image itself was right (the hard link was on flash; its hash,
computed on the relay, matched). The unit reads only `boot.img`; the tools read the record.

## Proposed, for the owner to decide

1. **Check a publication and a selection on the relay, not through it.** Replace the
   fetch of the whole image back over TFTP with the image's hash computed on the relay
   (six seconds for 35 MB, measured 2026-11-17) and a TFTP read of the first block, which
   shows the service answers for that name. It removes the one long transfer the tools
   make, and takes about sixteen minutes off each publication and each selection of a
   3.0 image. What it gives up: proof that the whole file crosses the relay's TFTP path to
   a client, which the unit's own fetch and checksum give at every boot.
2. **Flush the selection's record** before the tool reports it written, as `install.sh`
   flushes each image.
3. **Read the preserved console after any restart**, before anything else is run on the
   relay: it is overwritten by the next one.
