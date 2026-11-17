# Captures from the stock program

What the stock program sends the unit's microcontrollers, recorded on the unit while the
owner works its controls: `tools/bench/stock_capture.py`. It reads from the unit and writes
only to the unit's RAM.

## What it needs

The unit running the **capture image**: the vendor's 3.0 kernel rebuilt with tracing and
four hooks, with a root in RAM that starts SSH and the tracing before the stock program.
The image's recipe is not in this tree yet (where it lives is the owner's decision,
2026-11-17); the tool here is the part every position can use once the image is selected
on the relay ([the unit's selection](tftp-server.md#the-units-selection)).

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

Each capture is text: `#` header lines (the label and what was done in the owner's words,
the image, the clock, what was left out, each core's buffer counts), then one line an
event with the trace's own clock in seconds and microseconds. A kernel log is saved beside
a `take`. Addresses of the unit are replaced before a capture is written on the host.
Captures are kept under the ignored `unit/bench` ([where captures go](README.md#where-captures-go)).

## Measured on the unit, 2026-11-16 and 2026-11-17

| What | Value |
|---|---|
| Events with everything recorded, stock program idle | about 12,000 a second |
| A window that fits the 64 MB a core the image sets | 30 s; 40 s filled it |
| Writing a full window out on the unit and copying it off | three to five minutes |
| A whole start | 908,649 events over 112.9 s, none undrained, SPI submissions numbered 1 to 421,815 with none missing (two starts measured, the second 909,088 events) |
| What the start drain leaves out, to keep up | the program's own copy of each frame it sends (the frame is recorded again on the wire) and the two ioctls made around every transfer; each capture's header says so |
| A stream of the power link | 30,016 lines in 20 s, arriving as made |
| The unit's first SSH answer on the image | from seconds to several minutes: its SSH server makes its host key at the first connection |

Not measured: how much of a stream is lost at a power cut after its last line.

## Limits

- One capture at a time, and one SSH session of anyone's through the relay while a stream runs.
- A `take` stops recording while the buffer is written out: there is a gap between
  captures, never inside one.
- `/var` on the image is 512 kB; captures on the unit are written to `/dev/shm`.
