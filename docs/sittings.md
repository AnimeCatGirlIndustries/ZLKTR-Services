# Sittings at the unit

Trips to the unit with Colin at the controls, in their order. This session drives each under the `unit`
lease from its own shell; what each step reads and why is in the documents named.

## The first trip: the controls, the timing, the stock program

Before it: the zlktr utility image selected for TFTP (`xs list`), the capture image in the catalog
([stock-capture.md](stock-capture.md#the-sitting)). The order matters because a reset after the stock program
leaves the jog boards as the stock program set them.

1. A power cycle straight into the zlktr image: the boards cold, nothing of stock before. Check it:
   `xs unit status`, the supervisor's lines, `pidof deck`, the heartbeat's age, `free` and deck's VmRSS.
2. zlktr-xz's controls probe (`links-chart`: zlktr-xz `docs/components/deck/notes/controls-plan.md`, "The
   sitting's script"), then its `measure 2000`, both with deck held (`/run/deck.hold`, then TERM).
3. Onto the capture image, by what step 2 showed:
   - every key changed under our program: `xs load --stop-deck` of the capture image from the zlktr image (a
     kexec; the stock program starts warm, its frames for the record);
   - a key never changed: `xs select` the capture image and a second power cycle (about 4 to 4.5 minutes of
     transfer), so the stock program starts cold and `take start --drained` holds each link's first frames:
     what our program must send.
   Then the stock sitting ([stock-capture.md](stock-capture.md#the-sitting)), and with eth0 up the switch PHY's
   identity for emu: `tools/mii_read` staged to /tmp, `mii-read 0 2`, `mii-read 0 3`.
4. Back: `xs select` the zlktr image, `killall watchdog` (the capture root has no kexec).

## The second trip: a track loaded and played

On a zlktr root whose program joins LOAD and PLAY to the disk thread, built after the first trip charted their
rows (zlktr-xz says when). For zlktr-xz's file layer:

1. Two exFAT sticks, each with one WAV in its root that sorts first: 16-bit 44,100 Hz stereo of about 5
   minutes (about 53 MB); 24-bit 96,000 Hz stereo of about 5 minutes.
2. `cat /proc/meminfo`.
3. The first stick into socket 1; wait for the console's `is mounted at /run/stick/1`; then
   `echo 3 > /proc/sys/vm/drop_caches`.
4. LOAD on the left deck. Keep every console line starting `lane 0:` (the file, `ready N ms after it was
   asked, …`, and `the whole track resident N ms after it was asked: B bytes read, R kB/s`).
5. After the whole-track line: `cat /proc/meminfo` and
   `grep -E 'VmSize|VmRSS|VmLck' /proc/$(pidof deck)/status`.
6. PLAY; 10 s of play; whether the sound breaks, in Colin's words.
7. The same with the second stick, after `drop_caches` again.

Steps 4 and 6 move to the first trip if the controls' session binds LOAD's and PLAY's rows from the probe's
log on the spot.
