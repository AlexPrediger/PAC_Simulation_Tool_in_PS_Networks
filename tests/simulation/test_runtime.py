"""Tests for the SimulationRuntime orchestration layer."""

from __future__ import annotations

import asyncio
from typing import cast

import pytest

from pac_sim.simulation import ModbusTable
from pac_sim.simulation.runtime import (
    DeviceError,
    GatewayMapping,
    Json,
    Signal,
    SimulationRuntime,
)


def _by_id(runtime: SimulationRuntime) -> dict[str, dict[str, Json]]:
    return {str(d["id"]): d for d in runtime.snapshot()}


def _types(runtime: SimulationRuntime) -> list[str]:
    return [e.type for e in runtime.events.history()]


def test_create_lists_device_with_offline_status() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    snap = _by_id(runtime)[relay]
    assert snap["name"] == "RELAY"
    assert snap["online"] is False
    assert "device.created" in _types(runtime)


async def test_start_and_stop_toggle_online() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    await runtime.start_device(relay)
    assert _by_id(runtime)[relay]["online"] is True
    await runtime.stop_device(relay)
    assert _by_id(runtime)[relay]["online"] is False
    assert {"device.started", "device.stopped"} <= set(_types(runtime))


async def test_goose_publish_delivers_to_subscriber() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    await runtime.start_device(relay)
    await runtime.start_device(breaker)

    runtime.set_signal(relay, "trip", True)
    await runtime.publish(relay)

    assert _by_id(runtime)[breaker]["last_received"] == {"RELAY": [True]}
    assert "goose.published" in _types(runtime)
    assert "goose.delivered" in _types(runtime)


async def test_stopped_subscriber_does_not_receive() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", True)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    await runtime.start_device(relay)  # breaker left stopped

    await runtime.publish(relay)
    assert _by_id(runtime)[breaker]["last_received"] == {}


async def test_publish_requires_running_device() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", True)], [])
    with pytest.raises(DeviceError):
        await runtime.publish(relay)


async def test_modbus_live_read_write_over_tcp() -> None:
    runtime = SimulationRuntime()
    mb = runtime.create_modbus_device("MB")
    await runtime.start_device(mb)
    try:
        await runtime.modbus_write(mb, ModbusTable.HOLDING_REGISTERS, 0, [123])
        assert await runtime.modbus_read(mb, ModbusTable.HOLDING_REGISTERS, 0, 1) == [123]
    finally:
        await runtime.shutdown()
    assert {"modbus.write", "modbus.read"} <= set(_types(runtime))


async def test_gateway_bridges_goose_to_live_modbus() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    mb = runtime.create_modbus_device("MB")
    gw = runtime.create_gateway(
        "GW", relay, mb, [GatewayMapping("goose_to_modbus", "trip", ModbusTable.DISCRETE_INPUTS, 0)]
    )
    await runtime.start_device(relay)
    await runtime.start_device(mb)
    await runtime.start_device(gw)
    try:
        runtime.set_signal(relay, "trip", True)
        await runtime.publish(relay)
        assert await runtime.modbus_read(mb, ModbusTable.DISCRETE_INPUTS, 0, 1) == [1]
    finally:
        await runtime.shutdown()
    assert "gateway.bridge" in _types(runtime)


async def test_pump_gateway_publishes_modbus_values_as_goose() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("cmd", "bool", False)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    mb = runtime.create_modbus_device("MB")
    gw = runtime.create_gateway(
        "GW", relay, mb, [GatewayMapping("modbus_to_goose", "cmd", ModbusTable.COILS, 0)]
    )
    for device in (relay, breaker, mb, gw):
        await runtime.start_device(device)
    try:
        # A command lands in the Modbus coil; pumping reads it back and the
        # gateway's GOOSE device publishes it on to the breaker.
        await runtime.modbus_write(mb, ModbusTable.COILS, 0, [1])
        await runtime.pump_gateway(gw)
        assert _by_id(runtime)[breaker]["last_received"] == {"RELAY": [True]}
        # The pumped value is reflected in the relay's displayed signal, too.
        relay_signals = _by_id(runtime)[relay]["signals"]
        assert relay_signals == [{"name": "cmd", "kind": "bool", "value": True}]
    finally:
        await runtime.shutdown()
    assert "gateway.pump" in _types(runtime)


async def test_running_gateway_polls_modbus_for_changes() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("cmd", "bool", False)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    mb = runtime.create_modbus_device("MB")
    gw = runtime.create_gateway(
        "GW",
        relay,
        mb,
        [GatewayMapping("modbus_to_goose", "cmd", ModbusTable.COILS, 0)],
        poll_interval_ms=20,
    )
    for device in (relay, breaker, mb, gw):
        await runtime.start_device(device)
    try:
        # A change lands in the Modbus store with no pump; the scan picks it up.
        await runtime.modbus_write(mb, ModbusTable.COILS, 0, [1])
        for _ in range(100):
            if _by_id(runtime)[breaker]["last_received"] == {"RELAY": [True]}:
                break
            await asyncio.sleep(0.02)
        assert _by_id(runtime)[breaker]["last_received"] == {"RELAY": [True]}
    finally:
        await runtime.shutdown()


