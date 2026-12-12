# Sittings at the unit

Trips to the unit with Colin at the controls, in their order. Whichever session drives one does it under
the `unit` lease with `xs`; what each step reads and why is in the documents named. A trip's logs and captures are
raw unit data and are never committed; what was found is stated here.

| Date | Who | What it found |
|---|---|---|
| 2026-11-23, 21:17 to 23:00 | Colin at the unit, the planning session relaying, the services session driving | zlktr booted on the unit by TFTP for the first time. The links chart: every deck control charted, PLAY and LOAD validated by repeat and bound. `measure 20000`: exit status 0. `measure load` at 44.1 kHz and 96 kHz. After a power cycle onto zlktr-utility-939c14fd1b2e (PLAY and LOAD bound): LOAD, PLAY and pitch heard clean on both decks, with a slight click at PLAY's start. Not done: the stock part, a 10-minute run of both decks, Colin's on-the-beat call, a photograph |
| 2026-11-24 | the services session, Colin at the unit | The stock cold start on stock-capture-9d49ec8dab9a: the first 3.0 start on the unit, its whole start captured (`take start --drained`); the LAN switch's PHY identity by mii-read, registers 2 and 3 at address 0: `0x001c:0xc860` |

## The first trip: the controls, the timing, the stock program

Before it: the zlktr utility image selected for TFTP (`xs list`); an exFAT stick with one WAV of a few
minutes named `0 tone.wav` (another with a 24-bit 96 kHz WAV if Colin has one); the capture image in the catalog
([stock-capture.md](stock-capture.md#the-sitting)). The order matters because a reset after the stock program
leaves the jog boards as the stock program set them.

1. A power cycle straight into the zlktr image: the boards cold, nothing of stock before. Check it:
   `xs unit status`, the supervisor's lines, `pidof deck`, the heartbeat's age, `free` and deck's VmRSS.
2. zlktr-xz's controls probe (`links-chart`: zlktr-xz `docs/components/deck/notes/controls-plan.md`, "The
   sitting's script"), then its `measure 20000` (built from zlktr-xz's main on the day), both with deck held (`/run/deck.hold`, then TERM). `measure` runs from inside
   the application's group, which its decks' readings need (core 3 at SCHED_FIFO 80, 60 MiB locked):
   `xs unit ssh -- sh -c 'echo $$ > /sys/fs/cgroup/rt/cgroup.procs; exec /tmp/measure 20000' 2>&1`. About 5
   minutes: the sinc session's 22 lines, then the deck thread session's 9 `turn` lines; every line whole to
   both, with the exit status.
   Then, deck still held, `measure load` for the files session: an exFAT stick in socket 1 whose root holds one
   WAV of a few minutes named to sort first (`0 tone.wav`); it starts its own disk thread, drops the page cache
   and loads the file into a lane. Every `measure:` and `disk:` line and the exit status; again with a 24-bit
   96 kHz WAV, and another make of stick, if there is time.
   If the probe's log is plain (each of PLAY and LOAD one bit, set while down, on one link, the same in the
   repeat), both jog links answered at its step 2, and zlktr-xz has a root whose program joins its start,
   the second trip comes here: about 30 to 45 minutes while zlktr-xz writes and merges the rows and publishes a
   root, packages it and `xs load`s the unit onto it; then the second trip's steps. Decided from the log at the sitting; otherwise straight to step 3.
