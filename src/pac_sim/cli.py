"""Command-line interface for the PAC simulation tool."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from pac_sim import __version__


def build_parser() -> argparse.ArgumentParser:
    """Build the ``pac-sim`` argument parser (the ``run`` and ``serve`` subcommands)."""
    parser = argparse.ArgumentParser(
        prog="pac-sim",
        description="Simulate communication in power supply networks.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=False)

    run = subparsers.add_parser("run", help="Run a simulation scenario.")
    run.add_argument("scenario", help="Path to the scenario definition file.")

    serve = subparsers.add_parser("serve", help="Serve the web frontend.")
    serve.add_argument("--host", default="127.0.0.1", help="Bind address (default 127.0.0.1).")
    serve.add_argument("--port", type=int, default=8000, help="Bind port (default 8000).")

    return parser


def _serve(host: str, port: int) -> None:  # pragma: no cover - starts a blocking server
    import uvicorn

    uvicorn.run("pac_sim.api:app", host=host, port=port)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point: parse ``argv`` and dispatch to the chosen subcommand."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        print(f"Running scenario: {args.scenario}")
        return 0

    if args.command == "serve":
        print(f"Serving pac-sim web frontend on http://{args.host}:{args.port}")
        _serve(args.host, args.port)
        return 0

    parser.print_help()
    return 0