async def test_stopped_gateway_does_not_poll() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("cmd", "bool", False)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    mb = runtime.create_modbus_device("MB")
    runtime.create_gateway(
        "GW",
        relay,
        mb,
        [GatewayMapping("modbus_to_goose", "cmd", ModbusTable.COILS, 0)],
        poll_interval_ms=20,
    )
    # Everything but the gateway is running.
    for device in (relay, breaker, mb):
        await runtime.start_device(device)
    try:
        await runtime.modbus_write(mb, ModbusTable.COILS, 0, [1])
        await asyncio.sleep(0.1)
        assert _by_id(runtime)[breaker]["last_received"] == {}  # no scan happened
    finally:
        await runtime.shutdown()


async def test_events_carry_sequence_metadata() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    mb = runtime.create_modbus_device("MB")
    gw = runtime.create_gateway(
        "GW", relay, mb, [GatewayMapping("goose_to_modbus", "trip", ModbusTable.DISCRETE_INPUTS, 0)]
    )
    for device in (relay, breaker, mb, gw):
        await runtime.start_device(device)
    try:
        runtime.set_signal(relay, "trip", True)
        await runtime.publish(relay)
        await runtime.pump_gateway(gw)
    finally:
        await runtime.shutdown()

    def last(event_type: str) -> dict[str, Json]:
        return next(e for e in reversed(runtime.events.history()) if e.type == event_type).detail

    assert "tal" in last("goose.published")  # for publisher staleness in the UI
    delivered = last("goose.delivered")
    assert delivered["source"] == relay
    assert delivered["target"] == breaker
    # A subscriber's state is what it received: stNum/sqNum + TAL for staleness.
    assert delivered["st_num"] == last("goose.published")["st_num"]
    assert "tal" in delivered
    # Bridge and pump are routed *through* the gateway, not around it.
    assert last("gateway.rx")["source"] == relay
    assert last("gateway.rx")["target"] == gw
    assert last("gateway.bridge")["source"] == gw
    assert last("gateway.bridge")["target"] == mb
    assert last("gateway.scan")["source"] == mb
    assert last("gateway.scan")["target"] == gw
    assert last("gateway.pump")["source"] == gw
    assert last("gateway.pump")["target"] == relay


async def test_publish_does_not_bridge_gateway_without_goose_to_modbus() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    mb = runtime.create_modbus_device("MB")
    # Only a modbus_to_goose mapping — this gateway does not consume GOOSE.
    gw = runtime.create_gateway(
        "GW", relay, mb, [GatewayMapping("modbus_to_goose", "trip", ModbusTable.COILS, 0)]
    )
    for device in (relay, mb, gw):
        await runtime.start_device(device)
    try:
        await runtime.publish(relay)
        types = [e.type for e in runtime.events.history()]
        assert "gateway.rx" not in types  # nothing was written to Modbus
        assert "gateway.bridge" not in types
    finally:
        await runtime.shutdown()


async def test_pump_requires_running_gateway() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("cmd", "bool", False)], [])
    mb = runtime.create_modbus_device("MB")
    gw = runtime.create_gateway(
        "GW", relay, mb, [GatewayMapping("modbus_to_goose", "cmd", ModbusTable.COILS, 0)]
    )
    with pytest.raises(DeviceError):
        await runtime.pump_gateway(gw)


async def test_gateway_bridge_failure_is_reported_not_raised() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("cmd", "int", 7)], [])
    mb = runtime.create_modbus_device("MB")
    gw = runtime.create_gateway(
        "GW", relay, mb, [GatewayMapping("goose_to_modbus", "cmd", ModbusTable.COILS, 0)]
    )
    await runtime.start_device(relay)
    await runtime.start_device(mb)
    await runtime.start_device(gw)
    try:
        await runtime.publish(relay)  # 7 into a coil is out of range — surfaced, not raised
    finally:
        await runtime.shutdown()
    assert "error" in _types(runtime)


async def test_delete_stops_and_removes_device() -> None:
    runtime = SimulationRuntime()
    mb = runtime.create_modbus_device("MB")
    await runtime.start_device(mb)
    await runtime.delete_device(mb)
    assert _by_id(runtime) == {}
    assert "device.deleted" in _types(runtime)


def test_set_signal_validates_type_strictly() -> None:
    runtime = SimulationRuntime()
    dev = runtime.create_goose_device(
        "D",
        [Signal("flag", "bool", False), Signal("count", "int", 0), Signal("mag", "float", 0.0)],
        [],
    )
    # Valid — including the one allowed widening (int -> float).
    runtime.set_signal(dev, "flag", True)
    runtime.set_signal(dev, "count", 7)
    runtime.set_signal(dev, "mag", 2)
    raw = cast(list[dict[str, Json]], _by_id(runtime)[dev]["signals"])
    values = {str(s["name"]): s["value"] for s in raw}
    assert values["flag"] is True
    assert values["count"] == 7
    assert isinstance(values["mag"], float) and values["mag"] == 2.0

    # Mismatches raise instead of silently converting.
    with pytest.raises(DeviceError):
        runtime.set_signal(dev, "flag", 5)  # int into bool
    with pytest.raises(DeviceError):
        runtime.set_signal(dev, "count", 3.9)  # float into int (no truncation)
    with pytest.raises(DeviceError):
        runtime.set_signal(dev, "mag", True)  # bool into float


def test_set_unknown_signal_raises() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    with pytest.raises(DeviceError):
        runtime.set_signal(relay, "nope", True)


def test_subscribe_to_unknown_source_raises() -> None:
    runtime = SimulationRuntime()
    with pytest.raises(DeviceError):
        runtime.create_goose_device("BREAKER", [], ["goose-999"])
