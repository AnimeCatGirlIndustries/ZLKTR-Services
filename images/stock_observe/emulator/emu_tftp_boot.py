"""The whole route on the emulator, nothing stood in for: the captured U-Boot starts from the NAND image
with the unit's armed environment, fetches xdj/boot.img over TFTP through the SoC's own Ethernet from
QEMU's TFTP server at the bench server's address, starts it, and the image's SSH is asked who it is.
Run from a checkout root.
"""
import argparse, ipaddress, json, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from emulator import launch
from tests.e2e.stock_boot.rehearse_nand import build_image
from tools.bench import hosts, unit_ssh

p = argparse.ArgumentParser()
p.add_argument('--stock', type=Path, required=True, help='a stock capture (u-boot.bin, mtd0, the kernel bank)')
p.add_argument('--environment', type=Path, required=True, help='the unit\'s environment partition as armed')
p.add_argument('--tftp-root', type=Path, required=True)
p.add_argument('--out', type=Path, required=True)
p.add_argument('--seconds', type=int, default=420)
p.add_argument('--then', help='a host command run while the machine is still up, with its SSH port in XZ_SSH_PORT')
a = p.parse_args()
a.out.mkdir(parents=True)
bench = hosts.load()
server, client, mask = bench['BENCH_TFTP_ADDRESS'], bench['BENCH_TFTP_CLIENT'], bench['BENCH_TFTP_NETMASK']
net = ipaddress.IPv4Network(f'{client}/{mask}', strict=False)
image = a.out / 'nand.img'
build_image(image, a.stock, a.environment.read_bytes())
port = launch.free_port()
console = a.out / 'console.log'
machine = launch.stock_uboot(a.stock / 'u-boot.bin', console, nand_image=image)
machine.smp = 4
line = machine.argv()
i = line.index('-net'); assert line[i + 1] == 'none'
line[i:i + 2] = ['-nic', f'user,net={net},host={server},dhcpstart={client},tftp={a.tftp_root.resolve()},'
                         f'hostfwd=tcp:127.0.0.1:{port}-{client}:22']
rec = {'passed': False, 'marks': {}}
ssh = unit_ssh.emulated(port, a.out / 'known_hosts')
marks = {'network': 'Using FEC0 device', 'tftp_started': 'TFTP from server', 'tftp_done': 'Bytes transferred',
         'image_checked': 'Verifying Checksum', 'kernel_started': 'Starting kernel'}
with (a.out / 'qemu.stderr').open('wb') as error:
    process = subprocess.Popen(line, stdout=subprocess.DEVNULL, stderr=error)
    try:
        start = time.monotonic()
        while time.monotonic() - start < a.seconds and process.poll() is None:
            text = console.read_text(errors='replace') if console.exists() else ''
            for name, needle in marks.items():
                if name not in rec['marks'] and needle in text:
                    rec['marks'][name] = round(time.monotonic() - start, 1)
            if 'kernel_started' in rec['marks'] and 'early_step' not in rec['marks'] and 'base: SSH started' in text:
                rec['marks']['early_step'] = round(time.monotonic() - start, 1)
            # the SSH server makes its host key at the first connection: give it time, and a long banner wait
            if 'early_step' in rec['marks'] and time.monotonic() - start > rec['marks']['early_step'] + 20:
                long = [x if x != 'ConnectTimeout=8' else 'ConnectTimeout=60' for x in ssh]
                answer = subprocess.run(long + ['uname -r; cat /proc/cmdline; cat /etc/observe/build-id; cat /proc/uptime; '
                                               'echo PS; ps | grep -E "rbp|progressbar|dropbear|edb_streamd" | grep -v grep; '
                                               'echo FB; cat /sys/class/graphics/fb0/virtual_size /sys/class/graphics/fb0/bits_per_pixel /sys/class/graphics/fb0/stride 2>&1; '
                                               'echo LOG; dmesg | grep -i -E "gpu_init|galcore|fuse init" | tail -4'],
                                        capture_output=True, text=True, timeout=120)
                rec['ssh_exit'] = answer.returncode
                if answer.returncode == 0:
                    rec['ssh_seconds'] = round(time.monotonic() - start, 1)
                    rec['ssh'] = answer.stdout.splitlines()
                    fb = subprocess.run(long + ['cat /dev/fb0'], capture_output=True, timeout=180)
                    (a.out / 'fb0.raw').write_bytes(fb.stdout)
                    rec['fb_bytes'] = len(fb.stdout)
                    rec['passed'] = True
                    if a.then:
                        import os
                        rec['then_exit'] = subprocess.run(a.then, shell=True, env=dict(os.environ, XZ_SSH_PORT=str(port))).returncode
                    break
            time.sleep(2)
    finally:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
        (a.out / 'result.json').write_text(json.dumps(rec, indent=2) + '\n')
print(json.dumps(rec, indent=1))
