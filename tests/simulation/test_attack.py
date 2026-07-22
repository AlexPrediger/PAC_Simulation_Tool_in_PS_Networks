"""GOOSE spoofing attack at the orchestration layer.

Exercises `SimulationRuntime.spoof_goose` and the ``goose-spoof`` preset: an attacker forges a GOOSE
frame impersonating a running IED, and the runtime routes it to that IED's subscribers and gateways
exactly as a genuine frame — proving the base protocol's lack of authentication end to end. The
teaching point each test pins down is that the *victim device's own data is never touched*; only the
wire (and everything downstream that trusts it) is poisoned.
"""

from __future__ import annotations

import pytest

from pac_sim.simulation import ModbusTable
from pac_sim.simulation.runtime import (
    DeviceError,
    GatewayMapping,
    Json,
    Signal,
    SimulationRuntime,
)
from pac_sim.simulation.scenarios import SCENARIOS, load_scenario


def _by_id(runtime: SimulationRuntime) -> dict[str, dict[str, Json]]:
    return {str(d["id"]): d for d in runtime.snapshot()}


def _types(runtime: SimulationRuntime) -> list[str]:
    return [e.type for e in runtime.events.history()]


async def test_spoof_delivers_forgery_while_victim_signal_stays_unchanged() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    await runtime.start_device(relay)
    await runtime.start_device(breaker)
    await runtime.publish(relay)  # baseline: genuine trip=false so the forgery reads as a change

    await runtime.spoof_goose(relay, {"trip": True})

    # The breaker received a trip …
    assert _by_id(runtime)[breaker]["last_received"] == {"RELAY": [True]}
    # … but the relay's own signal was never set — reality and the wire have diverged.
    relay_snapshot = _by_id(runtime)[relay]
    signals = relay_snapshot["signals"]
    assert isinstance(signals, list)
    assert signals[0] == {"name": "trip", "kind": "bool", "value": False}
    assert "attack.injected" in _types(runtime)


async def test_spoof_uses_stnum_ahead_of_the_victim() -> None:
    """The forged frame lands as a fresh event: its stNum is past the victim's current state."""
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    await runtime.start_device(relay)
    await runtime.start_device(breaker)
    await runtime.publish(relay)  # genuine stNum is now 1

    await runtime.spoof_goose(relay, {"trip": True})

    history = runtime.events.history()
    injected = next(e for e in history if e.type == "attack.injected")
    assert injected.detail["st_num"] == 2
    # The delivery caused by the forgery (the last one) reads as a fresh state change.
    delivered = [e for e in history if e.type == "goose.delivered"]
    assert delivered[-1].detail["state_changed"] is True
    assert delivered[-1].detail["st_num"] == 2


async def test_spoof_poisons_the_bridged_modbus_image() -> None:
    """The strongest consequence: SCADA polling Modbus sees a trip that never actually happened."""
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    modbus = runtime.create_modbus_device("SCADA-MB")
    gateway = runtime.create_gateway(
        "GW",
        relay,
        modbus,
        [GatewayMapping("goose_to_modbus", "trip", ModbusTable.DISCRETE_INPUTS, 0)],
    )
    for device in (relay, modbus, gateway):
        await runtime.start_device(device)
    await runtime.publish(relay)
    assert await runtime.modbus_read(modbus, ModbusTable.DISCRETE_INPUTS, 0, 1) == [0]

    await runtime.spoof_goose(relay, {"trip": True})

    # The forged trip was bridged into the Modbus point a SCADA master polls …
    assert await runtime.modbus_read(modbus, ModbusTable.DISCRETE_INPUTS, 0, 1) == [1]
    # … yet the relay never actually tripped.
    signals = _by_id(runtime)[relay]["signals"]
    assert isinstance(signals, list)
    assert signals[0] == {"name": "trip", "kind": "bool", "value": False}


async def test_spoof_rejects_a_wrongly_typed_override() -> None:
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    await runtime.start_device(relay)
    with pytest.raises(DeviceError):
        await runtime.spoof_goose(relay, {"trip": 5})


async def test_spoof_unknown_device_raises() -> None:
    runtime = SimulationRuntime()
    with pytest.raises(DeviceError):
        await runtime.spoof_goose("goose-404", {"trip": True})


async def test_poison_locks_out_a_genuine_trip() -> None:
    """Poisoned GOOSE: a maxed-out stNum makes the breaker discard the relay's real trip."""
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    await runtime.start_device(relay)
    await runtime.start_device(breaker)
    await runtime.publish(relay)  # baseline: breaker sees trip=false at stNum 1
    assert _by_id(runtime)[breaker]["last_received"] == {"RELAY": [False]}

    await runtime.poison_goose(relay)  # forge one frame with stNum = 2**32-1

    # The poison carried the benign current value, so nothing visibly changed …
    assert _by_id(runtime)[breaker]["last_received"] == {"RELAY": [False]}

    # … but now a REAL fault: the relay genuinely trips and publishes (a normal, lower stNum).
    runtime.set_signal(relay, "trip", True)
    await runtime.publish(relay)

    # The genuine trip was discarded as stale — the breaker never saw it (protection defeated),
    # even though the relay really did trip.
    assert _by_id(runtime)[breaker]["last_received"] == {"RELAY": [False]}
    relay_signals = _by_id(runtime)[relay]["signals"]
    assert isinstance(relay_signals, list)
    assert relay_signals[0] == {"name": "trip", "kind": "bool", "value": True}
    types = _types(runtime)
    assert "attack.injected" in types
    assert "goose.stale" in types


async def test_normal_increasing_publishes_are_not_gated() -> None:
    """Regression: the stNum gate only drops stale frames; increasing stNums still deliver."""
    runtime = SimulationRuntime()
    relay = runtime.create_goose_device("RELAY", [Signal("trip", "bool", False)], [])
    breaker = runtime.create_goose_device("BREAKER", [], [relay])
    await runtime.start_device(relay)
    await runtime.start_device(breaker)

    await runtime.publish(relay)  # stNum 1, trip=false
    runtime.set_signal(relay, "trip", True)
    await runtime.publish(relay)  # stNum 2, trip=true — must be delivered

    assert _by_id(runtime)[breaker]["last_received"] == {"RELAY": [True]}
    assert "goose.stale" not in _types(runtime)


async def test_goose_poison_scenario_builds_and_autostarts() -> None:
    assert "goose-poison" in SCENARIOS
    runtime = SimulationRuntime()
    await load_scenario(runtime, "goose-poison")
    names = {str(d["name"]) for d in runtime.snapshot()}
    assert {"RELAY", "BREAKER"} <= names
    assert all(d["online"] for d in runtime.snapshot())


async def test_goose_spoof_scenario_builds_relay_breaker_and_gateway() -> None:
    assert "goose-spoof" in SCENARIOS
    runtime = SimulationRuntime()
    await load_scenario(runtime, "goose-spoof")
    names = {str(d["name"]) for d in runtime.snapshot()}
    assert {"RELAY", "BREAKER", "SCADA-MB", "GW"} <= names
    # Autostarted, so the attack can be fired immediately.
    assert all(d["online"] for d in runtime.snapshot())
