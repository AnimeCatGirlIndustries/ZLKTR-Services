// SPDX-License-Identifier: GPL-3.0-only
/* The tag list a Linux 3.0 kernel is started with, made from the device tree a modern loader or
 * kexec hands over.
 *
 * Stock loader A passes the 3.0 kernel tags: CORE, REVISION, MEM, CMDLINE, INITRD2, in that order
 * (lib_arm/bootm.c of U-Boot 2009.08; its configuration has the serial tag off). Loader B and kexec
 * pass a tree. This reads the tree and writes the same list, so the kernel cannot tell the routes
 * apart:
 *
 *   /memory reg                              MEM
 *   /chosen linux,initrd-start, -end         INITRD2, where the loader put the root
 *   /chosen bootargs                         CMDLINE, with fec_mac= added from the Ethernet address
 *
 * The address is the unit's and is in no package: loader B writes it to the node the ethernet0 alias
 * names, and `xs load` carries it over a kexec as xzii.utility.mac=.
 *
 * One word more than loader A's line, when the SoC's watchdog is found running: xzii.watchdog=1.
 * Loader B starts it before its jump and a kernel that had it open leaves it running at a kexec; it
 * cannot be stopped, and the root has to service it (watchdog.sh). Loader A leaves it off, and its
 * line never has the word.
 *
 * No libc, no global data that needs relocating, byte reads only (the tree may sit at any address
 * and the processor may fault on an unaligned word). The same file is compiled for the host by
 * tests/unit/tools/test_stock_shim.py, which calls xz_tags and xz_revision.
 */
typedef unsigned char u8;
typedef unsigned int u32;

enum {
	TAG_CORE = 0x54410001, TAG_MEM = 0x54410002, TAG_REVISION = 0x54410007,
	TAG_CMDLINE = 0x54410009, TAG_INITRD2 = 0x54420005,
	COMMAND_LINE = 1024,		/* COMMAND_LINE_SIZE of the 3.0 kernel, the NUL included */
	BOARD_REV_8 = 0x700,		/* the XZ in the board file's table of revisions */
};

/* Why no list was written; the negative of one of these is what xz_tags returns. */
enum {
	NOT_A_TREE = 1, NO_MEMORY, NO_COMMAND_LINE, BAD_ROOT_RANGE, COMMAND_LINE_TOO_LONG, NO_ROOM,
};

struct tree {
	const u8 *structure, *strings;
	u32 structure_size, strings_size;
};

static u32 be32(const u8 *p)
{
	return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3];
}

/* The structure block read once to its end token: every node closed, every property inside the
 * block with its name inside the strings. What follows can then take the first answer it finds.
 */
static int whole(const struct tree *t)
{
	const u8 *p = t->structure, *end = p + t->structure_size;
	u32 open = 0, nodes = 0;

	while (end - p >= 4) {
		u32 token = be32(p);

		p += 4;
		if (token == 1) {
			while (p < end && *p)
				p++;
			if (p == end)
				return 0;
			p += 4 - ((u32)(p - t->structure) & 3);	/* past the NUL, to the next word */
			open++, nodes++;
		} else if (token == 2) {
			if (!open--)
				return 0;
		} else if (token == 3) {
			u32 size;

			if (!open || end - p < 8)
				return 0;
			size = be32(p);
			if (size > (u32)(end - p - 8) || be32(p + 4) >= t->strings_size)
				return 0;
			p += 8 + ((size + 3) & ~3u);
		} else if (token == 9) {
			return nodes && !open;
		} else if (token != 4) {
			return 0;
		}
	}
	return 0;
}

static int open_tree(struct tree *t, const u8 *blob, u32 limit)
{
	u32 total, structure, strings, version;

	if (limit < 40 || be32(blob) != 0xd00dfeed)
		return 0;
	total = be32(blob + 4);
	structure = be32(blob + 8);
	strings = be32(blob + 12);
	version = be32(blob + 20);
	if (total < 40 || total > limit || version < 17 || be32(blob + 24) > 17)
		return 0;
	t->strings_size = be32(blob + 32);
	t->structure_size = be32(blob + 36);
	if (structure % 4 || structure > total || t->structure_size > total - structure ||
	    strings > total || t->strings_size > total - strings)
		return 0;
	t->structure = blob + structure;
	t->strings = blob + strings;
	/* every name in the strings ends inside them */
	if (t->strings_size && t->strings[t->strings_size - 1])
		return 0;
	return whole(t);
}

/* Is the node name `node` the path component at `path` (ended by '/' or the string's end)?
 * A component without a unit address also names a node that has one: "memory" is memory@10000000.
 */
static int names(const char *path, const char *node)
{
	int unit = 0;

	for (; *path && *path != '/'; path++, node++) {
		if (*path != *node)
			return 0;
		unit |= *path == '@';
	}
	return !*node || (!unit && *node == '@');
}

static int same(const char *a, const char *b)
{
	while (*a && *a == *b)
		a++, b++;
	return *a == *b;
}

