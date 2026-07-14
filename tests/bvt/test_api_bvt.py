"""Build verification test (BVT) for the web frontend.

Smoke-proves the critical path of the FastAPI app: create two GOOSE devices,
start them, publish, and confirm the exchange is delivered and recorded — the
same flow the browser drives.

Run just the smoke suite with ``uv run pytest -m bvt``.
"""

# See tests/api/test_app.py: Starlette's TestClient is only partially typed, so
# relax the "unknown type" rules for this HTTP-client-driven file only.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from pac_sim.api import create_app

pytestmark = pytest.mark.bvt


def test_bvt_web_publish_flow() -> None:
    with TestClient(create_app()) as client:
        assert client.get("/").status_code == 200
        relay = client.post(
            "/api/devices/goose",
            json={"name": "RELAY", "signals": [{"name": "trip", "kind": "bool", "value": False}]},
        ).json()["id"]
        breaker = client.post(
            "/api/devices/goose", json={"name": "BREAKER", "subscribes_to": [relay]}
        ).json()["id"]
        client.post(f"/api/devices/{relay}/start")
        client.post(f"/api/devices/{breaker}/start")
        client.post(f"/api/devices/goose/{relay}/signal", json={"name": "trip", "value": True})
        client.post(f"/api/devices/goose/{relay}/publish")

        devices = {d["id"]: d for d in client.get("/api/devices").json()}
        assert devices[breaker]["last_received"] == {"RELAY": [True]}
