# SPDX-License-Identifier: MIT
"""The one way xs writes text another program reads: JSON documents, shell command lines for the controller, and
device-tree source for mkimage. Data in, text out; nothing is written by hand elsewhere."""
import json
import shlex

from zlktr_services.util import keep


def document(data):
    """A JSON document: two-space indent, keys sorted, ending in a newline."""
    return json.dumps(data, indent=2, sort_keys=True) + '\n'


def write(path, data):
    """Keep `data` at `path` as a JSON document."""
    keep.whole(path, document(data).encode())


def shell(*words):
    """One shell command from its words, each quoted where the shell would otherwise read it: a path or value never
    becomes syntax."""
    return shlex.join(str(word) for word in words)


def _value(value):
    if isinstance(value, Incbin):
        return f'/incbin/("{value.path}")'
    if isinstance(value, bool):
        raise TypeError('a device-tree property is a string, a cell list or a file')
    if isinstance(value, int):
        return f'<{value:#x}>'
    if isinstance(value, str):
        require_literal(value)
        return f'"{value}"'
    raise TypeError(f'not a device-tree value: {value!r}')


def require_literal(text):
    if any(c in text for c in '"\\\n'):
        raise ValueError(f'not a literal device-tree string: {text!r}')


class Incbin:
    """A property whose value is a file's bytes (`/incbin/`)."""

    def __init__(self, path):
        require_literal(path)
        self.path = path


def its(root):
    """Device-tree source from a node: {property: value} with nested {name: node} for children, in order. Values are
    strings, integers (one cell) or Incbin."""
    def node(name, body, depth):
        pad = '    ' * depth
        lines = [f'{pad}{name} {{']
        for key, value in body.items():
            if isinstance(value, dict):
                lines += node(key, value, depth + 1)
            else:
                lines.append(f'{pad}    {key} = {_value(value)};')
        lines.append(f'{pad}}};')
        return lines
    return '/dts-v1/;\n\n' + '\n'.join(node('/', root, 0)) + '\n'
