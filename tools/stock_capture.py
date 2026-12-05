#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Take bus captures from the stock 3.0 capture image on the unit (the observation kernel's hooks), one file a step.

    uv run tools/stock_capture.py status
    uv run tools/stock_capture.py take start --whole     # what the buffer holds since the early step
    uv run tools/stock_capture.py take LABEL --seconds 10 [--note 'what was done']
    uv run tools/stock_capture.py stream LABEL --seconds 60 [--note '...']   # as it happens, for a run that ends in a power-down

Everything on the unit is in RAM (/dev/shm/capture); nothing touches flash. A capture is the kernel's trace text:
one line an event, bytes in hexadecimal as the driver handed them to the SPI core (before the controller's
reversal of each four bytes), with a header saying what took it and whether anything was dropped.
Events (xz_observe.h): xz_bus kind 0 SPI transfer (phase 0 sent, 1 received; bus and endpoint are the SPI bus
and chip select), kind 1 I2C message, kind 2 a frame the application handed the subucom driver; xz_config a
subucom ioctl; xz_gpio a gpiodrv write. The ready and request lines' edges are not recorded.
The image, the form of a capture and what was measured: docs/stock-capture.md.
"""
import argparse
import gzip
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from xzii_services import unit
from xzii_services.util.store import REPOSITORY


def emulated_ssh(port):
    """The ssh line to an emulated machine whose SSH port is forwarded to this computer."""
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=20', '-o', 'LogLevel=ERROR', '-o', 'StrictHostKeyChecking=no',
            '-o', 'UserKnownHostsFile=/dev/null', '-p', str(port), 'root@127.0.0.1']


MAC = re.compile(r'([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}')
ADDRESS = re.compile(r'(xzii\.utility\.address|xzii\.utility\.mac|fec_mac)=\S+')
TRACE = '/sys/kernel/debug/tracing'
# On the unit: stop recording, write the header and the buffer, start again empty. $1 label, $2 whole or window.
DUMP = f'''set -eu
t={TRACE}; d=/dev/shm/capture; mkdir -p $d
echo "$1 end: $2" > $t/trace_marker
echo 0 > $t/tracing_on
{{
  echo "# label: $1"
  echo "# what was done: $2"
  echo "# buffer: $(cat $t/buffer_size_kb) kB a core, not overwritten when full"
  echo "# image: $(cat /etc/observe/build-id)  kernel: $(uname -r)  uptime: $(cut -d' ' -f1 /proc/uptime)"
  echo "# clock: $(cat $t/trace_clock)  (the bracketed one; seconds.microseconds)"
  echo "# bytes: as the driver handed them to the SPI core, before the reversal of each four bytes"
  echo "# devices: $(ls /dev | grep subucom | tr '\\n' ' ')"
  for c in $t/per_cpu/cpu*; do echo "# $(basename $c): $(tr '\\n' ' ' < $c/stats)"; done
  cat $t/trace
}} | gzip -1 > $d/$1.trace.gz
dmesg | gzip -1 > $d/$1.dmesg.gz
echo > $t/trace
echo 1 > $t/tracing_on
ls -l $d/$1.trace.gz $d/$1.dmesg.gz | awk '{{print $5, $NF}}'
'''
BEGIN = f'echo > {TRACE}/trace; echo 1 > {TRACE}/tracing_on; echo "$1 begin: $2" > {TRACE}/trace_marker; echo "xzii capture: $1 begin: $2" > /dev/kmsg'
# For a run that ends in a power-down (the switch off): only the power controller's link (SPI bus 3, chip select
# 0, both phases) and the gpiodrv writes, so the reader keeps up; then the trace pipe itself, read over SSH as it fills.
STREAM_ON = f'''set -eu
t={TRACE}
echo 0 > $t/tracing_on
echo 'bus == 3 && endpoint == 0' > $t/events/xz_observe/xz_bus/filter
echo 0 > $t/events/xz_observe/xz_config/enable
echo > $t/trace
echo 1 > $t/tracing_on
echo "$1 begin: $2" > $t/trace_marker
echo "xzii capture: $1 begin: $2" > /dev/kmsg
echo "# image: $(cat /etc/observe/build-id)  kernel: $(uname -r)  uptime: $(cut -d' ' -f1 /proc/uptime)"
echo "# clock: $(cat $t/trace_clock)  (the bracketed one; seconds.microseconds)"
'''
STREAM_OFF = f'''t={TRACE}
echo "$1 end" > $t/trace_marker
echo 0 > $t/tracing_on
echo 0 > $t/events/xz_observe/xz_bus/filter
echo 1 > $t/events/xz_observe/xz_config/enable
echo > $t/trace
'''
STATUS = f'''uname -r; cut -d' ' -f1 /proc/uptime; grep -E 'MemTotal|MemAvailable' /proc/meminfo
echo tracing_on $(cat {TRACE}/tracing_on) buffer_kb $(cat {TRACE}/buffer_size_kb)
for c in {TRACE}/per_cpu/cpu*; do echo "$(basename $c): $(grep -E 'entries|overrun|dropped' $c/stats | tr '\\n' ' ')"; done
ps | grep -E '[r]bp|[p]rogressbar|[e]db_streamd' | head -5; ls -l /dev/shm/capture 2>/dev/null | tail -20'''


def redact(text):
    return MAC.sub('<mac>', ADDRESS.sub(r'\1=<redacted>', text))


def span(events):
    """The trace clock of the first and the last event line, as far as each carries one."""
    return [float(m.group(1)) for m in (re.search(r' (\d+\.\d{6}): ', line) for line in (events[:1] + events[-1:])) if m]


def counts(lines):
    """What a capture's text holds: its event lines, the header lines worth showing, and the bus events by
    kind, bus, endpoint and phase."""
    events = [line for line in lines if not line.startswith('#')]
    by_bus = {}
    for line in events:
        found = re.search(r'kind=(\d) seq=\d+ bus=(\d+) endpoint=(\d+) phase=(\d)', line)
        if found:
            key = 'kind{} bus{} endpoint{} phase{}'.format(*found.groups())
            by_bus[key] = by_bus.get(key, 0) + 1
    return {'events': len(events), 'by_bus': by_bus,
            'header': [line for line in lines if line.startswith('# ') and ('cpu' in line or 'image' in line or 'buffer' in line)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('status', 'take', 'stream'))
    parser.add_argument('label', nargs='?')
    parser.add_argument('--whole', action='store_true', help='take what the buffer already holds (the start), with no new window')
    parser.add_argument('--drained', action='store_true', help='take the start capture the image drained to its RAM disk by itself')
    parser.add_argument('--seconds', type=float, default=10)
    parser.add_argument('--note', default='')
    parser.add_argument('--out', type=Path, default=REPOSITORY / '.tmp' / f'stock-capture-{time.strftime("%Y%m%d")}')
    parser.add_argument('--emulated', type=int, metavar='PORT', help='an emulated machine of this host instead of the unit')
    args = parser.parse_args()
    # the image's SSH server makes its host key at the first connection: a long wait for the banner
    line = emulated_ssh(args.emulated) if args.emulated else unit.ssh()
    ssh = [word if word != 'ConnectTimeout=8' else 'ConnectTimeout=60' for word in line]

    def remote(script, *words, timeout=180, binary=False):
        result = subprocess.run(ssh + ['sh', '-s', '--'] + [shlex.quote(word) for word in words], input=script.encode(), capture_output=True, timeout=timeout)
        if result.returncode:
            sys.exit('unit: ' + redact(result.stderr.decode(errors='replace'))[-400:])
        return result.stdout if binary else result.stdout.decode()

    if args.action == 'status':
        print(redact(remote(STATUS)))
        return 0
    if not args.label or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', args.label):
        parser.error('a label of lower-case letters, digits and hyphens')
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f'{args.label}.trace.gz'
    if target.exists():
        parser.error(f'{target} is there: another label')
    if args.action == 'stream':
        # the file on the host is written as the lines arrive, so what reached it before a power loss stays
        target = args.out / f'{args.label}.stream.txt'
        if target.exists():
            parser.error(f'{target} is there: another label')
        head = remote(STREAM_ON, args.label, args.note)
        reader = ssh[:1] + ['-C', '-o', 'ServerAliveInterval=2', '-o', 'ServerAliveCountMax=3'] + ssh[1:]
        with target.open('w') as out:
            out.write(f'# label: {args.label}\n# what was done: {args.note}\n'
                      '# streamed as it happened: SPI bus 3 chip select 0 (both phases) and the gpiodrv writes only; '
                      'the last moments before a power loss are not in it\n'
                      '# bytes: as the driver handed them to the SPI core, before the reversal of each four bytes\n' + redact(head))
            out.flush()
            process = subprocess.Popen(reader + [f'cat {TRACE}/trace_pipe'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            started, count, last = time.monotonic(), 0, time.monotonic()
            print(f'streaming "{args.label}" for up to {args.seconds:g} s: go', flush=True)
            import select
            try:
                while time.monotonic() - started < args.seconds and process.poll() is None:
                    if select.select([process.stdout], [], [], 0.5)[0]:
                        chunk = process.stdout.read1(65536)
                        if not chunk:
                            break
                        out.write(redact(chunk.decode(errors='replace')))
                        out.flush()
                        count += chunk.count(b'\n')
                        last = time.monotonic()
            finally:
                early = process.poll()
                process.kill()
                if early not in (None, 0):
                    print('the reader ended by itself:', redact(process.stderr.read().decode(errors='replace'))[-300:], flush=True)
            out.write(f'# stream ended after {time.monotonic() - started:.1f} s on the host; {count} lines; '
                      f'last line arrived {time.monotonic() - last:.1f} s before the end\n')
        print(f'{count} lines in {target}')
        ended = subprocess.run(ssh + ['sh', '-s', '--', shlex.quote(args.label)], input=STREAM_OFF.encode(), capture_output=True, timeout=60)
        print('the unit still answers: tracing stopped, filters removed' if ended.returncode == 0 else 'the unit does not answer now')
        return 0
    if args.drained:
        while 'done' not in remote('ls /dev/shm/capture/start.done 2>/dev/null || cut -d. -f1 /proc/uptime'):
            time.sleep(5)
    elif not args.whole:
        remote(BEGIN, args.label, args.note)
        print(f'recording "{args.label}" for {args.seconds:g} s: go', flush=True)
        time.sleep(args.seconds)
    if not args.drained:
        print(remote(DUMP, args.label, args.note, timeout=1200).strip())
    for kind in ('trace', 'dmesg'):
        data = subprocess.run(ssh + [f'cat /dev/shm/capture/{args.label}.{kind}.gz'], capture_output=True, timeout=1800, check=True).stdout
        text = redact(gzip.decompress(data).decode(errors='replace'))
        if kind == 'trace':
            lines = text.splitlines()
            events = [line for line in lines if not line.startswith('#')]
            stamps = span(events)
            covers = round(stamps[-1] - stamps[0], 3) if stamps else 0
            text = f'# covers: {covers} s, from {stamps[0] if stamps else 0} to {stamps[-1] if stamps else 0}; {len(events)} events\n' + text
            if any(line.startswith('# left out') for line in lines):
                text = ('# NOTE: kind 2 is the application\'s own copy of each frame it sends; it was not recorded in this capture. '
                        'Its absence does not mean the application sent nothing: the frames are here as kind 0 phase 0.\n') + text
        (args.out / f'{args.label}.{kind}.gz').write_bytes(gzip.compress(text.encode(), mtime=0))
        if kind == 'trace':
            summary = {'label': args.label, 'note': args.note, 'whole': args.whole or args.drained,
                       'seconds': None if args.whole or args.drained else args.seconds, 'covers_seconds': covers} | counts(lines)
            (args.out / f'{args.label}.json').write_text(json.dumps(summary, indent=2) + '\n')
            print(json.dumps(summary, indent=1))
    remote(f'rm -f /dev/shm/capture/{args.label}.trace.gz /dev/shm/capture/{args.label}.dmesg.gz')
    return 0


if __name__ == '__main__':
    sys.exit(main())
