"""Does a 3.0 kernel get through the Galcore driver's init on the emulator?  Run from the main checkout.

Starts the image through the captured U-Boot, stops at gpu_init's entry, then waits for its return.
On a time-out it halts the machine and says where every core is (by the symbol table), and dumps the
tail of the kernel's own log buffer.
"""
import argparse, bisect, json, socket, struct, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from emulator import launch
from unit_capture.stock_boot.uboot_cpu import BootCPU

p = argparse.ArgumentParser()
p.add_argument('--image', type=Path, required=True)
p.add_argument('--environment', type=Path, required=True)
p.add_argument('--symbols', type=Path, required=True, help='System.map or a captured /proc/kallsyms')
p.add_argument('--commands', nargs='+', required=True)
p.add_argument('--out', type=Path, required=True)
p.add_argument('--seconds', type=int, default=240)
a = p.parse_args()
syms = []
for line in a.symbols.read_text().splitlines():
    f = line.split()
    if len(f) >= 3:
        syms.append((int(f[0], 16), f[2]))
syms.sort()
addr = {n: v for v, n in syms}
keys = [v for v, _ in syms]
def where(pc):
    i = bisect.bisect_right(keys, pc) - 1
    return f'{syms[i][1]}+0x{pc - syms[i][0]:x}' if i >= 0 else hex(pc)
rec = {'image': str(a.image)}
cpu = BootCPU(launch.QEMU, Path('unit/bench/boot-rehearsal/capture-final/u-boot.bin'), a.environment.read_bytes()[:0x20000], a.out / 'cpu', a.image)
try:
    r = cpu.remote
    for c in a.commands[:-1]:
        if cpu.command(c) not in (0, 1):
            raise RuntimeError(c)
    r.breakpoint(addr['gpu_init'])
    cpu.start_command(a.commands[-1])
    r.sock.settimeout(a.seconds)
    t = time.monotonic()
    regs = r.resume()
    rec['reached_gpu_init'] = regs[15] == addr['gpu_init']
    rec['seconds_to_gpu_init'] = round(time.monotonic() - t, 1)
    ret = regs[14]
    r.breakpoint(addr['gpu_init'], False)
    r.breakpoint(ret)
    t = time.monotonic()
    try:
        regs = r.resume()
        rec['gpu_init_returned'] = regs[15] == ret
        rec['gpu_init_result'] = struct.unpack('<i', struct.pack('<I', regs[0]))[0]
        rec['seconds_in_gpu_init'] = round(time.monotonic() - t, 1)
    except (socket.timeout, TimeoutError):
        rec['gpu_init_returned'] = False
        rec['seconds_waited'] = a.seconds
        r.sock.settimeout(15)
        r.sock.sendall(b'\x03')
        r.receive()
        pcs = []
        for thread in (1, 2, 3, 4):
            try:
                r.expect_ok(f'Hg{thread}')
                g = r.registers()
                pcs.append({'cpu': thread - 1, 'pc': where(g[15]), 'lr': where(g[14])})
            except Exception as e:
                pcs.append({'cpu': thread - 1, 'error': str(e)[:60]})
        rec['stuck_at'] = pcs
    try:
        end = r.word(addr['log_end'])
        size = 1 << 14 if 'log_buf_len' not in addr else r.word(addr['log_buf_len'])
        buf = r.read(addr['__log_buf'], size)
        cut = end % size
        text = (buf[cut:] + buf[:cut]).replace(b'\0', b'').decode(errors='replace')
        (a.out / 'kernel-log-tail.txt').write_text(text)
        rec['log_tail'] = text[-1500:]
    except Exception as e:
        rec['log_error'] = str(e)[:100]
finally:
    (a.out / 'result.json').write_text(json.dumps(rec, indent=2) + '\n')
    cpu.close()
print(json.dumps({k: v for k, v in rec.items() if k != 'log_tail'}, indent=1))
print(rec.get('log_tail', '')[-1200:])
