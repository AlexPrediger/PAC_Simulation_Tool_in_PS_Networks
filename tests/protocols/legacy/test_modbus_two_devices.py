"""Scenario test: two Modbus devices exchanging data over TCP.

Modbus is a master/slave protocol — slave devices never initiate traffic — so
"two devices communicating" is modelled the way it happens in the field: each
device is a slave served over TCP, and a master (here pymodbus's client, acting
as a data concentrator / RTU) reads from one device and writes into the other.

The scenario below moves a value between two devices in *both* directions:

    meter.input_registers[0] ── master ──▶ controller.holding_registers[0]
    controller.holding_registers[10] ── master ──▶ meter.holding_registers[0]
"""

from __future__ import annotations

from collections.abc import Callable

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.pdu.register_message import (
    ReadHoldingRegistersResponse,
    ReadInputRegistersResponse,
)

from pac_sim.protocols.legacy.modbus import ModbusDevice, ModbusTcpSimulator


async def test_two_devices_exchange_data_over_tcp(free_port: Callable[[], int]) -> None:
    # Device A — a measurement unit publishing a voltage in an input register.
    meter = ModbusDevice(unit_id=1, input_register_count=16, holding_register_count=16)
    meter.input_registers.set(0, [230])

    # Device B — a controller publishing a breaker command in a holding register.
    controller = ModbusDevice(unit_id=1, holding_register_count=16)
    controller.holding_registers.set(10, [1])  # e.g. "close breaker"

    async with (
        ModbusTcpSimulator(meter, host="127.0.0.1", port=free_port()) as meter_server,
        ModbusTcpSimulator(controller, host="127.0.0.1", port=free_port()) as controller_server,
    ):
        # The master keeps one connection per slave device.
        to_meter = AsyncModbusTcpClient("127.0.0.1", port=meter_server.port)
        to_controller = AsyncModbusTcpClient("127.0.0.1", port=controller_server.port)
        assert await to_meter.connect()
        assert await to_controller.connect()
        try:
            # A -> B: read the meter's voltage, forward it to the controller.
            reading = await to_meter.read_input_registers(0, count=1, device_id=1)
            assert isinstance(reading, ReadInputRegistersResponse)
            forward = await to_controller.write_registers(0, list(reading.registers), device_id=1)
            assert not forward.isError()

            # B -> A: read the controller's command, forward it to the meter.
            command = await to_controller.read_holding_registers(10, count=1, device_id=1)
            assert isinstance(command, ReadHoldingRegistersResponse)
            relay = await to_meter.write_registers(0, list(command.registers), device_id=1)
            assert not relay.isError()

            # Each device now holds the value that originated on the other one.
            on_controller = await to_controller.read_holding_registers(0, count=1, device_id=1)
            assert isinstance(on_controller, ReadHoldingRegistersResponse)
            assert on_controller.registers == [230]  # the meter's voltage

            on_meter = await to_meter.read_holding_registers(0, count=1, device_id=1)
            assert isinstance(on_meter, ReadHoldingRegistersResponse)
            assert on_meter.registers == [1]  # the controller's command
        finally:
            to_meter.close()
            to_controller.close()
