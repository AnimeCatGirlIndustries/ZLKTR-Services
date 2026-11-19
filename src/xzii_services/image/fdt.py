# SPDX-License-Identifier: GPL-3.0-only
"""Bounded FDT property reader, shared by board DTB and inline FIT admission.

Offsets refer to the original bytes, so a verified FIT component can be extracted
without searching for its contents or depending on image ordering.
"""
import struct

MAGIC = 0xD00DFEED


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


class Tree:
    def __init__(self, data):
        require(len(data) >= 40, 'short FDT header')
        magic, total, start, strings, reserve, version, compatible, _, strings_len, size = struct.unpack_from('>10I', data)
        require(magic == MAGIC and 17 <= version and compatible <= 17, 'unsupported FDT header')
        require(40 <= total <= len(data), 'FDT size exceeds file')
        require(start % 4 == 0 and 40 <= start < start + size <= total, 'FDT structure bounds')
        require(40 <= strings <= strings + strings_len <= total, 'FDT strings bounds')
        require(start + size <= strings or strings + strings_len <= start, 'overlapping FDT blocks')
        require(40 <= reserve < total and reserve % 8 == 0, 'FDT reserve bounds')
        self.data, self.total, self.props, self.nodes = data, total, {}, set()
        pos, end, stack = start, start + size, []
        while pos + 4 <= end:
            token = struct.unpack_from('>I', data, pos)[0]
            pos += 4
            if token == 1:
                stop = data.find(b'\0', pos, end)
                require(stop >= pos, 'unterminated FDT node')
                try:
                    name = data[pos:stop].decode('ascii')
                except UnicodeError as error:
                    raise Invalid('non-ASCII FDT node') from error
                require('/' not in name and (bool(name) if stack else name == ''), 'invalid FDT node name')
                stack.append(name)
                path = '/' + '/'.join(stack[1:])
                require(path not in self.nodes, 'duplicate FDT node')
                self.nodes.add(path)
                pos = (stop + 4) & ~3
            elif token == 2:
                require(bool(stack), 'unbalanced FDT node')
                stack.pop()
            elif token == 3:
                require(bool(stack) and pos + 8 <= end, 'FDT property header bounds')
                length, name_at = struct.unpack_from('>2I', data, pos)
                pos += 8
                require(name_at < strings_len and pos + length <= end, 'FDT property bounds')
                stop = data.find(b'\0', strings + name_at, strings + strings_len)
                require(stop >= 0, 'unterminated FDT property name')
                try:
                    name = data[strings + name_at:stop].decode('ascii')
                except UnicodeError as error:
                    raise Invalid('non-ASCII FDT property') from error
                key = ('/' + '/'.join(stack[1:]), name)
                require(key not in self.props, 'duplicate FDT property')
                self.props[key] = (pos, length)
                pos = (pos + length + 3) & ~3
            elif token == 4:
                continue
            elif token == 9:
                require(not stack and '/' in self.nodes, 'incomplete FDT tree')
                return
            else:
                raise Invalid(f'unknown FDT token {token}')
        raise Invalid('FDT has no END token')

    def get(self, node, prop):
        require((node, prop) in self.props, f'missing FDT property {node}:{prop}')
        pos, length = self.props[node, prop]
        return self.data[pos:pos + length]

    def strings(self, node, prop):
        data = self.get(node, prop)
        require(data.endswith(b'\0'), f'not a string: {node}:{prop}')
        try:
            return data[:-1].decode('ascii').split('\0')
        except UnicodeError as error:
            raise Invalid(f'non-ASCII string: {node}:{prop}') from error

    def string(self, node, prop):
        values = self.strings(node, prop)
        require(len(values) == 1 and bool(values[0]), f'expected one string: {node}:{prop}')
        return values[0]

    def children(self, node):
        prefix = node.rstrip('/') + '/'
        return sorted(p for p in self.nodes if p.startswith(prefix) and '/' not in p[len(prefix):])
