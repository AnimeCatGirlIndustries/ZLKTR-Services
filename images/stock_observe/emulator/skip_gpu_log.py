"""As skip_gpu_run.py, but stays attached and at the end halts the machine and prints the kernel's own log
buffer: for a kernel whose console output is disabled. Run from the main checkout."""
import argparse, socket, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from emulator import launch
from unit_capture.stock_boot.uboot_cpu import BootCPU
p = argparse.ArgumentParser()
p.add_argument('--image', type=Path, required=True); p.add_argument('--environment', type=Path, required=True)
p.add_argument('--symbols', type=Path, required=True); p.add_argument('--commands', nargs='+', required=True)
p.add_argument('--out', type=Path, required=True); p.add_argument('--seconds', type=int, default=200)
a = p.parse_args()
addr = {f[2]: int(f[0], 16) for f in (l.split() for l in a.symbols.read_text().splitlines()) if len(f) >= 3}
cpu = BootCPU(launch.QEMU, Path('unit/bench/boot-rehearsal/capture-final/u-boot.bin'), a.environment.read_bytes()[:0x20000], a.out / 'cpu', a.image)
try:
    r = cpu.remote
    for c in a.commands[:-1]:
        if cpu.command(c) not in (0, 1):
            raise RuntimeError(c)
    r.breakpoint(addr['gpu_init'])
    cpu.start_command(a.commands[-1])
    r.sock.settimeout(300)
    regs = r.resume()
    assert regs[15] == addr['gpu_init'], hex(regs[15])
    r.breakpoint(addr['gpu_init'], False)
    r.return_from_call(0)
    r.sock.settimeout(a.seconds)
    try:
        r.resume()
    except (socket.timeout, TimeoutError):
        pass
    r.sock.settimeout(15)
    r.sock.sendall(b'\x03')
    r.receive()
    size = 1 << 14
    end = r.word(addr['log_end'])
    buf = r.read(addr['__log_buf'], size)
    cut = end % size
    text = (buf[cut:] + buf[:cut]).replace(b'\0', b'').decode(errors='replace')
    (a.out / 'kernel-log-tail.txt').write_text(text)
    print(text[-2200:])
finally:
    cpu.close()
