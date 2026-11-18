# SPDX-License-Identifier: GPL-3.0-only
"""What the emulator checks share: a NAND image of the controller made from a stock capture, its environment
read back, and the SSH line to an emulated machine. The NAND's page and ECC format: xzii_services.nand."""
from pathlib import Path

from xzii_services import nand
from xzii_services.delivery import bootenv
from xzii_services.nand import nandpack

# Where the controller's partitions start (the boot loader's mtdparts): boot, env, kernel_a.
SECOND_LOADER_AT = 0x100000
ENV_AT, ENV_PARTITION = 0x400000, 0x100000
KERNEL_AT = 0x500000


def nand_image(path, stock, environment):
    """A NAND image holding the capture's boot loader and stock kernel, and `environment` (a 128 KiB block) as the
    first block of `env`, each written in the controller's page and ECC format."""
    path = Path(path)
    path.write_bytes(b'\xff' * nand.SIZE)
    boot = (Path(stock) / 'mtd0.bin').read_bytes()
    nandpack.pack(str(path), SECOND_LOADER_AT, boot[SECOND_LOADER_AT:])
    nandpack.pack(str(path), ENV_AT, environment.ljust(ENV_PARTITION, b'\xff'))
    nandpack.pack(str(path), KERNEL_AT, (Path(stock) / 'kernel-a-read.bin').read_bytes())


def environment_state(path):
    """What the environment on a NAND image is (bootenv.state), read as the boot loader reads it: the first whole block."""
    data, _ = nandpack.unpack(str(path), ENV_AT, ENV_PARTITION)
    for at in range(0, ENV_PARTITION, bootenv.SIZE):
        try:
            return bootenv.state(bootenv.decode(data[at:at + bootenv.SIZE]))
        except ValueError:
            continue
    return 'no environment'


def ssh(port):
    """The ssh line to an emulated machine whose SSH port is forwarded to this computer."""
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=20', '-o', 'LogLevel=ERROR', '-o', 'StrictHostKeyChecking=no',
            '-o', 'UserKnownHostsFile=/dev/null', '-p', str(port), 'root@127.0.0.1']
