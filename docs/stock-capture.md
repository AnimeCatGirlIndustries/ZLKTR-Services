# Captures from the stock program

What the stock program sends the unit's microcontrollers, recorded on the unit while the
controls are worked: `tools/stock_capture.py`. It reads from the unit and writes
only to the unit's RAM.

## What it needs

The unit running the **capture image**: the vendor's 3.0 kernel rebuilt with tracing and
four hooks, with a root in RAM that starts SSH and the tracing before the stock program.
The image is built from `stock/` and packaged as a FIT from the `package.toml` the build writes
([stock/README.md](../stock/README.md)); `xs load` starts it now, or `xs image add` and `xs select` give it
to the loader at the next power-on.

| Hook | Records |
|---|---|
| SPI controller | each transfer twice: at submission with the bytes sent, at completion with the bytes received; bus, chip select, speed, length, up to 512 bytes |
| subucom drivers | each frame the program hands a link driver; each ioctl |
| I2C core | each message on each adapter: address, flags, bytes written at submission, bytes read at completion |
| gpiodrv | each write of a line by the program |

The ready and request lines' edges are not recorded, and nothing before user space starts.
Bytes are the driver's, as handed to the SPI core, before the controller reverses each four.

## The three ways to take a capture

| Action | For | How it leaves the unit |
|---|---|---|
| `take start --drained` | The whole start. The image records it by itself from before the stock program until 120 s of uptime, draining the trace to its RAM disk as it is made | Copied off afterwards |
| `take LABEL --seconds N` | One step at the controls: recording is cleared, runs for N seconds, is written out on the unit, then copied off | Copied off afterwards |
| `stream LABEL --seconds N` | A step the unit may not survive (the power switch): only the power link and the gpiodrv writes, read from the trace pipe over SSH as they happen | As it happens; what reached the host before a power loss stays |

Each capture is text: `#` header lines (the label and what was done, in the taker's words,
the image, the clock, what was left out, each core's buffer counts), then one line an
event with the trace's own clock in seconds and microseconds. A kernel log is saved beside
a `take`. Addresses of the unit are replaced before a capture is written on the host.
Captures are kept under the ignored `unit/` of this checkout.

## Measured on the controller

| What | Value |
|---|---|
| Events with everything recorded, stock program idle | about 12,000 a second |
| A window that fits the 64 MB a core the image sets | 30 s; 40 s filled it |
| Writing a full window out on the unit and copying it off | three to five minutes |
| A whole start | 908,649 events over 112.9 s, none undrained, SPI submissions numbered 1 to 421,815 with none missing |
| What the start drain leaves out, to keep up | the program's own copy of each frame it sends (the frame is recorded again on the wire) and the two ioctls made around every transfer; each capture's header says so |
| A stream of the power link | 30,016 lines in 20 s, arriving as made |
| The unit's first SSH answer on the image | from seconds to several minutes: its SSH server makes its host key at the first connection |

Not measured: how much of a stream is lost at a power cut after its last line.

## Limits

- One capture at a time.
- A `take` stops recording while the buffer is written out: there is a gap between
  captures, never inside one.
- `/var` on the image is 512 kB; captures on the unit are written to `/dev/shm`.

## The stock screen

`uv run tools/stock_screen.py OUT.png` reads `/dev/fb0`, the panel's scan-out buffer (800 x 480,
RGB565), over SSH and writes it as a PNG. It prints how many distinct colours it holds, which tells a
blank screen from a drawn one. `--from CAPTURE` converts a buffer read earlier. Nothing is written on
the controller, so it takes no lease.

## The sitting

The one list of what is taken at the unit under the stock program, merged from zlktr-xz's control map
(`docs/components/deck/notes/prototype-plan.md`, "The sitting", P0) and the stock-image note in xz-linux
(`xz/docs/kernel/notes/stock-image.md`, "The sitting at the panel"). Those documents say why each row is
wanted; this one says how it is taken. This session drives it under the `unit` lease and schedules it with
Colin, who works the controls.

What it changes on the unit: the capture image started by the loader (`xs select`, a power cycle) or by a kexec
from a utility image (`xs load --stop-deck`). Nothing is written to NAND or the environment partition. The
capture root has no kexec, so the way back is `xs select` of a utility image, then `killall watchdog` on the
capture image: the watchdog resets the unit within 60 s and the loader fetches the selection (a power cycle
does the same). It needs the capture-root image built, packaged and booted once on the emulator first.

### One trip, with zlktr-xz's probe

The stock sitting and zlktr-xz's controls probe (`links-chart`, its controls plan) are one trip, in this
order, because a reset after the stock program leaves the jog boards as the stock program set them:

1. A power cycle straight into the selected zlktr utility image: the boards cold, nothing of stock before.
2. The probe's script, then zlktr-xz's `measure 2000`: whether our program reads the keys with no set-up
   frame of stock's.
3. Onto the capture image, by what step 2 showed:
   - every key changed under our program: `xs load --stop-deck` of the capture image from the zlktr image (a
     kexec; the stock program starts warm, its frames for the record), then this sitting;
   - a key never changed: `xs select` the capture image and a second power cycle (about 4 to 4.5 minutes of
     transfer), so the stock program starts cold and `take start --drained` holds each link's first frames:
     what our program must send. Then this sitting.
