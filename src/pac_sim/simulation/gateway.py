"""A protocol gateway bridging Modbus TCP and IEC 61850 GOOSE.

This is the substation data-concentrator role: expose GOOSE-borne status to a
SCADA system polling over Modbus TCP, and relay Modbus commands back out as
GOOSE. It owns a :class:`ModbusTcpSimulator` (served to real Modbus TCP clients)
and a :class:`GooseDevice`, and copies values between them through explicit
mappings:

* **GOOSE → Modbus** — a dataset member of an inbound GOOSE frame is written into
  a Modbus table, so Modbus clients read the substation event. Applied the
  moment a frame reaches :meth:`deliver_goose` (GOOSE is event driven).
* **Modbus → GOOSE** — a Modbus register/coil value (e.g. a command a client
  wrote) is pushed into the GOOSE device's information model and published on the
  next :meth:`step`.

I/O goes through the :class:`ModbusTcpSimulator`, so when its server is running
the reads and writes hit pymodbus's *live* datastore: a GOOSE event propagates
to already-connected clients with no restart, and a client's command is read
back live. When the server is stopped the same calls operate on the device
model, so the gateway works identically offline (e.g. in tests).

Value mapping covers booleans (coils / discrete inputs ↔ GOOSE booleans) and
16-bit integers (registers ↔ GOOSE integers); Modbus block bounds are enforced
by :class:`DataBlock`, so an out-of-range value raises as it should.

Example:
    Bridge a GOOSE boolean into a Modbus discrete input. Shown offline (the
    Modbus server is never started, so no socket is bound); the same calls hit
    pymodbus's live datastore once :meth:`ModbusTcpSimulator.start` is called::

        >>> import asyncio
        >>> from pac_sim.protocols.legacy.modbus import ModbusDevice, ModbusTcpSimulator
        >>> from pac_sim.protocols.iec61850 import (
        ...     IED, BasicType, DataAttribute, DataObject, DataSet,
        ...     FunctionalConstraint, GooseDevice, LogicalDevice, LogicalNode,
        ... )
        >>> # a relay IED that publishes one boolean "trip"
        >>> ied = IED("Relay")
        >>> ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("GGIO1"))
        >>> trip = DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST)
        >>> _ = ln.add(DataObject("Trip")).add(trip)
        >>> dataset = DataSet("DS", ["LD0/GGIO1.Trip.stVal"])
        >>> relay = GooseDevice(ied)
        >>> pub = relay.add_control_block("Relay/LLN0$GO$gcb", dataset, "Relay/LLN0$DS", "GID")
        >>> # a gateway copying dataset member 0 into discrete input 0
        >>> sim = ModbusTcpSimulator(ModbusDevice(unit_id=1))
        >>> gateway = ProtocolGateway(sim, relay)
        >>> gateway.map_goose_to_modbus(
        ...     pub.appid, pub.gocb_ref, 0, ModbusTable.DISCRETE_INPUTS, 0
        ... )
        >>> # the relay trips and publishes; the gateway bridges the frame
        >>> trip.value = True
        >>> frame = relay.step(timestamp=0.0)[0]
        >>> _ = asyncio.run(gateway.deliver_goose(frame))
        >>> asyncio.run(sim.get_discrete_inputs(0, 1))
        [1]
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from pac_sim.protocols.iec61850 import (
    BasicType,
    DataAttribute,
    GooseDevice,
    GooseReception,
    GooseSubscriber,
    GooseType,
    GooseValue,
    decode_goose_pdu,
)
from pac_sim.protocols.iec61850.goose import GooseFrame
from pac_sim.protocols.legacy.modbus.tcp_server import ModbusTcpSimulator


class ModbusTable(Enum):
    """One of the four Modbus data tables a mapping can target."""

    COILS = "coils"
    DISCRETE_INPUTS = "discrete_inputs"
    HOLDING_REGISTERS = "holding_registers"
    INPUT_REGISTERS = "input_registers"


@dataclass
class _GooseToModbus:
    """A GOOSE dataset member copied into a Modbus table."""

    subscriber: GooseSubscriber
    appid: int
    gocb_ref: str
    index: int
    table: ModbusTable
    address: int


@dataclass
class _ModbusToGoose:
    """A Modbus value pushed into an IED attribute for GOOSE publication."""

    table: ModbusTable
    address: int
    reference: str


def _goose_value_to_int(value: GooseValue) -> int:
    """Convert a scalar GOOSE value into a Modbus register/coil integer."""
    payload = value.value
    if isinstance(payload, list):
        raise ValueError("cannot map a structured GOOSE value to a Modbus value")
    if value.type is GooseType.BOOLEAN:
        return 1 if payload else 0
    if value.type in (GooseType.INTEGER, GooseType.UNSIGNED):
        return int(payload)
    raise ValueError(f"cannot map GOOSE {value.type.name} to a Modbus value")


class ProtocolGateway:
    """Bridge a Modbus device and a GOOSE device by copying values between them."""

    def __init__(self, modbus: ModbusTcpSimulator, goose: GooseDevice) -> None:
        self.modbus = modbus
        self.goose = goose
        self._goose_to_modbus: list[_GooseToModbus] = []
        self._modbus_to_goose: list[_ModbusToGoose] = []

    def map_goose_to_modbus(
        self,
        appid: int,
        gocb_ref: str,
        index: int,
        table: ModbusTable,
        address: int,
    ) -> None:
        """Write dataset member ``index`` of a GOOSE stream into a Modbus table.

        Applied whenever a matching frame reaches :meth:`deliver_goose`.
        """
        self._goose_to_modbus.append(
            _GooseToModbus(
                subscriber=GooseSubscriber(appid=appid, gocb_ref=gocb_ref),
                appid=appid,
                gocb_ref=gocb_ref,
                index=index,
                table=table,
                address=address,
            )
        )

    def map_modbus_to_goose(self, table: ModbusTable, address: int, reference: str) -> None:
        """Push a Modbus value into the IED attribute at ``reference`` on step."""
        self._modbus_to_goose.append(_ModbusToGoose(table, address, reference))

    async def deliver_goose(self, frame: bytes) -> list[GooseReception]:
        """Handle an inbound GOOSE frame, applying any GOOSE → Modbus mappings."""
        parsed = GooseFrame.decode(frame)
        message = decode_goose_pdu(parsed.apdu)
        receptions: list[GooseReception] = []
        for mapping in self._goose_to_modbus:
            if mapping.appid != parsed.appid or mapping.gocb_ref != message.gocb_ref:
                continue
            receptions.append(mapping.subscriber.receive(frame))
            value = _goose_value_to_int(message.data[mapping.index])
            await self._write(mapping.table, mapping.address, value)
        return receptions

    async def step(self, *, timestamp: float | None = None) -> list[bytes]:
        """Apply Modbus → GOOSE mappings, then emit the GOOSE device's frames."""
        for mapping in self._modbus_to_goose:
            attribute = self.goose.ied.resolve(mapping.reference)
            if not isinstance(attribute, DataAttribute):
                raise TypeError(f"{mapping.reference!r} is not a data attribute")
            raw = (await self._read(mapping.table, mapping.address))[0]
            attribute.value = bool(raw) if attribute.basic_type is BasicType.BOOLEAN else raw
        return self.goose.step(timestamp=timestamp)

    async def _write(self, table: ModbusTable, address: int, value: int) -> None:
        if table is ModbusTable.COILS:
            await self.modbus.set_coils(address, [value])
        elif table is ModbusTable.DISCRETE_INPUTS:
            await self.modbus.set_discrete_inputs(address, [value])
        elif table is ModbusTable.HOLDING_REGISTERS:
            await self.modbus.set_holding_registers(address, [value])
        else:
            await self.modbus.set_input_registers(address, [value])

    async def _read(self, table: ModbusTable, address: int) -> list[int]:
        if table is ModbusTable.COILS:
            return await self.modbus.get_coils(address, 1)
        if table is ModbusTable.DISCRETE_INPUTS:
            return await self.modbus.get_discrete_inputs(address, 1)
        if table is ModbusTable.HOLDING_REGISTERS:
            return await self.modbus.get_holding_registers(address, 1)
        return await self.modbus.get_input_registers(address, 1)
