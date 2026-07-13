"""Shared pytest fixtures for the test suite."""

from __future__ import annotations

import socket
from collections.abc import Callable

import pytest


@pytest.fixture
def free_port() -> Callable[[], int]:
    """Return a factory that hands out a free TCP port on the loopback interface.

    Call it once per port needed (a two-server test calls it twice)::

        server = Server(port=free_port())
    """

    def _free_port() -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    return _free_port
