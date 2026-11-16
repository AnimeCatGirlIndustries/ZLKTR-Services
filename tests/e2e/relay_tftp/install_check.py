#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""tools/relay-tftp/install.sh run in a container against a directory standing in for the relay.

    uv run tests/e2e/relay_tftp/install_check.py

No relay is contacted. The container has BusyBox tools as the relay does, a `dnsmasq` account, and
stand-ins for the dnsmasq syntax check and the service script. What it shows and does not:
docs/components/bench/spec/tftp-server.md, "Deploying".
"""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
IMAGE = 'alpine:3.21'
# Runs as root in the container; /stage is a prepared directory, /srv/xdj-tftp the service's root.
DRIVER = r'''
set -eu
adduser -D -H dnsmasq
mkdir -p /usr/sbin /etc/init.d /srv
printf '#!/bin/sh\nexit 0\n' > /usr/sbin/dnsmasq; chmod 755 /usr/sbin/dnsmasq
say() { echo "CHECK $1 $2"; }
run() { sh /stage/install.sh /stage > /tmp/out 2>&1; }
T=/srv/xdj-tftp/xdj

# 1. a first install: every file there, owned by the service account, read-only, with its bytes
run && say first-install-exits-0 PASS || { cat /tmp/out; say first-install-exits-0 FAIL; }
ok=PASS
for f in a.img b.json; do
    [ "$(stat -c '%U %a' $T/$f)" = 'dnsmasq 444' ] && cmp -s /stage/root/xdj/$f $T/$f || ok=FAIL
done
say first-install-files $ok
[ -x /etc/init.d/xdj-tftp ] && cmp -s /stage/dnsmasq.conf /etc/xdj-tftp.conf && say first-install-service PASS || say first-install-service FAIL

# 2. a second install of the same publication: nothing is written again
before=$(stat -c '%i %Y' $T/a.img $T/b.json /etc/xdj-tftp.conf /etc/init.d/xdj-tftp)
sleep 1.1
run && say second-install-exits-0 PASS || say second-install-exits-0 FAIL
[ "$before" = "$(stat -c '%i %Y' $T/a.img $T/b.json /etc/xdj-tftp.conf /etc/init.d/xdj-tftp)" ] \
    && say second-install-rewrites-nothing PASS || say second-install-rewrites-nothing FAIL

# 3. a published name holding other bytes: refused, and left as it was
rm -f $T/a.img; printf other > $T/a.img
run && say different-contents-refused FAIL || say different-contents-refused PASS
[ "$(cat $T/a.img)" = other ] && say different-contents-untouched PASS || say different-contents-untouched FAIL
rm -f $T/a.img

# 4. a copy that dies part way (the relay's restart of 2026-11-16): no part of a file under the published name
mkdir /fake; cat > /fake/cp <<'CP'
#!/bin/sh
# write a part of the file, then fail as an interrupted copy does
head -c 5 "$1" > "$2"; exit 1
CP
chmod 755 /fake/cp
PATH=/fake:$PATH sh /stage/install.sh /stage > /tmp/out 2>&1 && say interrupted-copy-fails FAIL || say interrupted-copy-fails PASS
[ ! -e $T/a.img ] && say interrupted-copy-leaves-no-published-part PASS || say interrupted-copy-leaves-no-published-part FAIL
[ -e $T/a.img.new ] && say interrupted-copy-part-is-beside-the-name PASS || say interrupted-copy-part-is-beside-the-name FAIL

# 5. the next install completes it and removes the part
run && cmp -s /stage/root/xdj/a.img $T/a.img && [ ! -e $T/a.img.new ] && say next-install-completes PASS || { cat /tmp/out; say next-install-completes FAIL; }
'''
EXPECTED = 11


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    with tempfile.TemporaryDirectory(dir=ROOT / '.tmp' if (ROOT / '.tmp').is_dir() else None) as temp:
        stage = Path(temp) / 'stage'
        (stage / 'root/xdj').mkdir(parents=True)
        files = {'a.img': b'image bytes ' * 4096, 'b.json': b'{"manifest": true}\n'}
        for name, data in files.items():
            (stage / 'root/xdj' / name).write_bytes(data)
        (stage / 'SHA256SUMS').write_text(''.join(f'{sha(data)}  xdj/{name}\n' for name, data in sorted(files.items())))
        # the template's root line is what install.sh reads; addresses are not needed by the stand-in check
        (stage / 'dnsmasq.conf').write_text((ROOT / 'tools/relay-tftp/dnsmasq.conf').read_text())
        (stage / 'xdj-tftp.init').write_text('#!/bin/sh\nexit 0\n')
        (stage / 'install.sh').write_bytes((ROOT / 'tools/relay-tftp/install.sh').read_bytes())
        result = subprocess.run(['docker', 'run', '--rm', '--pull', 'never', '--network', 'none',
                                 '--mount', f'type=bind,source={stage},target=/stage,readonly', IMAGE, 'sh', '-c', DRIVER],
                                capture_output=True, text=True, timeout=180)
    checks = [line.split()[1:] for line in result.stdout.splitlines() if line.startswith('CHECK ')]
    for name, verdict in checks:
        print(f'{verdict} {name}')
    passed = len(checks) == EXPECTED and all(verdict == 'PASS' for _, verdict in checks)
    if not passed:
        print(result.stdout[-2000:], result.stderr[-2000:], file=sys.stderr)
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
