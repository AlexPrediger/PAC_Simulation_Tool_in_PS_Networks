"""Tests for the preset scenario registry."""

from __future__ import annotations

import pytest

from pac_sim.simulation.runtime import DeviceError, Json, SimulationRuntime
from pac_sim.simulation.scenarios import SCENARIOS, load_scenario


def _by_name(runtime: SimulationRuntime) -> dict[str, dict[str, Json]]:
    return {str(d["name"]): d for d in runtime.snapshot()}


async def test_every_scenario_loads_and_starts() -> None:
    for scenario_id in SCENARIOS:
        runtime = SimulationRuntime()
        try:
            await load_scenario(runtime, scenario_id)
            devices = runtime.snapshot()
            assert devices, f"{scenario_id} created no devices"
            assert all(d["online"] for d in devices), f"{scenario_id} did not start all devices"
        finally:
            await runtime.shutdown()


async def test_goose_to_modbus_scenario_topology() -> None:
    runtime = SimulationRuntime()
    try:
        await load_scenario(runtime, "goose-to-modbus")
        by_name = _by_name(runtime)
        assert set(by_name) == {"RELAY", "BREAKER", "SCADA-MB", "GW"}
        # BREAKER subscribes to RELAY; GW bridges RELAY into SCADA-MB.
        assert by_name["BREAKER"]["subscriptions"] == [by_name["RELAY"]["id"]]
        assert by_name["GW"]["goose_id"] == by_name["RELAY"]["id"]
        assert by_name["GW"]["modbus_id"] == by_name["SCADA-MB"]["id"]
    finally:
        await runtime.shutdown()


async def test_load_scenario_replaces_previous_devices() -> None:
    runtime = SimulationRuntime()
    try:
        await load_scenario(runtime, "concentrator")
        # RELAY, METER, BREAKER, SCADA-MB, GW-RELAY, GW-METER
        assert len(runtime.snapshot()) == 6
        await load_scenario(runtime, "goose-trip")  # replaces
        assert {str(d["name"]) for d in runtime.snapshot()} == {"RELAY", "BREAKER"}
    finally:
        await runtime.shutdown()


async def test_reset_removes_all_devices_and_emits_marker() -> None:
    runtime = SimulationRuntime()
    await load_scenario(runtime, "goose-trip")
    await runtime.reset()
    assert runtime.snapshot() == []
    # The marker lets clients clear their sequence/log.
    assert "reset" in [e.type for e in runtime.events.history()]


async def test_unknown_scenario_raises() -> None:
    runtime = SimulationRuntime()
    with pytest.raises(DeviceError):
        await load_scenario(runtime, "does-not-exist")
