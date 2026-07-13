"""Build verification test (BVT) for the Modbus <-> GOOSE gateway.

Proves the gateway's critical path end to end and across both protocols: a GOOSE
trip from a relay is bridged into the Modbus datastore and a *real* Modbus TCP
client reads it back over a socket — live, while connected, without restarting
the server.

    relay ──GOOSE trip──▶ gateway ──▶ live Modbus store ──TCP──▶ SCADA client

Run just the smoke suite with ``uv run pytest -m bvt``.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from pymodbus.client import AsyncModbusTcpClient
from pymodbus.pdu.bit_message import ReadDiscreteInputsResponse

from pac_sim.protocols.iec61850 import GooseDevice, GoosePublisher, GooseValue
from pac_sim.protocols.legacy.modbus import ModbusDevice, ModbusTcpSimulator
from pac_sim.simulation import ModbusTable, ProtocolGateway

pytestmark = pytest.mark.bvt

APPID = 0x0001
GOCB_REF = "RELAY/LLN0.GO$gcbTrip"


async def test_bvt_goose_trip_reaches_live_modbus_client(free_port: Callable[[], int]) -> None:
    # The gateway maps GOOSE dataset member 0 into Modbus discrete input 0.
    gateway = ProtocolGateway(
        ModbusTcpSimulator(ModbusDevice(unit_id=1), host="127.0.0.1", port=free_port()),
        GooseDevice("GW"),
    )
    gateway.map_goose_to_modbus(APPID, GOCB_REF, 0, ModbusTable.DISCRETE_INPUTS, 0)
    relay = GoosePublisher(GOCB_REF, "RELAY/LLN0.Ds", "RelayTrip", appid=APPID)

    async with gateway.modbus:
        client = AsyncModbusTcpClient("127.0.0.1", port=gateway.modbus.port)
        assert await client.connect()
        try:
            # A relay publishes a trip; the gateway bridges it into the live store
            # and the already-connected client sees it — no restart.
            await gateway.deliver_goose(relay.publish([GooseValue.boolean(True)], timestamp=1.0))
            response = await client.read_discrete_inputs(0, count=1, device_id=1)
            assert isinstance(response, ReadDiscreteInputsResponse)
            assert response.bits[0] is True
        finally:
            client.close()
