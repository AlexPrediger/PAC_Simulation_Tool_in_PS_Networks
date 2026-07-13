"""Tests for the command-line interface."""

import pytest

from pac_sim import __version__
from pac_sim.cli import main


def test_run_command_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["run", "demo.yaml"])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "demo.yaml" in captured.out


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main([])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "usage" in captured.out.lower()


def test_version_is_defined() -> None:
    assert __version__