/* The property `name` of the node at `path` ("" is the root, else "/a/b"), its length in *length;
 * 0 when the tree has no such node or property, or is damaged before it.
 */
static const u8 *property(const struct tree *t, const char *path, const char *name, u32 *length)
{
	const u8 *p = t->structure, *end = p + t->structure_size;
	const char *next = path;	/* the component the next node down has to be */
	u32 open = 0, on = 0, want = 0;	/* nodes open; of them, how many are on the path */
	const char *c;

	for (c = path; *c; c++)
		want += *c == '/';
	while (end - p >= 4) {
		u32 token = be32(p);

		p += 4;
		if (token == 1) {
			const char *node = (const char *)p;

			while (p < end && *p)
				p++;
			if (p == end)
				return 0;
			p += 4 - ((u32)(p - t->structure) & 3);	/* past the NUL, to the next word */
			if (open && on == open - 1 && on < want && names(next + 1, node)) {
				on++;
				for (next++; *next && *next != '/'; next++)
					;
			}
			open++;
		} else if (token == 2) {
			if (!open)
				return 0;
			if (open > 1 && on == open - 1) {	/* leaving a node on the path */
				if (on == want)
					return 0;		/* the node itself: it had no such property */
				on--;
				for (next--; *next != '/'; next--)
					;
			}
			if (!--open)
				return 0;
		} else if (token == 3) {
			u32 size, at;

			if (end - p < 8)
				return 0;
			size = be32(p);
			at = be32(p + 4);
			p += 8;
			if (size > (u32)(end - p) || at >= t->strings_size)
				return 0;
			if (open == want + 1 && on == want && same((const char *)t->strings + at, name)) {
				*length = size;
				return p;
			}
			p += (size + 3) & ~3u;
		} else if (token != 4) {
			return 0;	/* the end token, or damage */
		}
	}
	return 0;
}

/* A number of one or two cells that fits in 32 bits. */
static int cells(const u8 *p, u32 count, u32 *value)
{
	if (count == 2 && be32(p))
		return 0;
	*value = be32(p + 4 * (count - 1));
	return 1;
}

static u32 cell_count(const struct tree *t, const char *name, u32 otherwise)
{
	u32 length;
	const u8 *p = property(t, "", name, &length);

	return p && length == 4 ? be32(p) : otherwise;
}

static int hex(char c)
{
	return (c >= '0' && c <= '9') || ((c | 0x20) >= 'a' && (c | 0x20) <= 'f');
}

/* The value of the word `key` (which ends in '=') in a command line, when it is an Ethernet address
 * as text: 17 characters, then a space or the end.
 */
static const char *address_word(const char *line, const char *key)
{
	const char *p, *k;
	int i;

	for (p = line; *p; p++) {
		if (p != line && p[-1] != ' ')
			continue;
		for (k = key; *k && p[k - key] == *k; k++)
			;
		if (*k)
			continue;
		p += k - key;
		for (i = 0; i < 6; i++)		/* no division: the processor has none */
			if (!hex(p[3 * i]) || !hex(p[3 * i + 1]) || (i < 5 && p[3 * i + 2] != ':'))
				return 0;
		return p[17] == ' ' || !p[17] ? p : 0;
	}
	return 0;
}

static int has_word(const char *line, const char *key)
{
	const char *p, *k;

	for (p = line; *p; p++) {
		if (p != line && p[-1] != ' ')
			continue;
		for (k = key; *k && p[k - key] == *k; k++)
			;
		if (!*k)
			return 1;
	}
	return 0;
}

/* The revision word stock loader A hands the kernel (fsl_set_system_rev of U-Boot 2009.08, built
 * for the XZ): the silicon's identity and revision from the two analogue-block words it reads,
 * and the board's revision. The board file picks the XZ by the board bits.
 */
u32 xz_revision(u32 digprog_sololite, u32 digprog)
{
	u32 chip = (digprog_sololite >> 16) == 0x60 ? digprog_sololite : digprog;
	u32 revision = ((chip >> 16) & 0xff) << 12;

	revision |= ((chip >> 8) & 0xff) << 4;
	revision += 0x10;
	revision |= chip & 0xff;
	return revision | BOARD_REV_8;
}

/* Write the tag list for the tree at `blob` (no longer than `limit` bytes) into `out`, which has
 * room for `room` words. Returns the words written, or the negative of why none can be trusted.
 */
