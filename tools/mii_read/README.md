# mii-read

`mii-read ADDR REG [IFACE]` reads one MII register of the device at MDIO address ADDR on an Ethernet
interface's bus (default `eth0`), through the interface's driver, for the stock 3.0 image on the unit.
It reads only: SIOCGMIIPHY and SIOCGMIIREG, nothing that writes. Its first use: the LAN switch's PHY
identity, registers 2 and 3 at address 0, which the emulator's switch model answers with a stand-in.

Output: one line, `phy ADDR reg REG = 0xNNNN`, exit status 0. A failure prints the call and its errno
on standard error, exit status 1; a bad argument, exit status 2. ADDR and REG are 0 to 31, decimal or
`0x` hexadecimal. The vendor 3.0 FEC driver answers only while the interface is up with a PHY attached
(EINVAL when down, ENODEV without a PHY). Under the 7.3 kernel the FEC has a fixed link and an empty
`mdio` node, so these ioctls reach only the fixed link's emulated PHY: it is no use there.

Built in the stock container, with the stock image's compiler (GCC 4.9.4, no C library), into a static
ARM executable:

```sh
docker run --rm --platform linux/amd64 --network none \
  --mount type=bind,source=$PWD/tools/mii_read,target=/src,readonly \
  --mount type=bind,source=OUT,target=/out zlktr-stock-kbuild sh /src/build.sh
```

It is not in the stock root: at the sitting it is copied to the unit's `/tmp` over SSH with its SHA-256
checked, after the start capture (`take start --drained`, eth0 up), and run there. The built binary is
kept outside the repository, in the build store's `stock/tools/mii-read-<sha256, 12>`, with a
`manifest.json` naming the compiler, the source's hash and this repository's commit.
