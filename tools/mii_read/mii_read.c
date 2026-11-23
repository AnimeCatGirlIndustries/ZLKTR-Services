// SPDX-License-Identifier: GPL-3.0-only
/* mii-read ADDR REG [IFACE]: one MII register of a device on an Ethernet interface's MDIO bus, read
 * through the interface's driver, for the stock 3.0 image on the unit. It reads only: the two ioctls
 * it makes are SIOCGMIIPHY (which address the driver's PHY is at; the driver also reads that PHY's
 * register REG with it) and SIOCGMIIREG (the register REG of the device at ADDR). The write ioctl is
 * not in this file.
 *
 * Output, one line on standard output: `phy ADDR reg REG = 0xNNNN`, exit status 0. On a failure, one
 * line on standard error naming the call and its errno, and the exit status 1 (a bad argument: 2).
 * ADDR and REG are 0 to 31, decimal or 0x hexadecimal; IFACE defaults to eth0.
 *
 * Freestanding, as the stock container's compiler has no C library: the system calls are made
 * directly (ARM EABI: the number in r7, `svc 0`), no division. The vendor 3.0 FEC driver answers
 * these ioctls only while the interface is up and has a PHY attached (drivers/net/fec.c,
 * fec_enet_ioctl): EINVAL when it is down, ENODEV without a PHY.
 *
 * tests/unit/tools/test_mii_read.py compiles this file for the host with -DMII_READ_HOST and calls
 * mii_number.
 */
#define SIOCGMIIPHY 0x8947
#define SIOCGMIIREG 0x8948
#define IFNAMSIZ 16

/* the argument as a number from 0 to 31, or -1 */
int mii_number(const char *s)
{
	int value = 0, digits = 0, base = 10;

	if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) {
		base = 16;
		s += 2;
	}
	for (; *s; s++, digits++) {
		int d;

		if (*s >= '0' && *s <= '9')
			d = *s - '0';
		else if (base == 16 && (*s | 0x20) >= 'a' && (*s | 0x20) <= 'f')
			d = (*s | 0x20) - 'a' + 10;
		else
			return -1;
		value = value * base + d;
		if (value > 31)
			return -1;
	}
	return digits ? value : -1;
}

#ifndef MII_READ_HOST
#define NR_WRITE 4
#define NR_IOCTL 54
#define NR_EXIT_GROUP 248
#define NR_SOCKET 281

static long call(long nr, long a, long b, long c)
{
	register long r0 __asm__("r0") = a;
	register long r1 __asm__("r1") = b;
	register long r2 __asm__("r2") = c;
	register long r7 __asm__("r7") = nr;

	__asm__ volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
	return r0;
}

static void say(int fd, const char *s)
{
	long n = 0;

	while (s[n])
		n++;
	call(NR_WRITE, fd, (long)s, n);
}

/* a number below 1000 in decimal, by subtraction */
static char *decimal(char *p, unsigned v)
{
	char digits[3];
	int n = 0;

	do {
		unsigned d = 0;

		while (v >= 10)
			v -= 10, d++;
		digits[n++] = '0' + v;
		v = d;
	} while (v);
	while (n)
		*p++ = digits[--n];
	return p;
}

static int fail(const char *what, long result)
{
	char line[64], *p = line;
	const char *s;

	for (s = "mii-read: "; *s; s++)
		*p++ = *s;
	for (s = what; *s; s++)
		*p++ = *s;
	for (s = ": errno "; *s; s++)
		*p++ = *s;
	p = decimal(p, (unsigned)-result);
	*p++ = '\n';
	*p = 0;
	say(2, line);
	return 1;
}

struct mii {
	char name[IFNAMSIZ];
	unsigned short phy_id, reg_num, val_in, val_out;
	char pad[8];		/* struct ifreq is 32 bytes; the driver reads and writes its union */
};

static int run(int argc, char **argv)
{
	static const char digits[] = "0123456789abcdef";
	const char *iface = argc > 3 ? argv[3] : "eth0";
	struct mii request;
	char line[48], *p = line;
	const char *s;
	int addr, reg, i;
	long fd, r;

	if (argc < 3 || argc > 4 || (addr = mii_number(argv[1])) < 0 || (reg = mii_number(argv[2])) < 0) {
		say(2, "usage: mii-read ADDR REG [IFACE]   (ADDR and REG 0 to 31)\n");
		return 2;
	}
	for (i = 0; i < IFNAMSIZ; i++)
		request.name[i] = 0;
	for (i = 0; iface[i] && i < IFNAMSIZ - 1; i++)
		request.name[i] = iface[i];
	fd = call(NR_SOCKET, 2 /* AF_INET */, 2 /* SOCK_DGRAM */, 0);
	if (fd < 0)
		return fail("socket", fd);
	/* that the driver answers MII requests at all; it reads its own PHY's register REG */
	request.reg_num = reg;
	r = call(NR_IOCTL, fd, SIOCGMIIPHY, (long)&request);
	if (r < 0)
		return fail("SIOCGMIIPHY", r);
	request.phy_id = addr;
	request.reg_num = reg;
	r = call(NR_IOCTL, fd, SIOCGMIIREG, (long)&request);
	if (r < 0)
		return fail("SIOCGMIIREG", r);
	for (s = "phy "; *s; s++)
		*p++ = *s;
	p = decimal(p, addr);
	for (s = " reg "; *s; s++)
		*p++ = *s;
	p = decimal(p, reg);
	for (s = " = 0x"; *s; s++)
		*p++ = *s;
	for (i = 12; i >= 0; i -= 4)
		*p++ = digits[(request.val_out >> i) & 15];
	*p++ = '\n';
	*p = 0;
	say(1, line);
	return 0;
}

/* the stack at entry: argc, then the argument pointers */
void start(long *stack)
{
	call(NR_EXIT_GROUP, run((int)stack[0], (char **)(stack + 1)), 0, 0);
}

__asm__(".text\n.global _start\n_start:\n\tmov r0, sp\n\tbl start\n");
#endif
