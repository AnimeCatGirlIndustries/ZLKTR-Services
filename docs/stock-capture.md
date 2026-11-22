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
