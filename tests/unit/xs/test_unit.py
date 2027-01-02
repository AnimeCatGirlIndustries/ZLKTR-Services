# SPDX-License-Identifier: MIT
"""Commands on the controller, and what is said of one that failed."""
import json
import sys

import pytest

from zlktr_services import unit


def test_what_ssh_says_of_a_failure_is_passed_on_without_its_addresses(monkeypatch):
    says = 'import sys; sys.exit("ssh: connect to host 192.0.2.7 port 22: refused, 02:00:5e:00:53:01")'
    monkeypatch.setenv(unit.SSH_VARIABLE, json.dumps([sys.executable, '-c', says]))
    with pytest.raises(unit.Unreachable, match='refused') as failure:
        unit.run('true')
    assert '192.0.2.7' not in str(failure.value) and '02:00:5e' not in str(failure.value)
