"""Build verification tests (BVT) for the Modbus feature.

A minimal, fast smoke suite proving the Modbus critical path works end to end:
the in-memory device model, and serving it over TCP with a real client
round-trip. These deliberately overlap the detailed tests — they exist to catch
a fundamentally broken build fast.

Run just this suite with ``uv run pytest -m bvt``.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from pymodbus.client import AsyncModbusTcpClient
from pymodbus.pdu.register_message import ReadHoldingRegistersResponse

from pac_sim.protocols.legacy.modbus import ModbusDevice, ModbusTcpSimulator

pytestmark = pytest.mark.bvt


def test_bvt_device_read_write_round_trip() -> None:
    """The device model stores and returns holding-register values."""
    device = ModbusDevice(unit_id=1, holding_register_count=16)
    device.write_multiple_registers(0, [11, 22, 33])
    assert device.read_holding_registers(0, 3) == [11, 22, 33]


async def test_bvt_tcp_server_round_trip(free_port: Callable[[], int]) -> None:
    """A seeded device is reachable over Modbus TCP and answers a read."""
    device = ModbusDevice(unit_id=1, holding_register_count=16)
    device.write_multiple_registers(0, [230, 231, 229])
    async with ModbusTcpSimulator(device, host="127.0.0.1", port=free_port()) as sim:
        client = AsyncModbusTcpClient("127.0.0.1", port=sim.port)
        assert await client.connect()
        try:
            response = await client.read_holding_registers(0, count=3, device_id=1)
            assert isinstance(response, ReadHoldingRegistersResponse)
            assert response.registers == [230, 231, 229]
        finally:
            client.close()
