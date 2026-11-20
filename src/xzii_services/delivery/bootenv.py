# SPDX-License-Identifier: GPL-3.0-only
"""The boot loader's settings: U-Boot's environment on the controller's NAND.

The environment is one block of 128 KiB at the start of the `env` partition: a CRC-32 of the rest, then
`name=value` strings each ended by a zero byte, the list ended by one more. There is one copy.

What this module does with it:
  read      the block off the controller, decoded
  netboot   the settings that make the boot loader fetch its image from the network (NETBOOT below)
  trial     the same, for one power-on only: that boot first puts the factory boot command back (TRIAL below)
  stock     the settings with ours taken out: the factory's boot from NAND
  write     erase the block, write the new one, read it back and compare

The write runs on the controller under whatever Linux is running there, ours or the factory's, with its
standard tools: `nanddump`, `flash_erase` and `nandwrite` (mtd-utils or BusyBox). A system without
`flash_erase` is given one in RAM. The block as it was is saved in the store first; writing that file
back is the way out.
"""
import hashlib
import io
from pathlib import Path
import re
import struct
import tarfile
import time
import urllib.request
import zlib

from xzii_services import unit
from xzii_services.util import journal
from xzii_services.util.store import store

SIZE = 0x20000
PARTITION = 'env'
# linux/mtd/mtd-abi.h: the flag a partition has when the kernel allows writes to it
MTD_WRITEABLE = 0x400
VARIABLE = re.compile(r'[A-Za-z_][A-Za-z_0-9]*')
STOCK_BOOTCMD = 'run bootcmd_nand'
# What the controller's environment holds and the boot loader's default environment does not: a wipe loses
# them. ethaddr and serial_num are the unit's identity (the supervisor takes its address from them).
# ubifs_formatted must stay the literal "true": the stock startup scripts format the settings and GUI
# partitions when it is absent (/root/pdj/ubifs_funcs.sh, called from apl_start in NAND mode).
KEPT = ('ethaddr', 'serial_num', 'release', 'rev_boot', 'rev_kernel', 'rev_rootfs', 'rev_apl', 'ubifs_formatted')

# The whole of what we put in the boot loader: (name, value, why).
NETBOOT = (
    ('bootcmd', 'run netboot; run bootcmd_nand',
     'At power-on try the network; whatever happens there, the factory\'s own boot from NAND follows.'),
    ('netboot', 'run bootargs_base netboot_args netboot_fetch netboot_start',
     '`run` stops at the first step that fails, so a failed fetch never reaches the start.'),
    ('netboot_args', 'setenv bootargs ${bootargs} rdinit=/init ip=none xzii.utility.mac=${ethaddr} xzii.source=tftp',
     'The image\'s command line: the factory\'s base words, the controller\'s Ethernet address for the image to use, '
     'and no IP address, so the image asks DHCP for its own.'),
    ('netboot_fetch', 'dhcp ${loadaddr}',
     'Ask DHCP. The answer gives the controller its address, the server and the file\'s name; the file is fetched by TFTP.'),
    ('netboot_start', 'bootm ${loadaddr}',
     'Check the image\'s checksums and start it.'),
    ('autoload', 'yes',
     'Makes `dhcp` fetch the file the answer names.'),
    ('netretry', 'no',
     'A network attempt that fails ends, instead of starting again for ever.'),
)
# The trial: the network boot for one power-on. The boot loader itself puts the factory boot command
# back and saves it before it tries, so whatever happens, every later power-on is the factory boot.
# After a good trial, `write netboot` makes it permanent.
TRIAL = (
    ('bootcmd', 'run netboot_trial',
     'At the next power-on, run the trial once.'),
    ('netboot_trial', 'setenv bootcmd run bootcmd_nand; saveenv; run netboot; run bootcmd_nand',
     'Put the factory boot command back and save it first; then try the network; if that fails, the factory boot now.'),
)

# For a system without flash_erase: put in the controller's RAM from Alpine's package (musl, so for our images).
FLASH_ERASE_URL = 'https://dl-cdn.alpinelinux.org/alpine/v3.22/main/armv7/mtd-utils-flash-2.2.1-r0.apk'
FLASH_ERASE_PACKAGE_SHA256 = '21e9b321870a01e0e03f1e33d347ac0590a4c4705ad5481bf2d7d02cb5cd5129'
FLASH_ERASE_SHA256 = '982e392302d9a0911c3a89ecd1ce61145f585090de3ddce26a885c15a0da2506'


