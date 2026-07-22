"""In-memory Modbus device (server / slave) model.

This models the *data* side of a Modbus device — the four standard data tables and the read/write
operations behind the common function codes — independent of any transport (TCP or RTU). A later
communication layer decodes a request PDU, calls the matching method here, and encodes the
response, translating a raised `ModbusError` into an exception response.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import IntEnum

from pac_sim.protocols.legacy.modbus.data_block import DataBlock
from pac_sim.protocols.legacy.modbus.exceptions import ModbusError, ModbusExceptionCode

# Blocks default to the full 16-bit address space so any standards-valid address
# works out of the box; sparse storage keeps an unused block essentially free.
DEFAULT_BLOCK_SIZE = 0x1_0000

# Per-spec quantity limits for a single request.
MAX_READ_BITS = 0x7D0  # 2000 coils / discrete inputs
MAX_READ_REGISTERS = 0x7D  # 125 holding / input registers
MAX_WRITE_BITS = 0x7B0  # 1968 coils
MAX_WRITE_REGISTERS = 0x7B  # 123 registers

MIN_UNIT_ID = 0
MAX_UNIT_ID = 255


class FunctionCode(IntEnum):
    """Modbus function codes handled by
    `ModbusDevice`."""

    READ_COILS = 0x01
    READ_DISCRETE_INPUTS = 0x02
    READ_HOLDING_REGISTERS = 0x03
    READ_INPUT_REGISTERS = 0x04
    WRITE_SINGLE_COIL = 0x05
    WRITE_SINGLE_REGISTER = 0x06
    WRITE_MULTIPLE_COILS = 0x0F
    WRITE_MULTIPLE_REGISTERS = 0x10


class ModbusDevice:
    """A single Modbus server / slave identified by ``unit_id``.

    The four data tables are exposed as public `DataBlock` attributes. Use the ``read_*`` /
    ``write_*`` methods to exercise Modbus function-code semantics with validation. Drive the
    device's own inputs from a simulation by writing the blocks directly (e.g.
    ``device.input_registers.set(...)``), since discrete inputs and input registers have no write
    function code.

    Example:
        ```{python}
        from pac_sim.protocols.legacy.modbus import ModbusDevice

        device = ModbusDevice(unit_id=1)
        device.write_multiple_registers(0, [230, 231])
        print(device.read_holding_registers(0, 2))
        device.write_single_coil(3, True)
        print(device.read_coils(3, 1))
        ```

        Discrete inputs and input registers have no write function code, so
        drive them from a simulation by writing the block directly:

        ```{python}
        device.input_registers.set(0, [400])
        print(device.read_input_registers(0, 1))
        ```

    Raises:
        ValueError: if ``unit_id`` is outside the valid Modbus range.
    """

    __slots__ = (
        "unit_id",
        "coils",
        "discrete_inputs",
        "holding_registers",
        "input_registers",
    )

    def __init__(
        self,
        unit_id: int = 1,
        *,
        coil_count: int = DEFAULT_BLOCK_SIZE,
        discrete_input_count: int = DEFAULT_BLOCK_SIZE,
        holding_register_count: int = DEFAULT_BLOCK_SIZE,
        input_register_count: int = DEFAULT_BLOCK_SIZE,
    ) -> None:
        if not MIN_UNIT_ID <= unit_id <= MAX_UNIT_ID:
            raise ValueError(f"unit_id {unit_id} out of range {MIN_UNIT_ID}..{MAX_UNIT_ID}")
        self.unit_id = unit_id
        self.coils = DataBlock(coil_count, max_value=1)
        self.discrete_inputs = DataBlock(discrete_input_count, max_value=1)
        self.holding_registers = DataBlock(holding_register_count)
        self.input_registers = DataBlock(input_register_count)

    # -- reads (FC 01-04) --------------------------------------------------
    def read_coils(self, address: int, count: int) -> list[bool]:
        """Read ``count`` coils from ``address`` as booleans (FC 01).

        Raises:
            ModbusError: if ``count`` or the address range is invalid.
        """
        _check_quantity(count, MAX_READ_BITS)
        return [bool(value) for value in self.coils.get(address, count)]

    def read_discrete_inputs(self, address: int, count: int) -> list[bool]:
        """Read ``count`` discrete inputs from ``address`` as booleans (FC 02).

        Raises:
            ModbusError: if ``count`` or the address range is invalid.
        """
        _check_quantity(count, MAX_READ_BITS)
        return [bool(value) for value in self.discrete_inputs.get(address, count)]

    def read_holding_registers(self, address: int, count: int) -> list[int]:
        """Read ``count`` holding registers from ``address`` (FC 03).

        Raises:
            ModbusError: if ``count`` or the address range is invalid.
        """
        _check_quantity(count, MAX_READ_REGISTERS)
        return self.holding_registers.get(address, count)

    def read_input_registers(self, address: int, count: int) -> list[int]:
        """Read ``count`` input registers from ``address`` (FC 04).

        Raises:
            ModbusError: if ``count`` or the address range is invalid.
        """
        _check_quantity(count, MAX_READ_REGISTERS)
        return self.input_registers.get(address, count)

    # -- writes (FC 05, 06, 15, 16) ----------------------------------------
    def write_single_coil(self, address: int, value: bool) -> None:
        """Write a single coil at ``address`` (FC 05).

        Raises:
            ModbusError: if ``address`` is out of range.
        """
        self.coils.set(address, [1 if value else 0])

    def write_single_register(self, address: int, value: int) -> None:
        """Write a single holding register at ``address`` (FC 06).

        Raises:
            ModbusError: if ``address`` is out of range or ``value`` exceeds the register max.
        """
        self.holding_registers.set(address, [value])

    def write_multiple_coils(self, address: int, values: Sequence[bool]) -> None:
        """Write consecutive coils starting at ``address`` (FC 15).

        Raises:
            ModbusError: if the quantity or address range is invalid.
        """
        _check_quantity(len(values), MAX_WRITE_BITS)
        self.coils.set(address, [1 if value else 0 for value in values])

    def write_multiple_registers(self, address: int, values: Sequence[int]) -> None:
        """Write consecutive holding registers starting at ``address`` (FC 16).

        Raises:
            ModbusError: if the quantity or address range is invalid, or a value is
                out of range.
        """
        _check_quantity(len(values), MAX_WRITE_REGISTERS)
        self.holding_registers.set(address, values)


def _check_quantity(count: int, max_count: int) -> None:
    if not 1 <= count <= max_count:
        raise ModbusError(
            ModbusExceptionCode.ILLEGAL_DATA_VALUE,
            f"quantity {count} out of range 1..{max_count}",
        )
