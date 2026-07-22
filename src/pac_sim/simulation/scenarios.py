"""Preset test setups the UI can load with one click.

Each `Scenario` is a declarative topology (GOOSE IEDs, Modbus devices, gateways and their
mappings). `load_scenario` clears the runtime and builds it, wiring subscriptions and gateway
mappings by device name, then starts everything so it is immediately live.

Example:
    The preset scenarios are keyed by id:

    ```{python}
    from pac_sim.simulation.scenarios import SCENARIOS

    print(sorted(SCENARIOS)[:3])
    print(sorted(SCENARIOS)[3:])
    print(SCENARIOS["goose-trip"].name)
    ```
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pac_sim.simulation.gateway import ModbusTable
from pac_sim.simulation.runtime import (
    DeviceError,
    GatewayMapping,
    SignalKind,
    SimulationRuntime,
)
from pac_sim.simulation.runtime import Signal as RuntimeSignal

Direction = Literal["goose_to_modbus", "modbus_to_goose"]
Table = Literal["coils", "discrete_inputs", "holding_registers", "input_registers"]


@dataclass(frozen=True)
class SignalSpec:
    """Declarative spec for one GOOSE signal (name, kind, initial value)."""

    name: str
    kind: SignalKind
    value: bool | int | float = False


@dataclass(frozen=True)
class GooseSpec:
    """Declarative spec for a GOOSE device: its signals and the devices it subscribes to."""

    name: str
    signals: tuple[SignalSpec, ...] = ()
    subscribes_to: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModbusSpec:
    """Declarative spec for a Modbus device (identified by name)."""

    name: str


@dataclass(frozen=True)
class MapSpec:
    """Declarative spec for one gateway mapping (a signal <-> a Modbus table address)."""

    direction: Direction
    signal: str
    table: Table
    address: int


@dataclass(frozen=True)
class GatewaySpec:
    """Declarative spec for a gateway: the two devices it links and their mappings."""

    name: str
    goose: str
    modbus: str
    mappings: tuple[MapSpec, ...] = ()
    poll_interval_ms: int = 1000


@dataclass(frozen=True)
class Scenario:
    """A preset topology (GOOSE/Modbus devices, gateways) the UI can load in one click."""

    id: str
    name: str
    description: str
    goose: tuple[GooseSpec, ...] = ()
    modbus: tuple[ModbusSpec, ...] = ()
    gateways: tuple[GatewaySpec, ...] = ()
    autostart: bool = True


_SCENARIO_LIST: tuple[Scenario, ...] = (
    Scenario(
        id="goose-trip",
        name="GOOSE protection trip",
        description="A protection relay trips a circuit breaker over GOOSE (peer-to-peer). "
        "Set RELAY.trip = true and Publish to fire it.",
        goose=(
            GooseSpec("RELAY", signals=(SignalSpec("trip", "bool"),)),
            GooseSpec("BREAKER", subscribes_to=("RELAY",)),
        ),
    ),
    Scenario(
        id="goose-to-modbus",
        name="GOOSE status → Modbus SCADA",
        description="A relay's trip goes to a breaker over GOOSE and is bridged into a Modbus "
        "discrete input for a legacy SCADA master to poll.",
        goose=(
            GooseSpec("RELAY", signals=(SignalSpec("trip", "bool"),)),
            GooseSpec("BREAKER", subscribes_to=("RELAY",)),
        ),
        modbus=(ModbusSpec("SCADA-MB"),),
        gateways=(
            GatewaySpec(
                "GW",
                goose="RELAY",
                modbus="SCADA-MB",
                mappings=(MapSpec("goose_to_modbus", "trip", "discrete_inputs", 0),),
            ),
        ),
    ),
    Scenario(
        id="modbus-to-goose",
        name="Modbus command → GOOSE",
        description="A SCADA master writes a command coil; the gateway scans it (500 ms) and "
        "publishes it as GOOSE to the breaker. Write coil 0 on SCADA-MB to see it.",
        goose=(
            GooseSpec("RELAY", signals=(SignalSpec("cmd", "bool"),)),
            GooseSpec("BREAKER", subscribes_to=("RELAY",)),
        ),
        modbus=(ModbusSpec("SCADA-MB"),),
        gateways=(
            GatewaySpec(
                "GW",
                goose="RELAY",
                modbus="SCADA-MB",
                mappings=(MapSpec("modbus_to_goose", "cmd", "coils", 0),),
                poll_interval_ms=500,
            ),
        ),
    ),
    Scenario(
        id="goose-poison",
        name="Poisoned GOOSE — high-stNum protection lockout (DoS)",
        description="CYBER-ATTACK DEMO. RELAY publishes trip=false to a breaker. A subscriber only "
        "acts on frames whose stNum advances, so an attacker forges ONE frame with a maxed-out "
        "stNum to poison that high-water mark. Steps: Start both, Publish RELAY (baseline). Click "
        "POISON on RELAY. Then simulate a real fault: set RELAY trip=true and Publish — the real "
        "trip carries a normal (lower) stNum, so the breaker DISCARDS it as stale (see the red "
        "'IGNORED stale frame' log line). Protection is locked out and the breaker stays closed on "
        "a fault — the inverse of a nuisance trip, and more dangerous (equipment damage).",
        goose=(
            GooseSpec("RELAY", signals=(SignalSpec("trip", "bool"),)),
            GooseSpec("BREAKER", subscribes_to=("RELAY",)),
        ),
    ),
    Scenario(
        id="goose-spoof",
        name="GOOSE spoofing attack (no authentication)",
        description="CYBER-ATTACK DEMO. RELAY publishes trip=false, a breaker subscribes, and a "
        "gateway mirrors the trip into a Modbus point a SCADA master polls. Base GOOSE has no "
        "authentication, so an attacker on the LAN can forge a frame as RELAY. Steps: Start all, "
        "Publish RELAY once (baseline). Then on RELAY set trip=true in the field but click SPOOF "
        "(not Set): RELAY's real trip stays false, yet BREAKER receives trip=true and SCADA-MB "
        "discrete_inputs[0] reads 1 — a breaker trip that never physically happened.",
        goose=(
            GooseSpec("RELAY", signals=(SignalSpec("trip", "bool"),)),
            GooseSpec("BREAKER", subscribes_to=("RELAY",)),
        ),
        modbus=(ModbusSpec("SCADA-MB"),),
        gateways=(
            GatewaySpec(
                "GW",
                goose="RELAY",
                modbus="SCADA-MB",
                mappings=(MapSpec("goose_to_modbus", "trip", "discrete_inputs", 0),),
            ),
        ),
    ),
    Scenario(
        id="concentrator",
        name="Data concentrator (2 IEDs → 1 Modbus)",
        description="Two IEDs (relay trip + meter current) are aggregated into ONE Modbus image "
        "by two gateways sharing the SCADA interface — how a real data concentrator works.",
        goose=(
            GooseSpec("RELAY", signals=(SignalSpec("trip", "bool"),)),
            GooseSpec("METER", signals=(SignalSpec("amps", "int"),)),
            GooseSpec("BREAKER", subscribes_to=("RELAY",)),
        ),
        modbus=(ModbusSpec("SCADA-MB"),),
        gateways=(
            GatewaySpec(
                "GW-RELAY",
                goose="RELAY",
                modbus="SCADA-MB",
                mappings=(MapSpec("goose_to_modbus", "trip", "discrete_inputs", 0),),
            ),
            GatewaySpec(
                "GW-METER",
                goose="METER",
                modbus="SCADA-MB",
                mappings=(MapSpec("goose_to_modbus", "amps", "holding_registers", 10),),
            ),
        ),
    ),
)

SCENARIOS: dict[str, Scenario] = {scenario.id: scenario for scenario in _SCENARIO_LIST}


async def load_scenario(runtime: SimulationRuntime, scenario_id: str) -> None:
    """Clear the runtime and build ``scenario_id``; start it if it autostarts.

    Raises:
        DeviceError: if ``scenario_id`` is not a known preset.
    """
    scenario = SCENARIOS.get(scenario_id)
    if scenario is None:
        raise DeviceError(f"unknown scenario {scenario_id!r}")

    await runtime.reset()
    ids: dict[str, str] = {}
    for spec in scenario.goose:
        signals = [RuntimeSignal(s.name, s.kind, s.value) for s in spec.signals]
        subscribes_to = [ids[name] for name in spec.subscribes_to]
        ids[spec.name] = runtime.create_goose_device(spec.name, signals, subscribes_to)
    for modbus_spec in scenario.modbus:
        ids[modbus_spec.name] = runtime.create_modbus_device(modbus_spec.name)
    for gw in scenario.gateways:
        mappings = [
            GatewayMapping(m.direction, m.signal, ModbusTable(m.table), m.address)
            for m in gw.mappings
        ]
        ids[gw.name] = runtime.create_gateway(
            gw.name, ids[gw.goose], ids[gw.modbus], mappings, gw.poll_interval_ms
        )

    if scenario.autostart:
        for device_id in ids.values():
            await runtime.start_device(device_id)
    runtime.events.emit("scenario.loaded", f"Loaded preset: {scenario.name}", scenario=scenario_id)