class Refused(Exception):
    """Something this module does not do; the text says why."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def decode(block):
    """{name: value} of an environment block, in its order."""
    if len(block) != SIZE:
        raise ValueError('an environment block is exactly 128 KiB')
    if struct.unpack_from('<I', block)[0] != zlib.crc32(block[4:]):
        raise ValueError('the environment\'s checksum does not match')
    end = block.find(b'\0\0', 4)
    if end < 0:
        raise ValueError('the environment has no end')
    values = {}
    for item in block[4:end].split(b'\0'):
        name, separator, value = item.decode('ascii').partition('=')
        if not separator or not VARIABLE.fullmatch(name) or name in values:
            raise ValueError(f'not an environment entry: {name!r}')
        values[name] = value
    return values


def encode(values):
    """The block for {name: value}."""
    for name, value in values.items():
        if not VARIABLE.fullmatch(name) or any(not 32 <= ord(c) <= 126 for c in value):
            raise ValueError(f'not an environment entry: {name!r}')
    data = b''.join(f'{name}={value}\0'.encode('ascii') for name, value in values.items()) + b'\0'
    if len(data) > SIZE - 4:
        raise ValueError('the environment does not fit its block')
    data = data.ljust(SIZE - 4, b'\0')
    block = struct.pack('<I', zlib.crc32(data)) + data
    assert decode(block) == values
    return block


def ours(name):
    return name in {entry[0] for entry in NETBOOT + TRIAL if entry[0] != 'bootcmd'}


def stock(values):
    """The settings with everything of ours taken out and the factory's boot command."""
    if 'bootcmd_nand' not in values:
        raise Refused('the environment has no bootcmd_nand: it is not this controller\'s factory environment')
    kept = {name: value for name, value in values.items() if not ours(name)}
    return kept | {'bootcmd': STOCK_BOOTCMD}


def netboot(values):
    """The settings for booting from the network: the factory's, plus NETBOOT. Refused when a variable
    NETBOOT reads is missing, since the boot loader would then fail in a way no check here shows."""
    result = stock(values)
    for name in ('bootargs_base', 'loadaddr', 'ethaddr'):
        if not result.get(name):
            raise Refused(f'the environment has no {name}, which the network boot reads')
    for name, value, _ in NETBOOT:
        result[name] = value
    encode(result)
    return result


def trial(values):
    """The network boot for the next power-on only: netboot, with the trial's boot command."""
    result = netboot(values)
    for name, value, _ in TRIAL:
        result[name] = value
    encode(result)
    return result


def state(values):
    """What an environment is:
      netboot      every power-on boots from the network
      trial        the next power-on tries the network once
      trial spent  a trial ran: the factory boot command is back, the rest of ours is still there
      stock        nothing of ours: the factory boot
      other        something else of ours, or changed by hand
    """
    try:
        if values == netboot(values):
            return 'netboot'
        if values == trial(values):
            return 'trial'
        if values == trial(values) | {'bootcmd': STOCK_BOOTCMD}:
            return 'trial spent'
        if values == stock(values):
            return 'stock'
    except Refused:
        pass
    return 'other'


def changes(before, after):
    """[(sign, name, value)] from one environment to another: '-' removed, '+' added, '~' changed (the new value)."""
    lines = [('-', name, before[name]) for name in before if name not in after]
    lines += [('+' if name not in before else '~', name, value) for name, value in after.items() if before.get(name) != value]
    return lines


# --- on the controller ---

def device():
    """(the MTD device of the environment's partition on the controller, whether the running kernel lets it be written)."""
    for line in unit.text('cat /proc/mtd').splitlines():
        fields = line.split()
        if len(fields) == 4 and fields[3] == f'"{PARTITION}"':
            name = fields[0].rstrip(':')
            erase = int(fields[2], 16)
            if erase != SIZE:
                raise Refused(f'the {PARTITION} partition\'s erase block is {erase} bytes, not the environment\'s {SIZE}')
            # an older kernel (the factory's 3.0) has neither file: the write's read-back is then the check
            bad, flags = (unit.text(f'cat /sys/class/mtd/{name}/{item} 2>/dev/null || true') for item in ('bad_blocks', 'flags'))
            if bad and int(bad):
                raise Refused(f'the {PARTITION} partition has {bad} bad block(s): where the boot loader then keeps its environment is not handled here')
            return '/dev/' + name, not flags or bool(int(flags, 16) & MTD_WRITEABLE)
    raise Refused(f'the controller shows no partition named {PARTITION}: it is not running an image that sees the NAND')


def read():
    """The environment's block as it is on the controller now."""
    block = unit.run(f'nanddump --bb=padbad -l {SIZE} {device()[0]} 2>/dev/null', timeout=120)
    if len(block) != SIZE:
        raise unit.Unreachable(f'read {len(block)} bytes of the environment, not {SIZE}')
    return block


