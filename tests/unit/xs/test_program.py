# SPDX-License-Identifier: GPL-3.0-only
"""xs deck against a stand-in controller: a supervisor that starts the binary /run/deck.path names."""
import struct

import pytest

from xzii_services import unit
from xzii_services.delivery import program
from xzii_services.util.errors import Refused
from xzii_services.util.hashing import sha256

ARM = b'\x7fELF\x01\x01\x01' + bytes(11) + struct.pack('<H', 40) + bytes(30)


class Controller:
    def __init__(self, cmdline='console=ttymxc0 dev rdinit=/init', reads_path=True):
        self.cmdline, self.reads_path, self.files, self.pid, self.exe = cmdline, reads_path, {}, 100, '/usr/bin/deck'

    def run(self, command, data=None, timeout=30, check=True, named=False, fresh=False):
        say = lambda text: (text + '\n').encode()  # noqa: E731
        if command == 'cat /proc/cmdline':
            return say(self.cmdline)
        if command == 'pidof deck || true':
            return say(str(self.pid))
        if command.startswith('readlink /proc/'):
            return say(self.exe)
        if command == 'mkdir -p -m 700 /tmp/xs-deck':
            return b''
        if command == 'cat > /tmp/xs-deck/deck.new':
            self.files['/tmp/xs-deck/deck.new'] = data
            return b''
        if command.startswith('sha256sum '):
            return say(sha256(self.files[command.split()[1]]) + '  x')
        if command == 'chmod 755 /tmp/xs-deck/deck.new':
            return b''
        if command.startswith('mv /tmp/xs-deck/deck.new /tmp/xs-deck/deck'):
            self.files['/tmp/xs-deck/deck'] = self.files.pop('/tmp/xs-deck/deck.new')
            self.files['/run/deck.path'] = '/tmp/xs-deck/deck'
            return b''
        if command.startswith('rm -f /run/deck.path'):
            self.files.pop('/run/deck.path', None)
            return b''
        if command.startswith('kill -TERM'):
            # the supervisor starts the program again, from the named binary when it reads the path
            self.pid += 1
            named_binary = self.files.get('/run/deck.path') if self.reads_path else None
            self.exe = named_binary or '/usr/bin/deck'
            return b''
        raise AssertionError(command)


@pytest.fixture
def controller(monkeypatch):
    def make(**options):
        made = Controller(**options)
        monkeypatch.setattr(unit, 'run', made.run)
        monkeypatch.setattr(program.time, 'sleep', lambda s: None)
        return made
    return make


def test_a_development_build_replaces_the_program_and_back(controller, store):
    made = controller()
    program.run(ARM + b'program', say=lambda line: None)
    assert made.exe == '/tmp/xs-deck/deck' and made.files['/tmp/xs-deck/deck'] == ARM + b'program'
    program.back(say=lambda line: None)
    assert made.exe == '/usr/bin/deck' and '/run/deck.path' not in made.files


def test_only_an_arm_program_on_a_development_image(controller, store):
    controller()
    with pytest.raises(Refused, match='ARM executable'):
        program.run(b'#!/bin/sh\n', say=lambda line: None)
    controller(cmdline='console=ttymxc0 rdinit=/init')
    with pytest.raises(Refused, match='development'):
        program.run(ARM, say=lambda line: None)


def test_a_supervisor_that_does_not_read_the_path_is_named(controller, store):
    controller(reads_path=False)
    with pytest.raises(Refused, match='does not read /run/deck.path'):
        program.run(ARM, say=lambda line: None)