3. Onto the capture image, by what step 2 showed:
   - every key changed under our program: `xs load` of the capture image from the zlktr image (a
     kexec; the stock program starts warm, its frames for the record);
   - a key never changed: `xs select` the capture image and a second power cycle (about 4 to 4.5 minutes of
     transfer), so the stock program starts cold and `take start --drained` holds each link's first frames:
     what our program must send.
   Then the stock sitting ([stock-capture.md](stock-capture.md#the-sitting)), and with eth0 up the switch PHY's
   identity for emu: `tools/mii_read` staged to /tmp, `mii-read 0 2`, `mii-read 0 3`.
   The 3.0 FEC driver can lose its DHCP offers in a race at link-up, and the stock program tries DHCP once,
   then takes 169.254.0.1 for good; the capture root's rescue then asks DHCP itself every 10 s and adds the
   lease beside it, so the image answers by name a little later than usual (the console says which it was:
   `capture: dhcp rescue not needed` or `capture: the factory took 169.254…, asking DHCP myself`). If it
   still never answers, that looks like a failed boot but may not be one. After a kexec, a power cycle returns the
   unit to the selected image; after a power cycle into the capture image, `xs select` the zlktr image first.
4. Back: `xs select` the zlktr image, `killall watchdog` (the capture root has no kexec).

## The second trip: a track loaded and played

On a zlktr root whose program joins LOAD and PLAY to the disk thread, built after the first trip charted their
rows (zlktr-xz says when). For zlktr-xz's file layer:

1. Two exFAT sticks, each with one WAV in its root that sorts first: 16-bit 44,100 Hz stereo of about 5
   minutes (about 53 MB); 24-bit 96,000 Hz stereo of about 5 minutes.
2. `cat /proc/meminfo`.
3. The first stick into the panel's USB 1 (the socket nearest the screen); wait for the console's `is mounted
   at /run/stick/…` line (the program's socket names follow the panel's labels from zlktr-xz's change on); then
   `echo 3 > /proc/sys/vm/drop_caches`.
4. LOAD on the left deck. Keep every console line starting `lane 0:` (the file, `ready N ms after it was
   asked, …`, and `the whole track resident N ms after it was asked: B bytes read, R kB/s`).
5. After the whole-track line: `cat /proc/meminfo` and
   `grep -E 'VmSize|VmRSS|VmLck' /proc/$(pidof deck)/status`.
6. PLAY; 10 s of play; whether the sound breaks, in Colin's words.
7. The same with the second stick, after `drop_caches` again.
8. For zlktr-xz's screen: a track playing on each deck for a few minutes, so both lanes scroll; then the last
   `draw: frames N, refreshes repeated N, periods late N, frames refused N, reads missed N, commands dropped N;
   the longest: painting N us, submit N us, commit N us, commit to shown N us[, waveform rows written in a frame
   N]` line of the console, twice: once both decks are loaded and playing, and again a few minutes later with
   no load or jump between. Its longest times and rows are since the start, so a load's frame sets them (about
   1,700 rows); the lanes' partial writes work if refreshes repeated is the same in both lines (2026-11-23,
   before them: 15 repeated once both lanes scrolled). And a
   photograph of the panel if Colin takes one (the first thing of ours drawn on the unit's own screen). And
   Colin's sentence on whether the waveform's scroll and the amber mark on the whole-track strip move on the
   beat as the sound is heard: on the beat, visibly ahead, or visibly behind.
9. For the deck thread session (DM3): both decks loaded and playing for ten minutes, the sliders moved and a
   stick being read; then the last `deck: deck-N: underruns …` line of each deck (a deck with none had nothing
   go wrong) and, on a root that logs them, the `deck-N: cuts: …` lines.
10. For zlktr-xz's jog plan: how many counts a jog turns in one whole turn (JQ1: a mark on the platter, one slow
   turn by the rim each way), and Colin's words on the wheel's feel (J5: hold, nudge, scrub, and brake and start
   from VINYL SPEED ADJUST).
11. For zlktr-xz's menu and network: MENU and the browse press charted with the probe (two marks); whether the
   jogs' own displays show our frames (Colin's words); whether the unit's network passes multicast (the deck's
   announcement seen from Colin's Mac: `dns-sd -B _zlktr._tcp`); and, with Colin's own `zlktr serve` up, a
   pairing from the deck's menu and a LOAD from the desktop's library. These need the deck's identity: the
   supervisor writes `/run/deck.identity` at boot from the env partition; check it only with
   `test -s /run/deck.identity && ! grep -q missing /run/deck.identity` (it holds the unit's address and serial:
   never print it into a log or a message). Once the deck serves, its `net:` lines name the port and the
   announcement. It needs a file of at least eleven
   minutes sorting first on the stick (a tone, or a real track at 44.1 or 48 kHz); on 2026-11-23 the only files
   were 180 s tones and both decks ran to the end. Colin's word on the click at PLAY: leave the cut as it is.

It runs inside the first trip instead, after its step 2, when the conditions written there hold.

## A library read over the network (9P), no hands at the controls

For zlktr-xz's files session: the unit reads a file from this Mac's desktop server through the deck's own
session code, and says what it costs. Any time the unit runs a zlktr image; deck need not be held.

1. Colin starts the server on his Mac himself, listening on the network, and says when it is up, with its code
   and library: zlktr-desktop's `zlktr` (main 9cd5ba2 or later), `zlktr serve --root <a folder with a few minutes
   of WAV> --port 5640 --code <six digits> --listen-any --i-know-it-is-unsealed`, allowing it at macOS's prompt.
   Unsealed: the home network only, for the length of the run. It serves one connection at a time. No tunnel.
2. On the unit, under the `unit` lease: the `peer-read` probe (zlktr-xz branch `peer-volume`, static ARM, its
   SHA-256 checked against the files session's) staged to /tmp. Each run a fresh `peer-read` after the last
   exits, every `peer-read:` line and the exit status:
   1. `peer-read <this Mac's address>:5640 <code>` (64 KiB messages, the unit quiet);
   2. the same with `--msize=131072`;
   3. run 1 again with both decks loaded and playing (a page's read under load);
   4. `--seconds=120`, Colin pulling a cable about halfway and plugging it back: it should end "the session
      ended during the spread (…): N ms after the last read that was answered".
3. Stop the server.

If there is time, the same with the Mac on Wi-Fi rather than a cable.