def flash_erase():
    """flash_erase for the controller, from the store; fetched once from Alpine's package and checked."""
    path = store() / 'tools' / 'flash_erase'
    if not path.is_file():
        package = urllib.request.urlopen(FLASH_ERASE_URL, timeout=60).read()
        if sha256(package) != FLASH_ERASE_PACKAGE_SHA256:
            raise Refused('the flash_erase package is not the one this was written against')
        with tarfile.open(fileobj=io.BytesIO(package), mode='r:gz') as archive:
            data = archive.extractfile('usr/sbin/flash_erase').read()
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    data = path.read_bytes()
    if sha256(data) != FLASH_ERASE_SHA256:
        raise Refused(f'{path} is not the flash_erase this was written against')
    return data


def same(path, data):
    """Whether a file on the controller holds exactly these bytes: by sha256sum, or by md5sum where that is all
    the system has (the factory's BusyBox)."""
    for tool, local in (('sha256sum', hashlib.sha256), ('md5sum', hashlib.md5)):
        if unit.text(f'command -v {tool} || true'):
            return unit.text(f'{tool} {path}').split()[0] == local(data).hexdigest()
    raise Refused('the controller has neither sha256sum nor md5sum: what arrives there cannot be checked')


def save(block, label):
    """Keep a block in the store; returns the file."""
    directory = store() / 'bootenv'
    directory.mkdir(exist_ok=True)
    path = directory / f'{time.strftime("%Y%m%d-%H%M%S")}-{label}-{sha256(block)[:12]}.bin'
    path.write_bytes(block)
    return path


def losses(before, after):
    """Why `after` must not replace `before`, or None: it drops or changes one of KEPT that `before` holds."""
    lost = [name for name in KEPT if name in before and after.get(name) != before[name]]
    if lost:
        return (f'the new block drops or changes {", ".join(lost)}, which the controller holds and a wipe cannot '
                'bring back' + (' (without ubifs_formatted=true the stock system formats its settings and GUI)'
                                if 'ubifs_formatted' in lost else ''))
    return None


def write(block, say=print):
    """Put a block on the controller as its environment. Returns the file holding the block that was there.

    Steps, each said as it happens: save what is there; put the new block and flash_erase in the
    controller's RAM and check they arrived whole; erase the environment's block; write the new one;
    read it back and compare. A read-back that differs is an error that names the saved file: the
    controller is still running, so that file is written back with this same function.
    """
    decode(block)
    target, writable = device()
    if not writable:
        raise Refused(f'the kernel the controller is running keeps the {PARTITION} partition read-only: '
                      'boot a utility image built from xzii, whose trees leave every partition writable')
    before = read()
    kept = save(before, 'before')
    say(f'1. saved the environment as it is: {kept}')
    if before == block:
        say('2. the controller already holds exactly this environment: nothing written')
        return kept
    try:
        current = decode(before)
    except ValueError:
        say(f'   the environment there does not decode (lost already): nothing to keep {", ".join(KEPT)} from')
    else:
        wrong = losses(current, decode(block))
        if wrong:
            raise Refused(wrong + f'; nothing was written. The block that is there: {kept}')
    scratch = unit.text("awk '$2 == \"/tmp\" {print $3}' /proc/mounts")
    if scratch != 'tmpfs':
        raise Refused('/tmp on the controller is not RAM')
    eraser = unit.text('command -v flash_erase || true')
    sent = [('xs-env.bin', block)] + ([] if eraser else [('xs-flash_erase', flash_erase())])
    for name, data in sent:
        unit.run(f'cat > /tmp/{name}', data, timeout=60)
        if not same(f'/tmp/{name}', data):
            raise unit.Unreachable(f'{name} arrived on the controller with other bytes; nothing was erased or written')
    if not eraser:
        unit.run('chmod 700 /tmp/xs-flash_erase')
        eraser = '/tmp/xs-flash_erase'
    say(f'2. the new block is in the controller\'s RAM, checked; the erase is {eraser}')
    journal.record('bootenv write', before=sha256(before), after=sha256(block), saved=str(kept), eraser=eraser)
    unit.run(f'{eraser} -q {target} 0 1', timeout=60)
    say('3. erased the environment\'s block')
    unit.run(f'nandwrite -p {target} /tmp/xs-env.bin', timeout=60)
    say('4. wrote the new block')
    after = read()
    unit.run('rm -f /tmp/xs-env.bin /tmp/xs-flash_erase', check=False)
    if after != block:
        journal.record('bootenv write FAILED', read_back=sha256(after), saved=str(kept))
        raise Refused('the environment does NOT read back as written. Do not power the controller off. '
                      f'Write the saved block back: xs bootenv write --file {kept}')
    journal.record('bootenv written', after=sha256(block))
    say('5. read back and compared: the controller holds the new environment')
    return kept


def newest_saved():
    """The most recently saved block's file, or None."""
    files = sorted(Path(store() / 'bootenv').glob('*.bin')) if (store() / 'bootenv').is_dir() else []
    return files[-1] if files else None
