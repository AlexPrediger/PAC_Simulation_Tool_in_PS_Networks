"""Command-line interface for the PAC simulation tool."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from pac_sim import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pac-sim",
        description="Simulate communication in power supply networks.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=False)

    run = subparsers.add_parser("run", help="Run a simulation scenario.")
    run.add_argument("scenario", help="Path to the scenario definition file.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        print(f"Running scenario: {args.scenario}")
        return 0

    parser.print_help()
    return 0