4. Back: `xs select` the zlktr image, `killall watchdog`.

Set-up: the stock program running as shipped and idle; a stick with two tracks of constant tempo (120.00
and 128.00 as stock analyses them). Every bus traced, the ioctl and GPIO hooks on, no filter (the tool
lifts the start's filters). Each row is `tools/stock_capture.py take LABEL --seconds 10 --note '…'`, the
label being the row's, the note what was done and what the screen shows, said by Colin as it happens.
`take start --drained` is copied off first. The first window's header says whether 10 s of every bus fits
the buffer; if it does not, windows shrink.

If the sitting is cut short, what comes first (zlktr-xz's ranking, as the stock-image note keeps it): part A,
then the start capture's cold-start frames of each link, then the rest of B in its order.

Throughout, not traced, over SSH: each playback stream's `hw_params`, `sw_params` and `status` from
`/proc/asound` at a few moments while a deck plays, and each stream's pointer and state once a second
against the SoC's clock, one line a state.

### A. The control map, each take twice

Each take is one control alone, from rest and back to rest, and is taken twice: the second is the held-out
repeat. A track is loaded on both decks and stopped before A2, and nothing else is set (no hot cue, no
loop), since B11a needs that state.

| # | Take | Action |
|---|---|---|
| A1 | rest | nothing touched |
| A2, A3 | PLAY, deck 1 then deck 2 | three presses a second apart; the deck starts and stops (this is also the stock-image note's 13: whether a play press writes to the mixer or the power link) |
| A4, A5 | CUE, deck 1 then deck 2 | three presses, each held a second |
| A6, A7 | jog top, deck 1 then deck 2 | a hand laid on and lifted, three times, not turned |
| A8 | jog deck 1 forwards | by the rim, one slow whole turn clockwise, a mark on the platter back where it began |
| A9 | jog deck 1 backwards | the same, the other way |
| A10 | jog deck 1 fast | spun as fast as a hand spins it, each way, then left to stop |
| A11 | jog deck 2 | one slow turn each way |
| A12, A13 | LOAD 1, LOAD 2 | three presses each |
| A14 | browse pressed | three presses, not turned |
| A15 | browse turned | five detents each way |

### B. The stock program's states

Order: B11a first, before anything is set; B11d before B11e; B11j while a deck plays; B14, then B11k, last.

| # | Window | For |
|---|---|---|
| B11a | each output state as it sits, deck 1 then deck 2: a track loaded and stopped, PLAY and CUE as they sit, the pads in hot cue mode with none set; the screen grabbed | UI/Interaction |
| B1 | both decks stopped | Timing |
| B2 | deck 1 playing the 120 track at tempo 0 | Timing |
| B3 | deck 1's tempo slider swept slowly to the top and back, then to the bottom and back; the tempo read off the screen at each end (zlktr-xz's take 16: which way is faster, and the range) | Timing, Mixer, control map |
| B4 | deck 1 held at a fixed offset | Timing |
| B5 | deck 2 playing the 128 track beside it; deck 2's SYNC on; MASTER from deck 1 to deck 2 (also B11g) | Timing, UI/Interaction |
| B6 | the mixer's AUTO against TAP, a few taps | Mixer |
| B7 | each beat effect on and off, its beat length changed; its tempo by tap if it has one | Timing, Mixer |
| B8 | DECK QUANTIZE on, a hot cue pressed while playing; off, the same | Timing, Mixer |
| B9 | a channel fader bottom to top; the crossfader end to end | Mixer |
| B10 | deck 1 stopped while deck 2 plays | Timing |
| B11b–j | the remaining output states, one window each, the screen grabbed in each: (b) CUE held at the cue point and let go, PLAY while paused; (c) playing; (d) hot cues A to H set one by one; (e) each pad mode; (f) a loop: IN, OUT, RELOOP or EXIT, back in; (h) MASTER TEMPO, SLIP, REVERSE on and off; (i) SHIFT held; (j) each channel's CUE, BEAT FX ON, the SOUND COLOR FX buttons, the level meters loud then quiet | UI/Interaction |
| B12 | the jog links' modes not in A, deck 1 then deck 2, each said aloud: a hand resting on top; a slow turn on top; a nudge on the rim forwards and back; vinyl mode off and the same turn | Audio/Deck (`deck.jog-path`) |
| B14 | not traced: the same track at +6 % with MASTER TEMPO off, on, off, a minute each; per-thread CPU and each thread's core and policy before and after each minute | Audio/Deck |
| B11k | the LED brightness and the screen backlight in stock's utility menu, least to most, the PWM's duty register read through `/dev/mem` at each backlight step; put back as found | UI/Interaction, `kernel.backlight` |

### C. Loads of their own, after the sitting

Each ends the program or the run, so each is its own `xs load`, on another day if need be:

| # | Load | Ends |
|---|---|---|
| C1 | the program stopped (`SIGSTOP`), then killed, the test sound playing, Colin listening for the mute; what stock's driver sends the power controller and the mixer | the program |
| C2 | shutdown by the power switch: `stream` of the power link, and the mixer's link too if the stream keeps up with both | the run |
