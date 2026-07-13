"""Tests for ProtocolGateway — the Modbus <-> GOOSE bridge.

Offline tests (server stopped) exercise the mapping logic against the device
model; the tests that start the server prove changes hit the live datastore of
an already-connected client without a restart.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from pymodbus.client import AsyncModbusTcpClient
from pymodbus.pdu.bit_message import ReadDiscreteInputsResponse

from pac_sim.protocols.iec61850 import (
    IED,
    BasicType,
    DataAttribute,
    DataObject,
    DataSet,
    FunctionalConstraint,
    GooseDevice,
    GoosePublisher,
    GooseValue,
    LogicalDevice,
    LogicalNode,
    decode_goose_pdu,
)
from pac_sim.protocols.iec61850.goose import GooseFrame
from pac_sim.protocols.legacy.modbus import ModbusDevice, ModbusError, ModbusTcpSimulator
from pac_sim.simulation import ModbusTable, ProtocolGateway

APPID = 0x3001
GOCB_REF = "RELAY/LLN0.GO$gcb"
DATASET_REF = "RELAY/LLN0.Ds"


def _gateway(modbus: ModbusDevice) -> ProtocolGateway:
    return ProtocolGateway(ModbusTcpSimulator(modbus), GooseDevice("GW"))


def _publish(*values: GooseValue, gocb_ref: str = GOCB_REF, appid: int = APPID) -> bytes:
    publisher = GoosePublisher(gocb_ref, DATASET_REF, "id", appid=appid)
    return publisher.publish(list(values), timestamp=1.0)


async def test_goose_boolean_maps_to_modbus_discrete_input() -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway = _gateway(modbus)
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.DISCRETE_INPUTS, 5)

    await gateway.deliver_goose(_publish(GooseValue.boolean(True)))
    assert modbus.read_discrete_inputs(5, 1) == [True]

    await gateway.deliver_goose(_publish(GooseValue.boolean(False)))
    assert modbus.read_discrete_inputs(5, 1) == [False]


async def test_goose_integer_out_of_coil_range_raises() -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway = _gateway(modbus)
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.COILS, 0)

    with pytest.raises(ModbusError):
        await gateway.deliver_goose(_publish(GooseValue.unsigned(7)))  # 7 > coil max of 1


async def test_goose_integer_maps_to_holding_register() -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway = _gateway(modbus)
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.HOLDING_REGISTERS, 2)

    await gateway.deliver_goose(_publish(GooseValue.unsigned(4200)))
    assert modbus.read_holding_registers(2, 1) == [4200]


async def test_input_register_target_is_supported() -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway = _gateway(modbus)
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.INPUT_REGISTERS, 0)

    await gateway.deliver_goose(_publish(GooseValue.integer(12)))
    assert modbus.read_input_registers(0, 1) == [12]


async def test_unmappable_goose_types_raise() -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway = _gateway(modbus)
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.HOLDING_REGISTERS, 0)

    with pytest.raises(ValueError, match="cannot map"):
        await gateway.deliver_goose(_publish(GooseValue.float32(1.5)))
    with pytest.raises(ValueError, match="structured"):
        await gateway.deliver_goose(_publish(GooseValue.structure([GooseValue.boolean(True)])))


async def test_unmatched_goose_frame_is_ignored() -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway = _gateway(modbus)
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.DISCRETE_INPUTS, 0)

    delivered = await gateway.deliver_goose(
        _publish(GooseValue.boolean(True), gocb_ref="other/gcb")
    )
    assert delivered == []
    assert modbus.read_discrete_inputs(0, 1) == [False]  # untouched


def _gateway_with_ied(modbus: ModbusDevice) -> tuple[ProtocolGateway, DataAttribute]:
    ied = IED("GW")
    ld = ied.add(LogicalDevice("GWLD"))
    ln = ld.add(LogicalNode("GGIO1"))
    do = ln.add(DataObject("SPCSO1"))
    ctl = do.add(DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST))
    assert isinstance(ctl, DataAttribute)

    goose = GooseDevice(ied)
    goose.add_control_block(
        GOCB_REF, DataSet("Ds", ["GWLD/GGIO1.SPCSO1.stVal"]), DATASET_REF, "GwCmd", appid=APPID
    )
    return ProtocolGateway(ModbusTcpSimulator(modbus), goose), ctl


async def test_modbus_coil_maps_out_to_goose() -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway, attribute = _gateway_with_ied(modbus)
    gateway.map_modbus_to_goose(ModbusTable.COILS, 3, "GWLD/GGIO1.SPCSO1.stVal")

    # A Modbus client set coil 3 (a command); stepping publishes it as GOOSE.
    modbus.write_single_coil(3, value=True)
    frames = await gateway.step(timestamp=1.0)

    assert attribute.value is True  # pushed into the IED model
    message = decode_goose_pdu(GooseFrame.decode(frames[0]).apdu)
    assert message.data == [GooseValue.boolean(True)]
    assert message.st_num == 1


async def test_step_without_mappings_still_emits_control_blocks() -> None:
    gateway, _ = _gateway_with_ied(ModbusDevice(unit_id=1))
    assert len(await gateway.step(timestamp=1.0)) == 1


async def test_modbus_to_goose_reference_to_object_raises() -> None:
    gateway, _ = _gateway_with_ied(ModbusDevice(unit_id=1))
    gateway.map_modbus_to_goose(ModbusTable.COILS, 0, "GWLD/GGIO1.SPCSO1")  # a DO, not a DA
    with pytest.raises(TypeError, match="not a data attribute"):
        await gateway.step(timestamp=1.0)


async def test_modbus_to_goose_reads_every_table() -> None:
    modbus = ModbusDevice(unit_id=1)
    ied = IED("GW")
    ld = ied.add(LogicalDevice("GWLD"))
    ln = ld.add(LogicalNode("GGIO1"))
    do = ln.add(DataObject("D"))
    do.add(DataAttribute("di", BasicType.BOOLEAN, FunctionalConstraint.ST))
    do.add(DataAttribute("hr", BasicType.INT16U, FunctionalConstraint.MX))
    do.add(DataAttribute("ir", BasicType.INT32, FunctionalConstraint.MX))
    dataset = DataSet("Ds", ["GWLD/GGIO1.D.di", "GWLD/GGIO1.D.hr", "GWLD/GGIO1.D.ir"])
    goose = GooseDevice(ied)
    goose.add_control_block(GOCB_REF, dataset, DATASET_REF, "id", appid=APPID)
    gateway = ProtocolGateway(ModbusTcpSimulator(modbus), goose)
    gateway.map_modbus_to_goose(ModbusTable.DISCRETE_INPUTS, 0, "GWLD/GGIO1.D.di")
    gateway.map_modbus_to_goose(ModbusTable.HOLDING_REGISTERS, 0, "GWLD/GGIO1.D.hr")
    gateway.map_modbus_to_goose(ModbusTable.INPUT_REGISTERS, 0, "GWLD/GGIO1.D.ir")

    modbus.discrete_inputs.set(0, [1])
    modbus.holding_registers.set(0, [123])
    modbus.input_registers.set(0, [7])
    frames = await gateway.step(timestamp=1.0)

    message = decode_goose_pdu(GooseFrame.decode(frames[0]).apdu)
    assert message.data == [
        GooseValue.boolean(True),
        GooseValue.unsigned(123),
        GooseValue.integer(7),
    ]


# -- live behaviour (server running) ---------------------------------------
async def test_live_goose_update_visible_without_restart(free_port: Callable[[], int]) -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway = ProtocolGateway(
        ModbusTcpSimulator(modbus, host="127.0.0.1", port=free_port()), GooseDevice("GW")
    )
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.DISCRETE_INPUTS, 0)

    async with gateway.modbus:  # start serving
        client = AsyncModbusTcpClient("127.0.0.1", port=gateway.modbus.port)
        assert await client.connect()
        try:
            # Deliver a trip while the client stays connected — no restart.
            await gateway.deliver_goose(_publish(GooseValue.boolean(True)))
            response = await client.read_discrete_inputs(0, count=1, device_id=1)
            assert isinstance(response, ReadDiscreteInputsResponse)
            assert response.bits[0] is True

            # Clear it live on the same connection.
            await gateway.deliver_goose(_publish(GooseValue.boolean(False)))
            response = await client.read_discrete_inputs(0, count=1, device_id=1)
            assert isinstance(response, ReadDiscreteInputsResponse)
            assert response.bits[0] is False
        finally:
            client.close()


async def test_live_modbus_command_read_back_for_goose(free_port: Callable[[], int]) -> None:
    modbus = ModbusDevice(unit_id=1)
    ied = IED("GW")
    ld = ied.add(LogicalDevice("GWLD"))
    ln = ld.add(LogicalNode("GGIO1"))
    do = ln.add(DataObject("SPCSO1"))
    attribute = do.add(DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST))
    assert isinstance(attribute, DataAttribute)
    goose = GooseDevice(ied)
    goose.add_control_block(
        GOCB_REF, DataSet("Ds", ["GWLD/GGIO1.SPCSO1.stVal"]), DATASET_REF, "GwCmd", appid=APPID
    )
    gateway = ProtocolGateway(ModbusTcpSimulator(modbus, host="127.0.0.1", port=free_port()), goose)
    gateway.map_modbus_to_goose(ModbusTable.COILS, 0, "GWLD/GGIO1.SPCSO1.stVal")

    async with gateway.modbus:
        client = AsyncModbusTcpClient("127.0.0.1", port=gateway.modbus.port)
        assert await client.connect()
        try:
            # A SCADA client writes a command coil over the wire.
            await client.write_coil(0, value=True, device_id=1)
            # The gateway reads it back live and publishes it as GOOSE.
            frames = await gateway.step(timestamp=1.0)
            assert attribute.value is True
            message = decode_goose_pdu(GooseFrame.decode(frames[0]).apdu)
            assert message.data == [GooseValue.boolean(True)]
        finally:
            client.close()


# -- concurrency (multiple clients / interleaved I/O) ----------------------
async def test_live_multiple_clients_all_see_update(free_port: Callable[[], int]) -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway = ProtocolGateway(
        ModbusTcpSimulator(modbus, host="127.0.0.1", port=free_port()), GooseDevice("GW")
    )
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.DISCRETE_INPUTS, 0)

    async with gateway.modbus:
        clients = [AsyncModbusTcpClient("127.0.0.1", port=gateway.modbus.port) for _ in range(3)]
        for client in clients:
            assert await client.connect()
        try:
            await gateway.deliver_goose(_publish(GooseValue.boolean(True)))
            # All three clients read concurrently; every one sees the update.
            responses = await asyncio.gather(
                *(client.read_discrete_inputs(0, count=1, device_id=1) for client in clients)
            )
            for response in responses:
                assert isinstance(response, ReadDiscreteInputsResponse)
                assert response.bits[0] is True
        finally:
            for client in clients:
                client.close()


async def test_live_reads_stay_consistent_during_updates(free_port: Callable[[], int]) -> None:
    modbus = ModbusDevice(unit_id=1)
    gateway = ProtocolGateway(
        ModbusTcpSimulator(modbus, host="127.0.0.1", port=free_port()), GooseDevice("GW")
    )
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.DISCRETE_INPUTS, 0)

    async with gateway.modbus:
        client = AsyncModbusTcpClient("127.0.0.1", port=gateway.modbus.port)
        assert await client.connect()
        try:

            async def updater() -> None:
                for value in (True, False, True):
                    await gateway.deliver_goose(_publish(GooseValue.boolean(value)))

            # Interleave a burst of reads with a sequence of live updates.
            reads = [client.read_discrete_inputs(0, count=1, device_id=1) for _ in range(10)]
            results = await asyncio.gather(updater(), *reads)

            for response in results[1:]:  # results[0] is updater()'s None
                assert isinstance(response, ReadDiscreteInputsResponse)
                assert response.bits[0] in (True, False)  # always a valid, non-torn value

            # After the dust settles the last delivered state (True) is what reads see.
            final = await client.read_discrete_inputs(0, count=1, device_id=1)
            assert isinstance(final, ReadDiscreteInputsResponse)
            assert final.bits[0] is True
        finally:
            client.close()
