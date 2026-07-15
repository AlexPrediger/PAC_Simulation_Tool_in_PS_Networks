"""Tests for the command-line interface."""

import pytest

from pac_sim import __version__
from pac_sim.cli import build_parser, main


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


def test_serve_command_parses_host_and_port() -> None:
    args = build_parser().parse_args(["serve", "--host", "0.0.0.0", "--port", "9001"])
    assert args.command == "serve"
    assert args.host == "0.0.0.0"
    assert args.port == 9001
