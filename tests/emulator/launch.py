#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""QEMU command lines for the emulator checks: xzii's emulated XZ machine, started from its built binary
under the `emulator` lease. `stock_uboot` starts the controller's captured U-Boot; `Launch` with a kernel,
tree and root starts an image directly.

What it runs is named by the caller, never found:
    XZII_BUILD=<xzii checkout>/build XZII_COMMIT=<commit>   the emulator binary, from that xzii build
    XZ_KERNEL=<key or commit>                              the kernel's files, from the kernel store
`xzii()` refuses unless the build's manifest was written at that commit from an unmodified checkout, the
build is current in it, and each file has the hash the manifest records. `kernel()` asks the kernel
project's `xzk require` and `xzk path`, which refuse the same way."""
from dataclasses import dataclass, field
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess

REPOSITORY = Path(__file__).resolve().parents[2]
XS = REPOSITORY / ".venv" / "bin" / "xs"
QEMU = "qemu/qemu-system-arm"
BUILDS = {QEMU: "qemu"}
# the kernel project's xzk, beside this checkout
XZK = ["uv", "run", "--project", str(REPOSITORY.parent / "xz-linux" / "xz"), "xzk"]
EMU_DTB = ("utility", "imx6q-xdj-xz-emu.dtb")
# the stock U-Boot's load address and its entry after the DDR plug-in (its image header)
UBOOT_LOAD = 0x17800000
UBOOT_ENTRY = 0x17800B40
# where the SoC's boot ROM is mapped, and where a reset starts running
MCUS = ("power", "panel", "mixer", "jog-l", "jog-r")


def xzii(*paths):
    """The absolute paths of these files of the named xzii build, after the checks in this module's doc;
    prints the commit once, so a check's output says what it ran."""
    build, commit = os.environ.get("XZII_BUILD"), os.environ.get("XZII_COMMIT", "")
    if not build or len(commit) < 7:
        raise SystemExit("set XZII_BUILD (an xzii build directory) and XZII_COMMIT (the commit this check covers, "
                         "at least 7 hex digits)")
    build = Path(build).resolve()
    try:
        manifest = json.loads((build / "manifest.json").read_text())
    except FileNotFoundError:
        raise SystemExit(f"{build} has no manifest.json: in that checkout, make manifest") from None
    source = manifest["source"]
    if not source["commit"].startswith(commit):
        raise SystemExit(f"the build's manifest is of xzii {source['commit'][:12]}, not {commit}")
    if source["modified"]:
        raise SystemExit(f"the build's manifest was written from a modified checkout of xzii {source['commit'][:12]}")
    builds = {b["name"]: b for b in manifest["builds"]}
    artifacts = {a["path"]: a for a in manifest["artifacts"]}
    found = []
    for path in paths:
        name = BUILDS[path]
        if builds.get(name, {}).get("state") != "current":
            raise SystemExit(f"the build's {name} is {builds.get(name, {}).get('state', 'missing')}: build it in that checkout")
        entry = artifacts.get(path)
        if entry is None or (build / path).is_file() is False:
            raise SystemExit(f"{build / path} is not in the build or its manifest")
        if hashlib.sha256((build / path).read_bytes()).hexdigest() != entry["sha256"]:
            raise SystemExit(f"{build / path} is not the file the manifest records: it changed after `make manifest`")
        found.append(build / path)
    print(f"xzii {source['commit'][:12]}: {', '.join(paths)}", flush=True)
    return found


