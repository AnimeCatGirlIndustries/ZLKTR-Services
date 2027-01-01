# SPDX-License-Identifier: MIT
"""What every verb exits with: one code per outcome, whichever module refused or failed."""
from zlktr_services import cli, holding, unit
from zlktr_services.util.errors import Refused


def run_raising(monkeypatch, failure):
    def action(args):
        raise failure
    monkeypatch.setattr(cli, 'list_images', action)
    return cli.main(['list'])


def test_a_refusal_from_any_module_exits_1(monkeypatch, capsys):
    assert run_raising(monkeypatch, Refused('not that')) == 1
    assert 'REFUSED: not that' in capsys.readouterr().err


def test_a_controller_another_changes_exits_75(monkeypatch):
    assert run_raising(monkeypatch, holding.Held('someone')) == holding.HELD == 75


def test_an_unanswering_controller_exits_3(monkeypatch):
    assert run_raising(monkeypatch, unit.Unreachable('no answer')) == 3


def test_an_unexpected_failure_exits_2(monkeypatch):
    assert run_raising(monkeypatch, OSError('disk')) == 2


def test_a_real_refusal_through_the_command(store, capsys):
    assert cli.main(['select', 'nothing-by-that-name']) == 1
    assert 'not in the catalog' in capsys.readouterr().err
