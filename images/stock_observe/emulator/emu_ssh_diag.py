import argparse, ipaddress, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from emulator import launch
from tests.e2e.stock_boot.rehearse_nand import build_image
from tools.bench import hosts, unit_ssh
p = argparse.ArgumentParser(); p.add_argument('--stock', type=Path); p.add_argument('--environment', type=Path); p.add_argument('--tftp-root', type=Path); p.add_argument('--out', type=Path)
a = p.parse_args(); a.out.mkdir(parents=True)
bench = hosts.load(); server, client, mask = bench['BENCH_TFTP_ADDRESS'], bench['BENCH_TFTP_CLIENT'], bench['BENCH_TFTP_NETMASK']
net = ipaddress.IPv4Network(f'{client}/{mask}', strict=False)
image = a.out / 'nand.img'; build_image(image, a.stock, a.environment.read_bytes())
port = launch.free_port(); console = a.out / 'console.log'
m = launch.stock_uboot(a.stock / 'u-boot.bin', console, nand_image=image); m.smp = 4
line = m.argv(); i = line.index('-net')
line[i:i + 2] = ['-nic', f'user,net={net},host={server},dhcpstart={client},tftp={a.tftp_root.resolve()},hostfwd=tcp:127.0.0.1:{port}-{client}:22']
ssh = unit_ssh.emulated(port, a.out / 'known_hosts')
with (a.out / 'qemu.stderr').open('wb') as err:
    proc = subprocess.Popen(line, stdout=subprocess.DEVNULL, stderr=err)
    try:
        t = time.monotonic()
        while time.monotonic() - t < 200 and 'base: SSH started' not in (console.read_text(errors='replace') if console.exists() else ''):
            time.sleep(1)
        print('early step printed after', round(time.monotonic() - t), 's')
        for wait in (20, 150, 60):
            time.sleep(wait)
            j = ssh.index('LogLevel=ERROR'); verbose = ssh[:j - 1] + ssh[j + 1:]
            r = subprocess.run(verbose[:-1] + ['-v', verbose[-1], 'id; ip addr show eth0 2>/dev/null | grep inet; ifconfig | grep -A1 eth0; ps | grep -E "dropbear|rbp" | grep -v grep'], capture_output=True, text=True, timeout=30)
            print('--- after', wait, 's: exit', r.returncode); print(r.stdout[-600:]); print('\n'.join(r.stderr.splitlines()[-14:]))
            if r.returncode == 0: break
    finally:
        proc.terminate()
        try: proc.wait(5)
        except subprocess.TimeoutExpired: proc.kill()
