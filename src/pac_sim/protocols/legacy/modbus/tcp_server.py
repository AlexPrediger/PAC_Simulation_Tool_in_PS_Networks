"""Modbus TCP server backed by a :class:`ModbusDevice`, built on pymodbus.

Converts the transport-agnostic device model into a pymodbus ``SimDevice`` and
serves it over TCP. Once the server is running, pymodbus owns the live register
store; the :class:`ModbusDevice` defines the device's tables and their initial
values (and stays useful on its own for non-networked simulation and tests).
"""

from __future__ import annotations

import asyncio
from types import TracebackType

from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

from pac_sim.protocols.legacy.modbus.data_block import DataBlock
from pac_sim.protocols.legacy.modbus.device import ModbusDevice

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 502


def _bit_simdata(block: DataBlock) -> list[SimData]:
    values = [bool(value) for value in block.get(0, block.size)]
    return [SimData(address=0, values=values, datatype=DataType.BITS)]


def _register_simdata(block: DataBlock) -> list[SimData]:
    return [SimData(address=0, values=block.get(0, block.size), datatype=DataType.REGISTERS)]


def build_sim_device(device: ModbusDevice) -> SimDevice:
    """Convert a :class:`ModbusDevice` into a pymodbus ``SimDevice``.

    Each of the four data tables is materialized in full — preserving current
    values — as the distinct (coils, discrete inputs, holding registers, input
    registers) blocks pymodbus expects, so size the device's blocks to what you
    actually need before serving.

    Raises:
        ValueError: if any data table is empty; pymodbus requires every table to
            have at least one address.
    """
    tables = {
        "coils": device.coils,
        "discrete inputs": device.discrete_inputs,
        "holding registers": device.holding_registers,
        "input registers": device.input_registers,
    }
    empty = [name for name, block in tables.items() if block.size == 0]
    if empty:
        raise ValueError(
            f"cannot serve a device with empty data table(s): {', '.join(empty)}; "
            "pymodbus requires every table to have at least one address"
        )
    return SimDevice(
        id=device.unit_id,
        simdata=(
            _bit_simdata(device.coils),
            _bit_simdata(device.discrete_inputs),
            _register_simdata(device.holding_registers),
            _register_simdata(device.input_registers),
        ),
    )


class ModbusTcpSimulator:
    """Serve a :class:`ModbusDevice` over Modbus TCP using pymodbus.

    Use as an async context manager (starts on enter, stops on exit)::

        async with ModbusTcpSimulator(device, port=5020):
            ...  # server is listening

    or drive the lifecycle explicitly with :meth:`start` / :meth:`stop`.
    """

    def __init__(
        self,
        device: ModbusDevice,
        *,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
    ) -> None:
        self.host = host
        self.port = port
        self._device = device
        self._server: ModbusTcpServer | None = None

    async def start(self) -> None:
        """Start serving in the background; returns once the socket is listening."""
        if self._server is not None:
            raise RuntimeError("simulator is already running")
        server = ModbusTcpServer(
            context=build_sim_device(self._device),
            address=(self.host, self.port),
        )
        await server.serve_forever(background=True)
        self._server = server

    async def stop(self) -> None:
        """Stop the background server (a no-op if it is not running)."""
        if self._server is None:
            return
        await self._server.shutdown()
        self._server = None

    async def __aenter__(self) -> ModbusTcpSimulator:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.stop()


async def serve_forever(
    device: ModbusDevice, *, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT
) -> None:
    """Serve ``device`` over Modbus TCP until the coroutine is cancelled."""
    simulator = ModbusTcpSimulator(device, host=host, port=port)
    await simulator.start()
    try:
        await asyncio.Event().wait()
    finally:
        await simulator.stop()


def run(device: ModbusDevice, *, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Serve ``device`` over Modbus TCP in the foreground (Ctrl-C to stop).

    Convenience wrapper for scripts and CLIs; blocks until interrupted.
    """
    asyncio.run(serve_forever(device, host=host, port=port))  # pragma: no cover
