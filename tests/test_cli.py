"""Tests for the command-line interface."""

from importlib.metadata import version as distribution_version

import pytest

from pac_sim import __version__
from pac_sim.cli import build_parser, main


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main([])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "usage" in captured.out.lower()


def test_version_is_defined() -> None:
    assert __version__


def test_version_matches_distribution_metadata() -> None:
    """`__version__` and the `pyproject.toml` version must not drift apart."""
    assert __version__ == distribution_version("pac-sim")


def test_serve_command_parses_host_and_port() -> None:
    args = build_parser().parse_args(["serve", "--host", "0.0.0.0", "--port", "9001"])
    assert args.command == "serve"
    assert args.host == "0.0.0.0"
    assert args.port == 9001