int xz_tags(const u8 *blob, u32 limit, u32 revision, u32 watchdog, u32 *out, u32 room)
{
	static const char digits[] = "0123456789abcdef";
	static const char fec_mac[] = " fec_mac=";
	static const char running[] = " xzii.watchdog=1";
	struct tree t;
	const u8 *reg, *args, *start, *end, *alias, *mac = 0;
	const char *carried = 0;
	u32 length, address_cells, size_cells, base, size, root = 0, root_end = 0;
	u32 line, added = 0, marked = watchdog ? sizeof(running) - 1 : 0, words, i, n;
	u8 *text;

	if (!open_tree(&t, blob, limit))
		return -NOT_A_TREE;

	address_cells = cell_count(&t, "#address-cells", 2);
	size_cells = cell_count(&t, "#size-cells", 1);
	reg = property(&t, "/memory", "reg", &length);
	if (!reg || address_cells < 1 || address_cells > 2 || size_cells < 1 || size_cells > 2 ||
	    length < 4 * (address_cells + size_cells) || !cells(reg, address_cells, &base) ||
	    !cells(reg + 4 * address_cells, size_cells, &size) || !size)
		return -NO_MEMORY;

	/* U-Boot skips a line's leading spaces and writes no tag for an empty one, which would leave
	 * the kernel on its built-in line: a packaged tree always has a line, so none is a refusal.
	 */
	args = property(&t, "/chosen", "bootargs", &length);
	if (!args || !length || args[length - 1])
		return -NO_COMMAND_LINE;
	while (*args == ' ')
		args++;
	if (!*args)
		return -NO_COMMAND_LINE;
	for (line = 0; args[line]; line++)
		;

	start = property(&t, "/chosen", "linux,initrd-start", &length);
	if (start && ((length != 4 && length != 8) || !cells(start, length / 4, &root)))
		return -BAD_ROOT_RANGE;
	end = property(&t, "/chosen", "linux,initrd-end", &length);
	if (end && ((length != 4 && length != 8) || !cells(end, length / 4, &root_end)))
		return -BAD_ROOT_RANGE;
	if (!start != !end || (start && root_end <= root))
		return -BAD_ROOT_RANGE;

	if (!has_word((const char *)args, fec_mac + 1)) {
		alias = property(&t, "/aliases", "ethernet0", &length);
		if (alias && length && !alias[length - 1] && alias[0] == '/')
			mac = property(&t, (const char *)alias, "local-mac-address", &length);
		/* an address a loader filled in: six bytes, not all zero, not a group address */
		if (mac && (length != 6 || (mac[0] & 1) || !(mac[0] | mac[1] | mac[2] | mac[3] | mac[4] | mac[5])))
			mac = 0;
		if (!mac)
			carried = address_word((const char *)args, "xzii.utility.mac=");
		if (mac || carried)
			added = sizeof(fec_mac) - 1 + 17;
	}
	if (line + added + marked >= COMMAND_LINE)
		return -COMMAND_LINE_TOO_LONG;

	/* the size U-Boot gives the command line's tag: header, text, NUL, and up to a word of slack */
	words = (8 + line + added + marked + 1 + 4) >> 2;
	if (5 + 3 + 4 + words + (start ? 4 : 0) + 2 > room)
		return -NO_ROOM;

	n = 0;
	out[n++] = 5, out[n++] = TAG_CORE, out[n++] = 0, out[n++] = 0, out[n++] = 0;
	out[n++] = 3, out[n++] = TAG_REVISION, out[n++] = revision;
	out[n++] = 4, out[n++] = TAG_MEM, out[n++] = size, out[n++] = base;
	out[n++] = words, out[n++] = TAG_CMDLINE;
	for (i = 0; i < words - 2; i++)
		out[n + i] = 0;
	text = (u8 *)&out[n];
	for (i = 0; i < line; i++)
		text[i] = args[i];
	text += line;
	if (added) {
		for (i = 0; i < sizeof(fec_mac) - 1; i++)
			text[i] = fec_mac[i];
		text += sizeof(fec_mac) - 1;
		for (i = 0; carried && i < 17; i++)
			text[i] = carried[i];
		for (i = 0; !carried && i < 6; i++) {
			text[3 * i] = digits[mac[i] >> 4];
			text[3 * i + 1] = digits[mac[i] & 15];
			if (i < 5)
				text[3 * i + 2] = ':';
		}
		text += 17;
	}
	for (i = 0; i < marked; i++)
		text[i] = running[i];
	n += words - 2;
	if (start)
		out[n++] = 4, out[n++] = TAG_INITRD2, out[n++] = root, out[n++] = root_end - root;
	out[n++] = 0, out[n++] = 0;
	return n;
}

#ifdef SHIM_TARGET
/* Where stock loader A puts the list, and where the 3.0 kernel's first page table begins. */
#define TAGS		0x10000100u
#define TAGS_END	0x10004000u
#define ANATOP		0x020c8000u
#define WDOG1_WCR	0x020bc000u	/* 16 bits; bit 2 is set while the watchdog runs, and cannot be cleared */

/* Called by shim.S with the tree's address; 0 when the list is written. */
u32 shim_main(const u8 *blob)
{
	u32 at = (u32)blob;
	u32 revision = xz_revision(*(volatile u32 *)(ANATOP + 0x280), *(volatile u32 *)(ANATOP + 0x260));

	/* a tree lying where the list goes would be overwritten while it is read */
	if (be32(blob) != 0xd00dfeed || (at < TAGS_END && at + be32(blob + 4) > TAGS))
		return 1;
	return xz_tags(blob, 0x100000, revision, *(volatile unsigned short *)WDOG1_WCR & 4,
		       (u32 *)TAGS, (TAGS_END - TAGS) / 4) <= 0;
}
#endif
