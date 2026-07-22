"""Tests for the FastAPI web frontend (REST + WebSocket)."""

# Starlette's httpx-based TestClient is only partially typed (it is mid-migration
# to httpx2), so basedpyright sees its request methods and responses as Unknown.
# Relax the "unknown type" rules for this HTTP-client-driven test file only,
# rather than loosening the project-wide strict config.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from pac_sim.api import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def _make_goose(client: TestClient, name: str, **body: object) -> str:
    payload: dict[str, object] = {"name": name, **body}
    response = client.post("/api/devices/goose", json=payload)
    assert response.status_code == 200, response.text
    return str(response.json()["id"])


def test_index_is_served(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "pac-sim" in response.text


def test_index_links_external_assets(client: TestClient) -> None:
    body = client.get("/").text
    assert "/static/styles.css" in body
    assert "/static/app.js" in body


def test_static_assets_are_served(client: TestClient) -> None:
    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert ":root" in css.text
    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "function createGoose" in js.text


def test_create_start_publish_delivers_between_devices(client: TestClient) -> None:
    relay = _make_goose(client, "RELAY", signals=[{"name": "trip", "kind": "bool", "value": False}])
    breaker = _make_goose(client, "BREAKER", subscribes_to=[relay])

    assert client.post(f"/api/devices/{relay}/start").status_code == 200
    assert client.post(f"/api/devices/{breaker}/start").status_code == 200
    client.post(f"/api/devices/goose/{relay}/signal", json={"name": "trip", "value": True})
    assert client.post(f"/api/devices/goose/{relay}/publish").status_code == 200

    devices = {d["id"]: d for d in client.get("/api/devices").json()}
    assert devices[relay]["online"] is True
    assert devices[breaker]["last_received"] == {"RELAY": [True]}

    types = [e["type"] for e in client.get("/api/events").json()]
    assert "goose.published" in types
    assert "goose.delivered" in types


def test_spoof_endpoint_forges_goose_without_setting_the_signal(client: TestClient) -> None:
    relay = _make_goose(client, "RELAY", signals=[{"name": "trip", "kind": "bool", "value": False}])
    breaker = _make_goose(client, "BREAKER", subscribes_to=[relay])
    assert client.post(f"/api/devices/{relay}/start").status_code == 200
    assert client.post(f"/api/devices/{breaker}/start").status_code == 200
    assert client.post(f"/api/devices/goose/{relay}/publish").status_code == 200

    response = client.post(f"/api/devices/goose/{relay}/spoof", json={"overrides": {"trip": True}})
    assert response.status_code == 200, response.text

    devices = {d["id"]: d for d in client.get("/api/devices").json()}
    assert devices[breaker]["last_received"] == {"RELAY": [True]}  # forgery delivered
    assert devices[relay]["signals"][0]["value"] is False  # real signal untouched
    assert "attack.injected" in [e["type"] for e in client.get("/api/events").json()]


def test_poison_endpoint_locks_out_a_genuine_trip(client: TestClient) -> None:
    relay = _make_goose(client, "RELAY", signals=[{"name": "trip", "kind": "bool", "value": False}])
    breaker = _make_goose(client, "BREAKER", subscribes_to=[relay])
    assert client.post(f"/api/devices/{relay}/start").status_code == 200
    assert client.post(f"/api/devices/{breaker}/start").status_code == 200
    assert client.post(f"/api/devices/goose/{relay}/publish").status_code == 200

    assert client.post(f"/api/devices/goose/{relay}/poison", json={}).status_code == 200
    # A real trip afterwards carries a lower stNum and is discarded as stale.
    client.post(f"/api/devices/goose/{relay}/signal", json={"name": "trip", "value": True})
    client.post(f"/api/devices/goose/{relay}/publish")

    devices = {d["id"]: d for d in client.get("/api/devices").json()}
    assert devices[breaker]["last_received"] == {"RELAY": [False]}  # genuine trip never arrived
    types = [e["type"] for e in client.get("/api/events").json()]
    assert "attack.injected" in types
    assert "goose.stale" in types


def test_set_signal_type_mismatch_returns_400(client: TestClient) -> None:
    relay = _make_goose(client, "RELAY", signals=[{"name": "trip", "kind": "bool", "value": False}])
    response = client.post(f"/api/devices/goose/{relay}/signal", json={"name": "trip", "value": 5})
    assert response.status_code == 400
    assert "bool" in response.json()["detail"]


def test_publish_on_stopped_device_returns_400(client: TestClient) -> None:
    relay = _make_goose(client, "RELAY", signals=[{"name": "trip", "kind": "bool", "value": True}])
    response = client.post(f"/api/devices/goose/{relay}/publish")
    assert response.status_code == 400
    assert "not running" in response.json()["detail"]


def test_modbus_write_then_read_over_live_server(client: TestClient) -> None:
    mb = client.post("/api/devices/modbus", json={"name": "MB"}).json()["id"]
    assert client.post(f"/api/devices/{mb}/start").status_code == 200
    write = client.post(
        f"/api/devices/modbus/{mb}/write",
        json={"table": "holding_registers", "address": 0, "values": [55]},
    )
    assert write.status_code == 200
    read = client.get(f"/api/devices/modbus/{mb}/read?table=holding_registers&address=0&count=1")
    assert read.json()["values"] == [55]


def test_gateway_bridges_goose_to_modbus_via_api(client: TestClient) -> None:
    relay = _make_goose(client, "RELAY", signals=[{"name": "trip", "kind": "bool", "value": False}])
    mb = client.post("/api/devices/modbus", json={"name": "MB"}).json()["id"]
    gw = client.post(
        "/api/devices/gateway",
        json={
            "name": "GW",
            "goose_id": relay,
            "modbus_id": mb,
            "mappings": [
                {
                    "direction": "goose_to_modbus",
                    "signal": "trip",
                    "table": "discrete_inputs",
                    "address": 0,
                }
            ],
        },
    ).json()["id"]
    for device_id in (relay, mb, gw):
        client.post(f"/api/devices/{device_id}/start")

    client.post(f"/api/devices/goose/{relay}/signal", json={"name": "trip", "value": True})
    client.post(f"/api/devices/goose/{relay}/publish")

    read = client.get(f"/api/devices/modbus/{mb}/read?table=discrete_inputs&address=0&count=1")
    assert read.json()["values"] == [1]


def test_websocket_streams_event_history(client: TestClient) -> None:
    _make_goose(client, "RELAY", signals=[{"name": "trip", "kind": "bool", "value": False}])
    with client.websocket_connect("/ws") as ws:
        event = ws.receive_json()
    assert event["type"] == "device.created"
    assert "RELAY" in event["summary"]


def test_delete_removes_device(client: TestClient) -> None:
    mb = client.post("/api/devices/modbus", json={"name": "MB"}).json()["id"]
    assert client.delete(f"/api/devices/{mb}").status_code == 200
    assert client.get("/api/devices").json() == []


def test_scenarios_list_and_load(client: TestClient) -> None:
    scenarios = client.get("/api/scenarios").json()
    assert scenarios and all("id" in s and "name" in s for s in scenarios)

    assert client.post("/api/scenarios/goose-to-modbus").status_code == 200
    names = {d["name"] for d in client.get("/api/devices").json()}
    assert names == {"RELAY", "BREAKER", "SCADA-MB", "GW"}

    assert client.post("/api/reset").status_code == 200
    assert client.get("/api/devices").json() == []


def test_unknown_scenario_returns_400(client: TestClient) -> None:
    assert client.post("/api/scenarios/nope").status_code == 400
