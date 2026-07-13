"""Integration tests for the pymodbus-backed Modbus TCP server.

Each test starts a real server on a loopback ephemeral port and drives it with
pymodbus's async client, so the whole convert -> serve -> request path is
exercised end to end.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable

import pytest
from pymodbus.client import AsyncModbusTcpClient
from pymodbus.pdu.bit_message import ReadCoilsResponse
from pymodbus.pdu.register_message import (
    ReadHoldingRegistersResponse,
    ReadInputRegistersResponse,
)
from pymodbus.simulator import SimDevice

from pac_sim.protocols.legacy.modbus import ModbusDevice
from pac_sim.protocols.legacy.modbus.tcp_server import (
    ModbusTcpSimulator,
    build_sim_device,
    serve_forever,
)


def _seeded_device() -> ModbusDevice:
    device = ModbusDevice(
        unit_id=1,
        coil_count=16,
        discrete_input_count=16,
        holding_register_count=16,
        input_register_count=16,
    )
    device.write_multiple_registers(0, [10, 20, 30])
    device.write_multiple_coils(0, [True, False, True])
    device.input_registers.set(0, [7, 8])
    return device


def test_build_sim_device_preserves_unit_id() -> None:
    sim = build_sim_device(ModbusDevice(unit_id=7, holding_register_count=4))
    assert isinstance(sim, SimDevice)
    assert sim.id == 7


def test_build_sim_device_rejects_empty_table() -> None:
    # pymodbus can't serve a table with no addresses; fail fast with a clear error.
    device = ModbusDevice(unit_id=3, holding_register_count=0)
    with pytest.raises(ValueError, match="empty data table"):
        build_sim_device(device)


async def test_double_start_raises(free_port: Callable[[], int]) -> None:
    sim = ModbusTcpSimulator(_seeded_device(), host="127.0.0.1", port=free_port())
    await sim.start()
    try:
        with pytest.raises(RuntimeError, match="already running"):
            await sim.start()
    finally:
        await sim.stop()


async def test_stop_without_start_is_noop(free_port: Callable[[], int]) -> None:
    sim = ModbusTcpSimulator(_seeded_device(), host="127.0.0.1", port=free_port())
    await sim.stop()  # must not raise


async def test_serve_forever_serves_until_cancelled(free_port: Callable[[], int]) -> None:
    port = free_port()
    task = asyncio.create_task(serve_forever(_seeded_device(), host="127.0.0.1", port=port))
    client = AsyncModbusTcpClient("127.0.0.1", port=port)
    try:
        connected = False
        for _ in range(50):
            if await client.connect():
                connected = True
                break
            await asyncio.sleep(0.02)
        assert connected
        response = await client.read_holding_registers(0, count=3, device_id=1)
        assert isinstance(response, ReadHoldingRegistersResponse)
        assert response.registers == [10, 20, 30]
    finally:
        client.close()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_reads_seeded_holding_registers(free_port: Callable[[], int]) -> None:
    async with ModbusTcpSimulator(_seeded_device(), host="127.0.0.1", port=free_port()) as sim:
        client = AsyncModbusTcpClient("127.0.0.1", port=sim.port)
        assert await client.connect()
        try:
            response = await client.read_holding_registers(0, count=3, device_id=1)
            assert isinstance(response, ReadHoldingRegistersResponse)
            assert response.registers == [10, 20, 30]
        finally:
            client.close()


async def test_write_then_read_back(free_port: Callable[[], int]) -> None:
    async with ModbusTcpSimulator(_seeded_device(), host="127.0.0.1", port=free_port()) as sim:
        client = AsyncModbusTcpClient("127.0.0.1", port=sim.port)
        assert await client.connect()
        try:
            write = await client.write_registers(1, [111, 222], device_id=1)
            assert not write.isError()
            response = await client.read_holding_registers(0, count=3, device_id=1)
            assert isinstance(response, ReadHoldingRegistersResponse)
            assert response.registers == [10, 111, 222]
        finally:
            client.close()


async def test_reads_coils_and_input_registers(free_port: Callable[[], int]) -> None:
    async with ModbusTcpSimulator(_seeded_device(), host="127.0.0.1", port=free_port()) as sim:
        client = AsyncModbusTcpClient("127.0.0.1", port=sim.port)
        assert await client.connect()
        try:
            coils = await client.read_coils(0, count=3, device_id=1)
            assert isinstance(coils, ReadCoilsResponse)
            assert coils.bits[:3] == [True, False, True]

            inputs = await client.read_input_registers(0, count=2, device_id=1)
            assert isinstance(inputs, ReadInputRegistersResponse)
            assert inputs.registers == [7, 8]
        finally:
            client.close()


async def test_out_of_range_read_returns_exception(free_port: Callable[[], int]) -> None:
    async with ModbusTcpSimulator(_seeded_device(), host="127.0.0.1", port=free_port()) as sim:
        client = AsyncModbusTcpClient("127.0.0.1", port=sim.port)
        assert await client.connect()
        try:
            response = await client.read_holding_registers(100, count=1, device_id=1)
            assert response.isError()
        finally:
            client.close()
