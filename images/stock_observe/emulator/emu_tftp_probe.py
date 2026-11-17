"""Can the captured U-Boot really fetch over TFTP on the emulator?  Run from a checkout root.

The SoC's own Ethernet controller is given QEMU's user network, whose built-in TFTP server serves a
directory at the bench server's address. U-Boot then runs the standing selection's own steps: the
network settings, ping, tftpboot. Nothing is preloaded into memory.
"""
import argparse, hashlib, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from emulator import launch
from tools.bench import hosts
from unit_capture.stock_boot import uboot_cpu
from unit_capture.stock_boot.bootenv import decode_environment

p = argparse.ArgumentParser()
p.add_argument('--environment', type=Path, required=True)
p.add_argument('--tftp-root', type=Path, required=True)
p.add_argument('--uboot', type=Path, required=True)
p.add_argument('--out', type=Path, required=True)
a = p.parse_args()
env_bytes = a.environment.read_bytes()[:0x20000]
env = decode_environment(env_bytes)
bench = hosts.load()
server, client, mask = bench['BENCH_TFTP_ADDRESS'], bench['BENCH_TFTP_CLIENT'], bench['BENCH_TFTP_NETMASK']
import ipaddress
net = ipaddress.IPv4Network(f'{client}/{mask}', strict=False)
original = launch.stock_uboot
def with_network(*args, **kwargs):
    machine = original(*args, **kwargs)
    base = machine.argv
    def argv():
        line = base()
        i = line.index('-net'); assert line[i + 1] == 'none'
        line[i:i + 2] = ['-nic', f'user,restrict=on,net={net},host={server},dhcpstart={client},tftp={a.tftp_root.resolve()}']
        return line
    machine.argv = argv
    return machine
launch.stock_uboot = with_network
rec = {'passed': False}
cpu = uboot_cpu.BootCPU(launch.QEMU, a.uboot, env_bytes, a.out / 'cpu')
try:
    r = cpu.remote
    r.sock.settimeout(600)
    rec['settings'] = cpu.command('run xb_server xb_client xb_mask xb_gateway xb_retry xb_verify')
    t = time.monotonic()
    rec['ping'] = cpu.command('run xb_ping')
    rec['ping_seconds'] = round(time.monotonic() - t, 1)
    t = time.monotonic()
    rec['fetch'] = cpu.command('run xb_fetch')
    rec['fetch_seconds'] = round(time.monotonic() - t, 1)
    ram = decode_environment(cpu.environment())
    rec['filesize'] = ram.get('filesize')
    want = (a.tftp_root / 'xdj/boot.img').read_bytes()
    if rec['filesize'] and int(rec['filesize'], 16) == len(want):
        got = r.read(0x10800000, len(want))
        rec['bytes_match'] = hashlib.sha256(got).hexdigest() == hashlib.sha256(want).hexdigest()
    rec['iminfo'] = cpu.command('run xb_image')
    rec['passed'] = rec.get('bytes_match') is True and rec['iminfo'] in (0, 1)
finally:
    (a.out / 'result.json').write_text(json.dumps(rec, indent=2) + '\n')
    cpu.close()
print(json.dumps(rec))
