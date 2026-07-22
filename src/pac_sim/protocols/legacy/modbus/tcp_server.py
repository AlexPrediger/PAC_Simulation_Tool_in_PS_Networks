"""Modbus TCP server backed by a `ModbusDevice`, built
on pymodbus.

Converts the transport-agnostic device model into a pymodbus ``SimDevice`` and serves it over TCP.
Once the server is running, pymodbus owns the live register store; the `ModbusDevice` defines the
device's tables and their initial values (and stays useful on its own for non-networked simulation
and tests).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from types import TracebackType

from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

from pac_sim.protocols.legacy.modbus.data_block import DataBlock
from pac_sim.protocols.legacy.modbus.device import ModbusDevice

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 502

# Function codes that select each datastore block in pymodbus's simulator: one to
# read the block, one to write it. Discrete inputs and input registers have no
# Modbus *write* function code, but the simulator picks the block purely by
# function code and lets the owner write them (they are not marked read-only), so
# the simulation can drive its own inputs live.
_READ_FC = {"coils": 1, "discrete_inputs": 2, "holding_registers": 3, "input_registers": 4}
_WRITE_FC = {"coils": 15, "discrete_inputs": 2, "holding_registers": 16, "input_registers": 4}


def _bit_simdata(block: DataBlock) -> list[SimData]:
    values = [bool(value) for value in block.get(0, block.size)]
    return [SimData(address=0, values=values, datatype=DataType.BITS)]


def _register_simdata(block: DataBlock) -> list[SimData]:
    return [SimData(address=0, values=block.get(0, block.size), datatype=DataType.REGISTERS)]


def build_sim_device(device: ModbusDevice) -> SimDevice:
    """Convert a `ModbusDevice` into a pymodbus
    ``SimDevice``.

    Each of the four data tables is materialized in full — preserving current values — as the
    distinct (coils, discrete inputs, holding registers, input registers) blocks pymodbus expects,
    so size the device's blocks to what you actually need before serving.

    Example:
        Convert a configured device — its current register/coil values are preserved:

        ```{python}
        from pac_sim.protocols.legacy.modbus import ModbusDevice
        from pac_sim.protocols.legacy.modbus.tcp_server import build_sim_device

        device = ModbusDevice(unit_id=7)
        device.write_multiple_registers(0, [230, 231])
        sim = build_sim_device(device)  # ready to hand to a pymodbus server
        print(sim.id)                   # the unit id is preserved
        ```

        Every table must have at least one address, or the call is rejected:

        ```{python}
        try:
            build_sim_device(ModbusDevice(coil_count=0))
        except ValueError as exc:
            print(exc)
        ```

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
    """Serve a `ModbusDevice` over Modbus TCP using
    pymodbus.

    Use as an async context manager (starts on enter, stops on exit):

    ```python
    async with ModbusTcpSimulator(device, port=5020):
        ...  # server is listening
    ```

    or drive the lifecycle explicitly with `ModbusTcpSimulator.start` / `ModbusTcpSimulator.stop`.

    Offline (before `ModbusTcpSimulator.start`, or after `ModbusTcpSimulator.stop`) the accessors
    fall back to the backing device model, so it is usable without binding a socket:

    ```{python}
    #| echo: false
    # The docs render inside Jupyter's event loop; make asyncio.run() reentrant
    # there so the example below reads exactly like ordinary application code.
    import asyncio

    import nest_asyncio2

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        nest_asyncio2.apply()
    ```

    ```{python}
    import asyncio

    from pac_sim.protocols.legacy.modbus import ModbusDevice, ModbusTcpSimulator

    sim = ModbusTcpSimulator(ModbusDevice(unit_id=1), port=5020)
    asyncio.run(sim.set_holding_registers(0, [42]))
    print(asyncio.run(sim.get_holding_registers(0, 1)))
    ```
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

    # -- live read / write -------------------------------------------------
    # These keep the backing ModbusDevice in sync and, while the server
    # is running, read from / write to pymodbus's *live* datastore — so a change
    # is seen by already-connected clients without restarting the server. When
    # the server is stopped they fall back to the device model.
    async def _get(self, block: DataBlock, table: str, address: int, count: int) -> list[int]:
        if self._server is None:
            return block.get(address, count)
        values = await self._server.async_getValues(
            self._device.unit_id, _READ_FC[table], address, count
        )
        return [int(value) for value in values]

    async def _set(
        self, block: DataBlock, table: str, address: int, values: Sequence[int], *, bits: bool
    ) -> None:
        block.set(address, list(values))  # validates range; keeps the model in sync
        if self._server is None:
            return
        payload: list[int] | list[bool] = (
            [bool(value) for value in values] if bits else list(values)
        )
        await self._server.async_setValues(self._device.unit_id, _WRITE_FC[table], address, payload)

    async def get_coils(self, address: int, count: int = 1) -> list[int]:
        """Read coils (live datastore when running, else the device model)."""
        return await self._get(self._device.coils, "coils", address, count)

    async def get_discrete_inputs(self, address: int, count: int = 1) -> list[int]:
        """Read discrete inputs (live datastore when running, else the device model)."""
        return await self._get(self._device.discrete_inputs, "discrete_inputs", address, count)

    async def get_holding_registers(self, address: int, count: int = 1) -> list[int]:
        """Read holding registers (live datastore when running, else the device model)."""
        return await self._get(self._device.holding_registers, "holding_registers", address, count)

    async def get_input_registers(self, address: int, count: int = 1) -> list[int]:
        """Read input registers (live datastore when running, else the device model)."""
        return await self._get(self._device.input_registers, "input_registers", address, count)

    async def set_coils(self, address: int, values: Sequence[int]) -> None:
        """Write coils, keeping the device model and any live datastore in sync."""
        await self._set(self._device.coils, "coils", address, values, bits=True)

    async def set_discrete_inputs(self, address: int, values: Sequence[int]) -> None:
        """Drive discrete inputs (no Modbus write FC exists; used to inject device state)."""
        await self._set(self._device.discrete_inputs, "discrete_inputs", address, values, bits=True)

    async def set_holding_registers(self, address: int, values: Sequence[int]) -> None:
        """Write holding registers, keeping the device model and any live datastore in sync."""
        await self._set(
            self._device.holding_registers, "holding_registers", address, values, bits=False
        )

    async def set_input_registers(self, address: int, values: Sequence[int]) -> None:
        """Drive input registers (no Modbus write FC exists; used to inject device state)."""
        await self._set(
            self._device.input_registers, "input_registers", address, values, bits=False
        )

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
