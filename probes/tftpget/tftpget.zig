// SPDX-License-Identifier: GPL-3.0-only
// A TFTP read client for the bench: fetches NAME from HOST:PORT, hashes nothing, counts bytes and resends.
//   tftpget HOST PORT NAME [BLOCKSIZE] > file      (statistics on standard error)
// It asks for a block size only when one is given; without it the transfer is U-Boot's: 512-byte blocks.
const std = @import("std");
const linux = std.os.linux;

fn fail(comptime text: []const u8) noreturn {
    _ = linux.write(2, text.ptr, text.len);
    linux.exit(1);
}

fn parseAddress(text: []const u8) u32 {
    var parts: [4]u8 = undefined;
    var it = std.mem.splitScalar(u8, text, '.');
    var i: usize = 0;
    while (it.next()) |part| : (i += 1) {
        if (i >= 4) fail("bad address\n");
        parts[i] = std.fmt.parseInt(u8, part, 10) catch fail("bad address\n");
    }
    if (i != 4) fail("bad address\n");
    return @bitCast(parts);
}

pub fn main(init: std.process.Init.Minimal) void {
    var args = init.args.iterate();
    _ = args.next();
    const host = args.next() orelse fail("usage: tftpget HOST PORT NAME [BLOCKSIZE]\n");
    const port_text = args.next() orelse fail("usage: tftpget HOST PORT NAME [BLOCKSIZE]\n");
    const name = args.next() orelse fail("usage: tftpget HOST PORT NAME [BLOCKSIZE]\n");
    const block_text = args.next();
    const port = std.fmt.parseInt(u16, port_text, 10) catch fail("bad port\n");
    var block: usize = 512;

    const fd: i32 = @intCast(linux.socket(linux.AF.INET, linux.SOCK.DGRAM, 0));
    if (fd < 0) fail("socket\n");
    const timeout = linux.timeval{ .sec = 1, .usec = 0 };
    _ = linux.setsockopt(fd, linux.SOL.SOCKET, linux.SO.RCVTIMEO, @ptrCast(&timeout), @sizeOf(linux.timeval));

    var server = linux.sockaddr.in{ .family = linux.AF.INET, .port = std.mem.nativeToBig(u16, port), .addr = parseAddress(host), .zero = @splat(0) };
    var request: [600]u8 = undefined;
    var n: usize = 0;
    request[0] = 0;
    request[1] = 1;
    n = 2;
    @memcpy(request[n .. n + name.len], name);
    n += name.len;
    request[n] = 0;
    n += 1;
    @memcpy(request[n .. n + 6], "octet\x00");
    n += 6;
    if (block_text) |text| {
        @memcpy(request[n .. n + 8], "blksize\x00");
        n += 8;
        @memcpy(request[n .. n + text.len], text);
        n += text.len;
        request[n] = 0;
        n += 1;
    }

    var packet: [4 + 65464]u8 = undefined;
    var expect: u32 = 1;
    var total: u64 = 0;
    var resent: u32 = 0;
    var last: [4]u8 = undefined;
    var have_last = false;
    var silent: u32 = 0;
    _ = linux.sendto(fd, &request, n, 0, @ptrCast(&server), @sizeOf(linux.sockaddr.in));
    while (true) {
        var from: linux.sockaddr.in = undefined;
        var from_len: linux.socklen_t = @sizeOf(linux.sockaddr.in);
        const got = linux.recvfrom(fd, &packet, packet.len, 0, @ptrCast(&from), &from_len);
        const signed: isize = @bitCast(got);
        if (signed < 4) {
            silent += 1;
            if (silent > 10) fail("the server went silent\n");
            resent += 1;
            if (have_last) {
                _ = linux.sendto(fd, &last, 4, 0, @ptrCast(&server), @sizeOf(linux.sockaddr.in));
            } else {
                _ = linux.sendto(fd, &request, n, 0, @ptrCast(&server), @sizeOf(linux.sockaddr.in));
            }
            continue;
        }
        silent = 0;
        server.port = from.port; // the transfer's own port
        const code = packet[1];
        const number: u32 = (@as(u32, packet[2]) << 8) | packet[3];
        if (code == 5) fail("the server refused the name\n");
        if (code == 6) { // the options were accepted: this is the block size the server uses
            if (block_text) |text| block = std.fmt.parseInt(usize, text, 10) catch 512;
            last = .{ 0, 4, 0, 0 };
            have_last = true;
            _ = linux.sendto(fd, &last, 4, 0, @ptrCast(&server), @sizeOf(linux.sockaddr.in));
            continue;
        }
        if (code != 3) continue;
        if (number == (expect & 0xffff)) {
            const data = packet[4..got];
            var written: usize = 0;
            while (written < data.len) {
                const w = linux.write(1, data.ptr + written, data.len - written);
                const ws: isize = @bitCast(w);
                if (ws <= 0) fail("write\n");
                written += w;
            }
            total += data.len;
            expect += 1;
            last = .{ 0, 4, packet[2], packet[3] };
            have_last = true;
            _ = linux.sendto(fd, &last, 4, 0, @ptrCast(&server), @sizeOf(linux.sockaddr.in));
            if (data.len < block) break;
        } else if (have_last) {
            resent += 1;
            _ = linux.sendto(fd, &last, 4, 0, @ptrCast(&server), @sizeOf(linux.sockaddr.in));
        }
    }
    var line: [96]u8 = undefined;
    const text = std.fmt.bufPrint(&line, "bytes {d} blocks {d} block_size {d} resent {d}\n", .{ total, expect - 1, block, resent }) catch "done\n";
    _ = linux.write(2, text.ptr, text.len);
}
