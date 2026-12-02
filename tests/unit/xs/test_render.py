# SPDX-License-Identifier: GPL-3.0-only
"""The one renderer: JSON documents, shell words, device-tree source."""
import json
import subprocess

import pytest

from xzii_services.image import fdt
from xzii_services.util import render


def test_a_document_is_sorted_indented_and_ends_in_a_newline():
    assert render.document({'b': 1, 'a': [2]}) == '{\n  "a": [\n    2\n  ],\n  "b": 1\n}\n'


def test_a_value_never_becomes_shell_syntax():
    assert render.shell('cat', '/tmp/xs-load/kernel') == 'cat /tmp/xs-load/kernel'
    assert render.shell('umount', '/run/stick/my stick; reboot') == "umount '/run/stick/my stick; reboot'"
    assert render.shell('nanddump', '-l', 131072) == 'nanddump -l 131072'


def test_device_tree_source_compiles_to_what_it_says(tmp_path):
    (tmp_path / 'blob.bin').write_bytes(b'abc')
    source = render.its({'description': 'XDJ-XZ', '#address-cells': 1,
                         'images': {'one': {'data': render.Incbin('blob.bin'), 'load': 0x12000000}}})
    (tmp_path / 'x.its').write_text(source)
    blob = subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb', 'x.its'], cwd=tmp_path, capture_output=True, check=True).stdout
    tree = fdt.Tree(blob)
    assert tree.string('/', 'description') == 'XDJ-XZ' and tree.get('/images/one', 'data') == b'abc'
    assert tree.get('/images/one', 'load') == (0x12000000).to_bytes(4, 'big')
    with pytest.raises(ValueError):
        render.its({'description': 'a "quoted" word'})
    assert json.loads(render.document({'x': 1})) == {'x': 1}
