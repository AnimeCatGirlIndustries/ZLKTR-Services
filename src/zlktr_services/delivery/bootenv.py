# SPDX-License-Identifier: MIT
"""The boot loader's settings: U-Boot's environment on the controller's NAND.

The environment is one block of 128 KiB at the start of the `env` partition: a CRC-32 of the rest, then
`name=value` strings each ended by a zero byte, the list ended by one more. There is one copy.

No loader saves to it: both loader copies are the modern U-Boot, which keeps no environment of its own.
What is read from it is the unit's identity: loader B takes the Ethernet address, and the supervisor
`ethaddr` and `serial_num`. So this module reads it, saves it, and writes a saved block back:
  read      the block off the controller, decoded
  write     erase the block, write a saved one, read it back and compare

The write runs on the controller under whatever Linux is running there, ours or the factory's, with its
standard tools: `nanddump`, `flash_erase` and `nandwrite` (mtd-utils or BusyBox): the factory's system and the
recovery image have them; a system without `flash_erase` is refused before anything is read or saved. The block as it
was is saved in the store first; writing that file back is the way out.
"""
from pathlib import Path
import re
import struct
import time
import zlib

from zlktr_services import unit
from zlktr_services.delivery import remote
from zlktr_services.delivery.device import partition
from zlktr_services.util import journal, keep
from zlktr_services.util.errors import Refused
from zlktr_services.util.hashing import sha256
from zlktr_services.util.render import shell
from zlktr_services.util.store import relative, store

SIZE = 0x20000
PARTITION = 'env'
STAGE = '/tmp/xs-env'
VARIABLE = re.compile(r'[A-Za-z_][A-Za-z_0-9]*')
# What the controller's environment holds and the boot loader's default environment does not: a wipe loses
# them. ethaddr and serial_num are the unit's identity (the supervisor takes its address from them).
# ubifs_formatted must stay the literal "true": the stock startup scripts format the settings and GUI
# partitions when it is absent (/root/pdj/ubifs_funcs.sh, called from apl_start in NAND mode).
KEPT = ('ethaddr', 'serial_num', 'release', 'rev_boot', 'rev_kernel', 'rev_rootfs', 'rev_apl', 'ubifs_formatted')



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


# --- on the controller ---

def device():
    """(the MTD device of the environment's partition on the controller, whether the running kernel lets it be written)."""
    part = partition(PARTITION)
    if part.erase != SIZE:
        raise Refused(f'the {PARTITION} partition\'s erase block is {part.erase} bytes, not the environment\'s {SIZE}')
    # an older kernel (the factory's 3.0) says neither: the write's read-back is then the check
    if part.bad:
        raise Refused(f'the {PARTITION} partition has {part.bad} bad block(s): where the boot loader then keeps its environment is not handled here')
    return part.device, part.writable is not False


def read():
    """The environment's block as it is on the controller now."""
    block = unit.run(shell('nanddump', '--bb=padbad', '-l', SIZE, device()[0]) + ' 2>/dev/null', timeout=120)
    if len(block) != SIZE:
        raise unit.Unreachable(f'read {len(block)} bytes of the environment, not {SIZE}')
    return block


def save(block, label):
    """Keep a block in the store; returns the file."""
    directory = store() / 'bootenv'
    directory.mkdir(exist_ok=True)
    path = directory / f'{time.strftime("%Y%m%d-%H%M%S")}-{label}-{sha256(block)[:12]}.bin'
    keep.names(store())
    return keep.whole(path, block)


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

    Steps, each said as it happens: save what is there; put the new block in the controller's RAM and check it
    arrived whole; erase the environment's block; write the new one;
    read it back and compare. A read-back that differs is an error that names the saved file: the
    controller is still running, so that file is written back with this same function.
    """
    decode(block)
    target, writable = device()
    if not writable:
        raise Refused(f'the kernel the controller is running keeps the {PARTITION} partition read-only: '
                      'boot a utility image, whose tree leaves every partition writable')
    eraser = unit.text('command -v flash_erase || true')
    if not eraser:
        raise Refused('the running system has no flash_erase: write the environment from the recovery image or the factory system')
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
    short = remote.scratch(512)
    if short:
        raise Refused(short)
    staged = remote.stage(STAGE, {'env.bin': block})
    say(f'2. the new block is in the controller\'s RAM, checked; the erase is {eraser}')
    journal.record('bootenv write', before=sha256(before), after=sha256(block), saved=relative(kept), eraser=eraser)
    back = f'Do not power the controller off. Write the saved block back: xs bootenv write --file {kept}'
    try:
        unit.run(shell(eraser, '-q', target, 0, 1), timeout=60)
        say('3. erased the environment\'s block')
        unit.run(shell('nandwrite', '-p', target, staged['env.bin']), timeout=60)
        say('4. wrote the new block')
        after = read()
    except Exception as failure:
        journal.failed('bootenv write FAILED', error=str(failure), saved=relative(kept))
        raise Refused(f'{failure}; the environment may be erased. {back}') from failure
    except KeyboardInterrupt as stopped:
        raise KeyboardInterrupt(f'stopped; the environment may be erased. {back}') from stopped
    finally:
        remote.tidy(shell('rm', '-rf', STAGE))
    if after != block:
        journal.failed('bootenv write FAILED', read_back=sha256(after), saved=relative(kept))
        raise Refused(f'the environment does NOT read back as written. {back}')
    journal.record('bootenv written', after=sha256(block))
    say('5. read back and compared: the controller holds the new environment')
    return kept


def newest_saved():
    """The most recently saved block's file, or None."""
    files = sorted(Path(store() / 'bootenv').glob('*.bin')) if (store() / 'bootenv').is_dir() else []
    return files[-1] if files else None