def kernel(variant, name):
    """A file of the named kernel build, after the store's checks; prints the build once."""
    build = os.environ.get("XZ_KERNEL", "")
    if len(build) < 7:
        raise SystemExit("set XZ_KERNEL: the kernel store key, or the xz-linux commit, this check covers")
    # xzk has its own environment: not this checkout's
    env = {key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"}
    checked = subprocess.run(XZK + ["require", build, variant, name], capture_output=True, text=True, env=env)
    if checked.returncode:
        raise SystemExit(checked.stderr.strip() or f"xzk refused {build} {variant} {name}")
    directory = subprocess.run(XZK + ["path", build, variant], capture_output=True, text=True, check=True, env=env).stdout.strip()
    print(f"kernel {build}: {variant}/{name}", flush=True)
    return Path(directory) / name


def free_port():
    """A TCP port nothing on this host is listening on, so concurrent machines never meet."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Launch:
    """One QEMU invocation, as parts. `argv()` is the command line: the lease's, which takes
    the host's one place for an emulated machine and becomes QEMU with the same process id."""
    qemu: Path | None = None        # None: the named xzii build's, checked by xzii()
    smp: int = 1
    kernel: Path | None = None
    dtb: Path | None = None
    initrd: Path | None = None
    append: str | None = None
    loads: list[tuple[Path, int]] = field(default_factory=list)
    entry: int | None = None
    halted: bool = False
    no_reboot: bool = False
    display: str = "none"
    serial: str = "null"
    monitor: str = "none"
    qmp: Path | None = None
    gdb: Path | None = None
    ssh_port: int | None = None
    restrict_net: bool = False
    user_network: dict[str, str] | None = None
    deck_devices: bool = False
    mcu_dir: Path | None = None
    nand_image: Path | None = None
    nand_fault: str | None = None
    gpu2d_log: Path | None = None
    void_log: Path | None = None
    chardevs: list[str] = field(default_factory=list)

    def argv(self):
        # started under the emulator's lease: one emulated machine at a time on this computer
        where = self.mcu_dir or (self.qmp.parent if self.qmp is not None else None)
        a = [str(XS), "lease", "run", "emulator", "--for", "an emulated machine"] + (["--note", f"run={where}"] if where is not None else []) + ["--"]
        qemu = self.qemu or xzii(QEMU)[0]
        a += [str(qemu), "-M", "xdj-xz", "-m", "1G", "-smp", str(self.smp), "-display", self.display,
             "-serial", self.serial, "-monitor", self.monitor]
        for flag, path in (("-kernel", self.kernel), ("-dtb", self.dtb), ("-initrd", self.initrd)):
            if path is not None:
                a += [flag, str(path)]
        if self.append is not None:
            a += ["-append", self.append]
        for path, address in self.loads:
            a += ["-device", f"loader,file={path},addr={address:#x},force-raw=on"]
        if self.entry is not None:
            a += ["-device", f"loader,addr={self.entry:#x},cpu-num=0"]
        if self.halted:
            a += ["-S"]
        if self.no_reboot:
            a += ["-no-reboot"]
        if self.mcu_dir is not None:
            # the emulated power controller removes the supply by a shutdown request: the
            # machine then stops, as a unit that is off, until it is reset and continued
            a += ["-no-shutdown"]
        if self.deck_devices:
            a += ["-device", "virtio-gpu-device,xres=800,yres=480", "-device", "virtio-tablet-device",
                  "-device", "virtio-keyboard-device", "-device", "virtio-rng-device"]
        if self.ssh_port is None:
            a += ["-net", "none"]
        else:
            restrict = "restrict=on," if self.restrict_net else ""
            settings, client = "", ""
            if self.user_network is not None:
                client = str(ipaddress.IPv4Address(self.user_network["client"]))
                server = ipaddress.IPv4Address(self.user_network["server"])
                network = ipaddress.IPv4Network(f'{client}/{self.user_network["netmask"]}', strict=False)
                if server not in network or server == ipaddress.IPv4Address(client):
                    raise ValueError("user network requires distinct server and client in one subnet")
                settings = f"net={network},host={server},dhcpstart={client},"
            a += ["-netdev", f"user,id=n0,{settings}{restrict}hostfwd=tcp:127.0.0.1:{self.ssh_port}-{client}:22",
                  "-device", "virtio-net-device,netdev=n0"]
            if not self.deck_devices:
                a += ["-device", "virtio-rng-device"]
        if self.qmp is not None:
            a += ["-qmp", f"unix:{self.qmp},server=on,wait=off"]
        if self.gdb is not None:
            a += ["-chardev", f"socket,path={self.gdb},server=on,wait=off,id=gdb", "-gdb", "chardev:gdb"]
        if self.mcu_dir is not None:
            for mcu in MCUS:
                a += ["-chardev", f"socket,id=mcu-{mcu},path={self.mcu_dir / mcu},server=on,wait=off"]
        if self.nand_image is not None:
            a += ["-global", f"xdj-xz-gpmi.image={self.nand_image}"]
        if self.nand_fault is not None:
            a += ["-global", f"xdj-xz-gpmi.fault={self.nand_fault}"]
        if self.gpu2d_log is not None:
            a += ["-chardev", f"file,id=gpu2d,path={self.gpu2d_log}"]
        if self.void_log is not None:
            a += ["-chardev", f"file,id=void,path={self.void_log}"]
        for c in self.chardevs:
            a += ["-chardev", c]
        return a


def require(*paths):
    missing = [str(p) for p in paths if p is not None and not Path(p).exists()]
    if missing:
        raise SystemExit(f"missing {', '.join(missing)}")


def stock_uboot(uboot, console, payloads=(), halted=False, gdb=None, qmp=None, nand_image=None, nand_fault=None):
    """The captured stock U-Boot entered after its DDR plug-in, with optional extra images
    loaded raw, the debugger stub and the NAND chip's cells."""
    require(uboot)
    return Launch(loads=[(Path(uboot).resolve(), UBOOT_LOAD)] + [(Path(p).resolve(), a) for p, a in payloads],
                  entry=UBOOT_ENTRY, halted=halted, gdb=gdb, qmp=qmp,
                  nand_image=Path(nand_image).resolve() if nand_image else None, nand_fault=nand_fault,
                  serial=f"file:{Path(console).resolve()}")
