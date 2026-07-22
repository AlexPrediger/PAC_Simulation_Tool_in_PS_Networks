"""In-memory orchestration runtime behind the web frontend.

Holds a live registry of devices the user creates at runtime — GOOSE IEDs, Modbus TCP servers, and
Modbus↔GOOSE gateways — and drives them:

* **lifecycle** — start/stop each device; a Modbus device binds a real TCP socket while running, a
  GOOSE device is gated on its running flag;
* **communication** — publishing a GOOSE device routes its frame to every running device subscribed
  to it (device-to-device) and to any attached gateway (which writes the values into the Modbus
  live datastore);
* **observability** — every step (start/stop, publish, deliver, bridge, Modbus read/write) is
  recorded on an `EventBus` that the API streams to the browser, so the whole exchange is visible
  as it happens.

The runtime is deliberately UI-facing and mutable; the protocol libraries it composes
(``pac_sim.protocols``) stay pure and are unaware of it.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import socket
import time
from collections import deque
from collections.abc import Generator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from pac_sim.protocols.iec61850 import (
    IED,
    BasicType,
    DataAttribute,
    DataObject,
    DataSet,
    FunctionalConstraint,
    GooseAttacker,
    GooseDevice,
    GooseReception,
    GooseValue,
    LogicalDevice,
    LogicalNode,
    decode_goose_pdu,
)
from pac_sim.protocols.iec61850.goose import GooseFrame
from pac_sim.protocols.legacy.modbus import ModbusDevice, ModbusError, ModbusTcpSimulator
from pac_sim.simulation.gateway import ModbusTable, ProtocolGateway

# JSON-native values allowed in an event's detail payload.
Json = bool | int | float | str | None | list["Json"] | dict[str, "Json"]

SignalKind = Literal["bool", "int", "float"]

_BASIC_TYPE: dict[SignalKind, BasicType] = {
    "bool": BasicType.BOOLEAN,
    "int": BasicType.INT32,
    "float": BasicType.FLOAT32,
}

# The stNum a "Poisoned GOOSE" attack injects: the 32-bit maximum, so no genuine frame can ever
# exceed it and every real event afterwards is discarded as stale (a permanent protection lockout).
_POISON_ST_NUM = 4_294_967_295


class DeviceError(Exception):
    """A user-facing runtime error (bad request against the device registry)."""


class DeviceStatus(StrEnum):
    STOPPED = "stopped"
    RUNNING = "running"


class DeviceKind(StrEnum):
    GOOSE = "goose"
    MODBUS = "modbus"
    GATEWAY = "gateway"


@dataclass
class Signal:
    """A named scalar a GOOSE device publishes."""

    name: str
    kind: SignalKind
    value: bool | int | float


@dataclass
class SimEvent:
    """One recorded communication/lifecycle step."""

    seq: int
    timestamp: float
    type: str
    summary: str
    detail: dict[str, Json] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Json]:
        """Serialize the event to a JSON-friendly dict (as sent to the UI)."""
        return {
            "seq": self.seq,
            "timestamp": self.timestamp,
            "type": self.type,
            "summary": self.summary,
            "detail": self.detail,
        }


class EventBus:
    """Bounded event history plus fan-out to live async subscribers.

    A subscriber receives `SimEvent`s, or ``None`` as a sentinel telling it to stop (pushed by
    `EventBus.close` on shutdown).

    Example:
        ```{python}
        from pac_sim.simulation.runtime import EventBus

        bus = EventBus()
        event = bus.emit("device.created", "Created X", device="modbus-1")
        print(event.type)
        print([e.summary for e in bus.history()])
        ```
    """

    def __init__(self, history: int = 500) -> None:
        self._history: deque[SimEvent] = deque(maxlen=history)
        self._queues: set[asyncio.Queue[SimEvent | None]] = set()
        self._seq = itertools.count(1)

    def emit(self, type: str, summary: str, **detail: Json) -> SimEvent:
        """Record an event, fan it out to subscribers, and return it."""
        event = SimEvent(next(self._seq), time.time(), type, summary, detail)
        self._history.append(event)
        for queue in self._queues:
            queue.put_nowait(event)
        return event

    def history(self) -> list[SimEvent]:
        """Return the retained events, oldest first (bounded by the history size)."""
        return list(self._history)

    def close(self) -> None:
        """Wake every subscriber with a stop sentinel so streams can end."""
        for queue in self._queues:
            queue.put_nowait(None)

    @contextlib.contextmanager
    def subscribe(self) -> Generator[asyncio.Queue[SimEvent | None]]:
        """Context manager yielding a queue of live events; unsubscribes on exit."""
        queue: asyncio.Queue[SimEvent | None] = asyncio.Queue()
        self._queues.add(queue)
        try:
            yield queue
        finally:
            self._queues.discard(queue)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _goose_value_json(value: GooseValue) -> Json:
    if isinstance(value.value, list):
        return [_goose_value_json(member) for member in value.value]
    return value.value


def _goose_value_for(kind: SignalKind, value: bool | int | float) -> GooseValue:
    """Wrap a scalar as the `GooseValue` its signal kind serialises to on the wire."""
    if kind == "bool":
        return GooseValue.boolean(bool(value))
    if kind == "int":
        return GooseValue.integer(int(value))
    return GooseValue.float32(float(value))


def _validate_signal(kind: SignalKind, name: str, value: bool | int | float) -> bool | int | float:
    """Enforce a value matches its signal's declared type.

    Strict — a mismatch raises rather than silently converting — with the one lossless widening
    allowed: an ``int`` is accepted where a ``float`` is declared (``2`` → ``2.0``). ``bool`` is
    checked first since it subclasses ``int`` in Python.
    """
    if kind == "bool":
        if not isinstance(value, bool):
            raise DeviceError(f"signal {name!r} is bool, got {type(value).__name__} {value!r}")
        return value
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise DeviceError(f"signal {name!r} is int, got {type(value).__name__} {value!r}")
        return value
    if isinstance(value, bool):  # value is otherwise int | float here
        raise DeviceError(f"signal {name!r} is float, got bool {value!r}")
    return float(value)


class _GooseNode:
    """A managed GOOSE IED: its model, control block, and subscriptions."""

    def __init__(self, device_id: str, name: str, appid: int, signals: list[Signal]) -> None:
        self.id = device_id
        self.name = name
        self.appid = appid
        self.signals = signals
        self.status = DeviceStatus.STOPPED
        self.gocb_ref = f"{name}LD0/LLN0$GO$gcb"
        self.dataset_ref = f"{name}LD0/LLN0$DS"
        self.subscriptions: list[str] = []  # source device ids
        self.last_received: dict[str, list[Json]] = {}
        # Highest stNum accepted from each source. A real IED treats a frame at or below this
        # high-water mark as a stale retransmission and ignores it — the property the high-stNum
        # ("Poisoned GOOSE") attack abuses to lock a subscriber out of genuine events.
        self.stnum_watermark: dict[str, int] = {}

        ied = IED(name)
        ld = ied.add(LogicalDevice("LD0"))
        ln = ld.add(LogicalNode("GGIO1"))
        for signal in signals:
            do = ln.add(DataObject(signal.name))
            do.add(
                DataAttribute(
                    "stVal", _BASIC_TYPE[signal.kind], FunctionalConstraint.ST, value=signal.value
                )
            )
        self.ied = ied
        self.dataset = DataSet("DS", [f"LD0/GGIO1.{s.name}.stVal" for s in signals])
        self.device = GooseDevice(ied)
        if signals:
            self.device.add_control_block(
                self.gocb_ref, self.dataset, self.dataset_ref, name, appid=appid
            )

    def set_signal(self, name: str, value: bool | int | float) -> bool | int | float:
        signal = next((s for s in self.signals if s.name == name), None)
        if signal is None:
            raise DeviceError(f"device {self.name!r} has no signal {name!r}")
        validated = _validate_signal(signal.kind, name, value)
        signal.value = validated
        attribute = self.ied.resolve(f"LD0/GGIO1.{name}.stVal")
        assert isinstance(attribute, DataAttribute)
        attribute.value = validated
        return validated

    def refresh_from_model(self) -> None:
        """Sync the displayed signal values from the IED model.

        The gateway's Modbus→GOOSE step writes values directly into the IED attributes, so pull
        them back into the signal list the UI reads.
        """
        for signal in self.signals:
            attribute = self.ied.resolve(f"LD0/GGIO1.{signal.name}.stVal")
            assert isinstance(attribute, DataAttribute)
            value = attribute.value
            if not isinstance(value, str):  # signals are only bool/int/float
                signal.value = value

    def snapshot(self) -> dict[str, Json]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": DeviceKind.GOOSE.value,
            "status": self.status.value,
            "online": self.status is DeviceStatus.RUNNING,
            "appid": self.appid,
            "gocb_ref": self.gocb_ref,
            "signals": [{"name": s.name, "kind": s.kind, "value": s.value} for s in self.signals],
            "subscriptions": list(self.subscriptions),
            "last_received": {k: list(v) for k, v in self.last_received.items()},
        }


class _ModbusNode:
    """A managed Modbus device served over a real TCP socket while running."""

    def __init__(self, device_id: str, name: str, host: str, port: int) -> None:
        self.id = device_id
        self.name = name
        self.status = DeviceStatus.STOPPED
        self.device = ModbusDevice(unit_id=1)
        self.simulator = ModbusTcpSimulator(self.device, host=host, port=port)

    @property
    def host(self) -> str:
        return self.simulator.host

    @property
    def port(self) -> int:
        return self.simulator.port

    def snapshot(self) -> dict[str, Json]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": DeviceKind.MODBUS.value,
            "status": self.status.value,
            "online": self.status is DeviceStatus.RUNNING,
            "host": self.host,
            "port": self.port,
        }


@dataclass
class GatewayMapping:
    """One Modbus↔GOOSE value mapping in a gateway."""

    direction: Literal["goose_to_modbus", "modbus_to_goose"]
    signal: str
    table: ModbusTable
    address: int


class _GatewayNode:
    """A managed gateway bridging a GOOSE device and a Modbus device."""

    def __init__(
        self,
        device_id: str,
        name: str,
        goose: _GooseNode,
        modbus: _ModbusNode,
        mappings: list[GatewayMapping],
        poll_interval_ms: int,
    ) -> None:
        self.id = device_id
        self.name = name
        self.status = DeviceStatus.STOPPED
        self.goose = goose
        self.modbus = modbus
        self.mappings = mappings
        self.poll_interval_ms = poll_interval_ms
        # Modbus has no unsolicited reporting, so a real gateway scans it on a
        # cycle. These track the poll task and the last-scanned values so we only
        # republish on change (report-by-exception).
        self.poll_task: asyncio.Task[None] | None = None
        self.last_scan: tuple[int, ...] | None = None
        self.gateway = ProtocolGateway(modbus.simulator, goose.device)
        for mapping in mappings:
            if mapping.direction == "goose_to_modbus":
                index = _signal_index(goose, mapping.signal)
                self.gateway.map_goose_to_modbus(
                    goose.appid, goose.gocb_ref, index, mapping.table, mapping.address
                )
            else:
                self.gateway.map_modbus_to_goose(
                    mapping.table, mapping.address, f"LD0/GGIO1.{mapping.signal}.stVal"
                )

    @property
    def bridges_goose_to_modbus(self) -> bool:
        return any(m.direction == "goose_to_modbus" for m in self.mappings)

    @property
    def polls_modbus(self) -> bool:
        return any(m.direction == "modbus_to_goose" for m in self.mappings)

    def snapshot(self) -> dict[str, Json]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": DeviceKind.GATEWAY.value,
            "status": self.status.value,
            "online": self.status is DeviceStatus.RUNNING,
            "goose_id": self.goose.id,
            "modbus_id": self.modbus.id,
            "poll_interval_ms": self.poll_interval_ms,
            "polls_modbus": self.polls_modbus,
            "mappings": [
                {
                    "direction": m.direction,
                    "signal": m.signal,
                    "table": m.table.value,
                    "address": m.address,
                }
                for m in self.mappings
            ],
        }


def _signal_index(goose: _GooseNode, signal: str) -> int:
    for index, member in enumerate(goose.signals):
        if member.name == signal:
            return index
    raise DeviceError(f"device {goose.name!r} has no signal {signal!r}")


_Node = _GooseNode | _ModbusNode | _GatewayNode


class SimulationRuntime:
    """Live registry of devices plus the operations the API exposes.

    Example:
        Devices can be created and inspected without starting them (no sockets
        are bound until ``start_device``):

        ```{python}
        from pac_sim.simulation.runtime import Signal, SimulationRuntime

        runtime = SimulationRuntime()
        _ = runtime.create_goose_device("Relay", [Signal("trip", "bool", False)], [])
        print([d["name"] for d in runtime.snapshot()])
        ```
    """

    def __init__(self) -> None:
        self.events = EventBus()
        self._goose: dict[str, _GooseNode] = {}
        self._modbus: dict[str, _ModbusNode] = {}
        self._gateways: dict[str, _GatewayNode] = {}
        self._ids = itertools.count(1)
        self._appids = itertools.count(0x1000)

    # -- inventory ---------------------------------------------------------
    def snapshot(self) -> list[dict[str, Json]]:
        """Return a UI snapshot dict for every device (GOOSE, Modbus, gateway)."""
        nodes: list[_Node] = [
            *self._goose.values(),
            *self._modbus.values(),
            *self._gateways.values(),
        ]
        return [node.snapshot() for node in nodes]

    def _new_id(self, kind: DeviceKind) -> str:
        return f"{kind.value}-{next(self._ids)}"

    def _require_goose(self, device_id: str) -> _GooseNode:
        node = self._goose.get(device_id)
        if node is None:
            raise DeviceError(f"no GOOSE device {device_id!r}")
        return node

    def _require_modbus(self, device_id: str) -> _ModbusNode:
        node = self._modbus.get(device_id)
        if node is None:
            raise DeviceError(f"no Modbus device {device_id!r}")
        return node

    def _find(self, device_id: str) -> _Node:
        node: _Node | None = (
            self._goose.get(device_id)
            or self._modbus.get(device_id)
            or self._gateways.get(device_id)
        )
        if node is None:
            raise DeviceError(f"no device {device_id!r}")
        return node

    # -- creation ----------------------------------------------------------
    def create_goose_device(
        self, name: str, signals: Sequence[Signal], subscribes_to: Sequence[str]
    ) -> str:
        """Create a GOOSE device with the given signals and subscriptions; return its id.

        Raises:
            DeviceError: if a device listed in ``subscribes_to`` does not exist.
        """
        device_id = self._new_id(DeviceKind.GOOSE)
        node = _GooseNode(device_id, name, next(self._appids), list(signals))
        for source_id in subscribes_to:
            self._subscribe(node, source_id)
        self._goose[device_id] = node
        self.events.emit(
            "device.created", f"Created GOOSE device {name}", device=device_id, name=name
        )
        return device_id

    def _subscribe(self, subscriber: _GooseNode, source_id: str) -> None:
        source = self._require_goose(source_id)
        subscriber.subscriptions.append(source_id)
        source_name = source.name

        def on_receive(reception: GooseReception) -> None:
            values = [_goose_value_json(value) for value in reception.message.data]
            st_num = reception.message.st_num
            watermark = subscriber.stnum_watermark.get(source_name)
            if watermark is not None and st_num < watermark:
                # Below the high-water mark → a stale/old frame a real IED discards. After a
                # high-stNum poisoning frame, this is where genuine trips are silently dropped.
                self.events.emit(
                    "goose.stale",
                    f"{source_name} → {subscriber.name}: IGNORED stale frame "
                    f"stNum={st_num} ≤ last accepted {watermark} — {values}",
                    source=source.id,
                    target=subscriber.id,
                    st_num=st_num,
                    watermark=watermark,
                    values=values,
                )
                return
            subscriber.stnum_watermark[source_name] = st_num
            subscriber.last_received[source_name] = values
            self.events.emit(
                "goose.delivered",
                f"{source_name} → {subscriber.name}: {values}"
                + (" (state change)" if reception.state_changed else ""),
                source=source.id,
                target=subscriber.id,
                state_changed=reception.state_changed,
                st_num=st_num,
                sq_num=reception.message.sq_num,
                tal=reception.message.time_allowed_to_live,
                values=values,
            )

        subscriber.device.subscribe(source.appid, source.gocb_ref, on_receive)

    def create_modbus_device(
        self, name: str, host: str = "127.0.0.1", port: int | None = None
    ) -> str:
        """Create a Modbus device (auto-assigning a free port if none given); return its id."""
        device_id = self._new_id(DeviceKind.MODBUS)
        node = _ModbusNode(device_id, name, host, port if port is not None else _free_port())
        self._modbus[device_id] = node
        self.events.emit(
            "device.created",
            f"Created Modbus device {name}",
            device=device_id,
            name=name,
            port=node.port,
        )
        return device_id

    def create_gateway(
        self,
        name: str,
        goose_id: str,
        modbus_id: str,
        mappings: Sequence[GatewayMapping],
        poll_interval_ms: int = 1000,
    ) -> str:
        """Create a gateway bridging an existing GOOSE and Modbus device; return its id.

        Raises:
            DeviceError: if ``goose_id`` or ``modbus_id`` does not exist.
        """
        goose = self._require_goose(goose_id)
        modbus = self._require_modbus(modbus_id)
        device_id = self._new_id(DeviceKind.GATEWAY)
        node = _GatewayNode(device_id, name, goose, modbus, list(mappings), poll_interval_ms)
        self._gateways[device_id] = node
        self.events.emit("device.created", f"Created gateway {name}", device=device_id, name=name)
        return device_id

    async def delete_device(self, device_id: str) -> None:
        """Stop the device and remove it from the runtime.

        Raises:
            DeviceError: if no device ``device_id`` exists.
        """
        node = self._find(device_id)
        await self.stop_device(device_id)
        if isinstance(node, _GooseNode):
            del self._goose[device_id]
        elif isinstance(node, _ModbusNode):
            del self._modbus[device_id]
        else:
            del self._gateways[device_id]
        self.events.emit("device.deleted", f"Deleted {node.name}", device=device_id)

    # -- lifecycle ---------------------------------------------------------
    async def start_device(self, device_id: str) -> None:
        """Bring a device online — bind a Modbus socket or begin gateway polling.

        Raises:
            DeviceError: if no device ``device_id`` exists.
        """
        node = self._find(device_id)
        if node.status is DeviceStatus.RUNNING:
            return
        if isinstance(node, _ModbusNode):
            await node.simulator.start()
        node.status = DeviceStatus.RUNNING
        self.events.emit("device.started", f"{node.name} online", device=device_id)
        if isinstance(node, _GatewayNode):
            self._start_polling(node)

    async def stop_device(self, device_id: str) -> None:
        """Take a device offline (stop its server/polling) without removing it.

        Raises:
            DeviceError: if no device ``device_id`` exists.
        """
        node = self._find(device_id)
        if node.status is DeviceStatus.STOPPED:
            return
        if isinstance(node, _GatewayNode):
            await self._stop_polling(node)
        if isinstance(node, _ModbusNode):
            await node.simulator.stop()
        node.status = DeviceStatus.STOPPED
        self.events.emit("device.stopped", f"{node.name} offline", device=device_id)

    # -- Modbus scan cycle (a gateway polls its Modbus points) -------------
    def _start_polling(self, gateway: _GatewayNode) -> None:
        if gateway.polls_modbus and gateway.poll_task is None:
            gateway.last_scan = None
            gateway.poll_task = asyncio.create_task(self._poll_loop(gateway))

    async def _stop_polling(self, gateway: _GatewayNode) -> None:
        task = gateway.poll_task
        gateway.poll_task = None
        if task is not None:
            _ = task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _poll_loop(self, gateway: _GatewayNode) -> None:
        interval = gateway.poll_interval_ms / 1000.0
        try:
            while gateway.status is DeviceStatus.RUNNING:
                await asyncio.sleep(interval)
                with contextlib.suppress(DeviceError):
                    await self._scan_gateway(gateway)
        except asyncio.CancelledError:
            return

    async def _scan_gateway(self, gateway: _GatewayNode) -> None:
        """One scan: read the mapped Modbus points, republish GOOSE only on change."""
        signature: list[int] = []
        for mapping in gateway.mappings:
            if mapping.direction == "modbus_to_goose":
                values = await _modbus_get(
                    gateway.modbus.simulator, mapping.table, mapping.address, 1
                )
                signature.append(values[0])
        scan = tuple(signature)
        if scan == gateway.last_scan:
            return  # no change of state — a real gateway stays silent
        gateway.last_scan = scan
        await self.pump_gateway(gateway.id)

    async def reset(self) -> None:
        """Remove every device (gateways first, then GOOSE, then Modbus)."""
        for device_id in [*self._gateways, *self._goose, *self._modbus]:
            with contextlib.suppress(DeviceError):
                await self.delete_device(device_id)
        # Checkpoint *after* the teardown, so live clients (and a reloading one
        # replaying history) clear their timeline/log here and discard the
        # stop/delete events above — emitting it first left the removed devices
        # on screen in the sequence view.
        self.events.emit("reset", "Cleared all devices")

    async def shutdown(self) -> None:
        """Stop every device and wake live event subscribers so streams can end."""
        for device_id in [*self._modbus, *self._goose, *self._gateways]:
            with contextlib.suppress(DeviceError):
                await self.stop_device(device_id)
        self.events.close()  # wake any live event subscribers so they can exit

    # -- GOOSE actions -----------------------------------------------------
    def set_signal(self, device_id: str, name: str, value: bool | int | float) -> None:
        """Set a GOOSE device's named signal (published on the next step/publish).

        Raises:
            DeviceError: if no GOOSE device ``device_id`` exists, the signal is unknown,
                or the value's type does not match the signal.
        """
        node = self._require_goose(device_id)
        stored = node.set_signal(name, value)
        self.events.emit("signal.set", f"{node.name}.{name} = {stored}", device=device_id)

    async def publish(self, device_id: str) -> None:
        """Publish the GOOSE device's current dataset now, routing frames to subscribers.

        Raises:
            DeviceError: if no GOOSE device ``device_id`` exists, or it is not running.
        """
        node = self._require_goose(device_id)
        if node.status is not DeviceStatus.RUNNING:
            raise DeviceError(f"{node.name} is not running")
        for frame in node.device.step():
            await self._route(node, frame)

    async def _route(self, source: _GooseNode, frame: bytes) -> None:
        message = decode_goose_pdu(GooseFrame.decode(frame).apdu)
        values = [_goose_value_json(value) for value in message.data]
        self.events.emit(
            "goose.published",
            f"{source.name} published {source.gocb_ref} "
            f"stNum={message.st_num} sqNum={message.sq_num}",
            device=source.id,
            appid=source.appid,
            st_num=message.st_num,
            sq_num=message.sq_num,
            tal=message.time_allowed_to_live,
            values=values,
        )
        for subscriber in self._goose.values():
            if subscriber.status is DeviceStatus.RUNNING and source.id in subscriber.subscriptions:
                subscriber.device.deliver(frame)
        for gateway in self._gateways.values():
            if (
                gateway.status is DeviceStatus.RUNNING
                and gateway.goose.id == source.id
                and gateway.bridges_goose_to_modbus
            ):
                await self._bridge(gateway, frame, values)

    async def _bridge(self, gateway: _GatewayNode, frame: bytes, values: list[Json]) -> None:
        # The gateway receives the GOOSE like a subscriber (hop 1) …
        self.events.emit(
            "gateway.rx",
            f"{gateway.goose.name} → {gateway.name}",
            device=gateway.id,
            source=gateway.goose.id,
            target=gateway.id,
            values=values,
        )
        try:
            await gateway.gateway.deliver_goose(frame)
        except (ModbusError, ValueError) as exc:  # surface a bridge failure to the UI
            self.events.emit(
                "error",
                f"{gateway.name} bridge failed: {exc}",
                device=gateway.id,
                source=gateway.id,
                target=gateway.modbus.id,
            )
            return
        # … then writes the value into the Modbus device (hop 2).
        self.events.emit(
            "gateway.bridge",
            f"{gateway.name} → Modbus {gateway.modbus.name}",
            device=gateway.id,
            source=gateway.id,
            target=gateway.modbus.id,
        )

    async def spoof_goose(
        self,
        device_id: str,
        overrides: dict[str, bool | int | float] | None = None,
        *,
        st_num: int | None = None,
    ) -> None:
        """Inject a FORGED GOOSE frame impersonating a victim IED (attack simulation).

        Models an attacker with substation-LAN access. Base GOOSE (IEC 61850-8-1) has no
        authentication, so a counterfeit frame carrying the victim's ``gocbRef`` / ``APPID`` is
        accepted by its subscribers as genuine. The victim device's own signals are left
        untouched — the forged values exist only on the wire — which is exactly the danger:
        subscribers (and any bridged Modbus image) diverge from the reality of the device they
        trust. ``st_num`` defaults to one past the victim's current state so the forgery lands as a
        fresh event.

        Raises:
            DeviceError: if no GOOSE device ``device_id`` exists, or an override names an
                unknown signal.
        """
        victim = self._require_goose(device_id)
        forged = self._forged_values(victim, overrides or {})
        st = victim.device.max_st_num + 1 if st_num is None else st_num
        values = [_goose_value_json(v) for v in forged]
        summary = (
            f"⚠ SPOOF: forged GOOSE impersonating {victim.name} "
            f"({victim.gocb_ref}) stNum={st} allData={values}"
        )
        await self._inject_forged(victim, forged, values, st, summary)

    async def poison_goose(self, device_id: str, *, st_num: int | None = None) -> None:
        """Inject a high-``stNum`` GOOSE frame that locks subscribers out of genuine events.

        The "Poisoned GOOSE" attack: a forged frame carrying the victim's *current* (benign) values
        but a maxed-out ``stNum`` advances every subscriber's stNum high-water mark to the ceiling.
        Nothing visibly changes at that instant — but from then on the victim's genuine frames carry
        normal (lower) ``stNum``s, so subscribers discard them as stale. A real protection trip is
        silently dropped and the breaker never operates: a denial of protection, the inverse of a
        nuisance trip and far more dangerous (equipment left on a live fault).

        Raises:
            DeviceError: if no GOOSE device ``device_id`` exists.
        """
        victim = self._require_goose(device_id)
        forged = self._forged_values(victim, {})  # current values — only the stNum is weaponised
        st = _POISON_ST_NUM if st_num is None else st_num
        values = [_goose_value_json(v) for v in forged]
        summary = (
            f"⚠ POISON: high-stNum GOOSE impersonating {victim.name} stNum={st} — subscribers now "
            f"discard genuine frames with a lower stNum (protection locked out)"
        )
        await self._inject_forged(victim, forged, values, st, summary)

    def _forged_values(
        self, victim: _GooseNode, overrides: dict[str, bool | int | float]
    ) -> list[GooseValue]:
        """The dataset a forged frame carries: the victim's signals with ``overrides`` applied."""
        forged: list[GooseValue] = []
        for signal in victim.signals:
            if signal.name in overrides:
                value = _validate_signal(signal.kind, signal.name, overrides[signal.name])
            else:
                value = signal.value
            forged.append(_goose_value_for(signal.kind, value))
        return forged

    async def _inject_forged(
        self,
        victim: _GooseNode,
        forged: list[GooseValue],
        values: list[Json],
        st_num: int,
        summary: str,
    ) -> None:
        """Encode a counterfeit frame as ``victim`` and route it down its delivery paths."""
        attacker = GooseAttacker(
            victim.gocb_ref, victim.dataset_ref, victim.name, appid=victim.appid
        )
        frame = attacker.forge(forged, st_num=st_num)
        self.events.emit(
            "attack.injected",
            summary,
            device=victim.id,
            source=victim.id,
            appid=victim.appid,
            st_num=st_num,
            values=values,
            spoofed=True,
        )
        # The forgery travels the victim's own delivery paths: nothing downstream tells it apart.
        for subscriber in self._goose.values():
            if subscriber.status is DeviceStatus.RUNNING and victim.id in subscriber.subscriptions:
                subscriber.device.deliver(frame)
        for gateway in self._gateways.values():
            if (
                gateway.status is DeviceStatus.RUNNING
                and gateway.goose.id == victim.id
                and gateway.bridges_goose_to_modbus
            ):
                await self._bridge(gateway, frame, values)

    async def pump_gateway(self, device_id: str) -> None:
        """Run one gateway cycle: scan its Modbus points and publish them as GOOSE.

        Raises:
            DeviceError: if no gateway ``device_id`` exists, or it is not running.
        """
        gateway = self._gateways.get(device_id)
        if gateway is None:
            raise DeviceError(f"no gateway {device_id!r}")
        if gateway.status is not DeviceStatus.RUNNING:
            raise DeviceError(f"{gateway.name} is not running")
        # The gateway scans the Modbus device (hop 1) …
        self.events.emit(
            "gateway.scan",
            f"{gateway.name} reads Modbus {gateway.modbus.name}",
            device=device_id,
            source=gateway.modbus.id,
            target=gateway.id,
        )
        frames = await gateway.gateway.step()
        gateway.goose.refresh_from_model()  # keep the UI signal values in sync
        # … then drives its GOOSE device to publish the value (hop 2).
        self.events.emit(
            "gateway.pump",
            f"{gateway.name} → {gateway.goose.name}",
            device=device_id,
            source=gateway.id,
            target=gateway.goose.id,
        )
        for frame in frames:
            await self._route(gateway.goose, frame)

    # -- Modbus actions ----------------------------------------------------
    async def modbus_read(
        self, device_id: str, table: ModbusTable, address: int, count: int
    ) -> list[int]:
        """Read a range from a Modbus device's table and record the event.

        Raises:
            DeviceError: if no Modbus device ``device_id`` exists.
            ModbusError: if the requested address range is invalid.
        """
        node = self._require_modbus(device_id)
        values = await _modbus_get(node.simulator, table, address, count)
        self.events.emit(
            "modbus.read",
            f"{node.name} read {table.value}[{address}..{address + count - 1}] = {values}",
            device=device_id,
            table=table.value,
            address=address,
            values=list(values),
        )
        return values

    async def modbus_write(
        self, device_id: str, table: ModbusTable, address: int, values: Sequence[int]
    ) -> None:
        """Write values into a Modbus device's table (a bound gateway reads them next scan).

        Raises:
            DeviceError: if no Modbus device ``device_id`` exists.
            ModbusError: if the address range is invalid or a value is out of range.
        """
        node = self._require_modbus(device_id)
        await _modbus_set(node.simulator, table, address, values)
        self.events.emit(
            "modbus.write",
            f"{node.name} wrote {table.value}[{address}] = {list(values)}",
            device=device_id,
            table=table.value,
            address=address,
            values=list(values),
        )
        # The change is not pushed anywhere: a bound gateway picks it up on its
        # next Modbus scan (see the poll loop), exactly as a real gateway would.


async def _modbus_get(
    sim: ModbusTcpSimulator, table: ModbusTable, address: int, count: int
) -> list[int]:
    if table is ModbusTable.COILS:
        return await sim.get_coils(address, count)
    if table is ModbusTable.DISCRETE_INPUTS:
        return await sim.get_discrete_inputs(address, count)
    if table is ModbusTable.HOLDING_REGISTERS:
        return await sim.get_holding_registers(address, count)
    return await sim.get_input_registers(address, count)


async def _modbus_set(
    sim: ModbusTcpSimulator, table: ModbusTable, address: int, values: Sequence[int]
) -> None:
    if table is ModbusTable.COILS:
        await sim.set_coils(address, values)
    elif table is ModbusTable.DISCRETE_INPUTS:
        await sim.set_discrete_inputs(address, values)
    elif table is ModbusTable.HOLDING_REGISTERS:
        await sim.set_holding_registers(address, values)
    else:
        await sim.set_input_registers(address, values)
