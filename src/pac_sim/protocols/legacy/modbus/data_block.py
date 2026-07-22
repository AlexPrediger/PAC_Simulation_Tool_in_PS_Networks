"""Backing storage for a single Modbus data table."""

from __future__ import annotations

from collections.abc import Sequence

from pac_sim.protocols.legacy.modbus.exceptions import ModbusError, ModbusExceptionCode

MAX_ADDRESS = 0xFFFF
REGISTER_MAX = 0xFFFF


class DataBlock:
    """A sparse, bounds-checked block of Modbus values addressed ``0..size-1``.

    Every element defaults to ``0``. ``max_value`` bounds each stored value (``1`` for coils /
    discrete inputs, ``0xFFFF`` for 16-bit registers). Storage is sparse, so even a full 16-bit
    block costs almost nothing until values are actually written.

    Example:
        ```{python}
        from pac_sim.protocols.legacy.modbus.data_block import DataBlock

        block = DataBlock(8)
        block.set(2, [10, 20, 30])
        print(block.get(0, 6))  # unwritten addresses read back as 0
        ```
    """

    __slots__ = ("_size", "_max_value", "_values")

    def __init__(self, size: int, *, max_value: int = REGISTER_MAX) -> None:
        if not 0 <= size <= MAX_ADDRESS + 1:
            raise ValueError(f"size {size} out of range 0..{MAX_ADDRESS + 1}")
        if max_value < 0:
            raise ValueError(f"max_value {max_value} must be non-negative")
        self._size = size
        self._max_value = max_value
        self._values: dict[int, int] = {}

    @property
    def size(self) -> int:
        return self._size

    @property
    def max_value(self) -> int:
        return self._max_value

    def get(self, address: int, count: int) -> list[int]:
        """Return ``count`` values starting at ``address`` (unset ones are 0).

        Example:
            ```{python}
            from pac_sim.protocols.legacy.modbus.data_block import DataBlock

            block = DataBlock(4)
            block.set(2, [99])
            print(block.get(0, 4))  # unwritten addresses read back as 0
            ```
        """
        self._check_range(address, count)
        return [self._values.get(address + offset, 0) for offset in range(count)]

    def set(self, address: int, values: Sequence[int]) -> None:
        """Write ``values`` starting at ``address``.

        Validation happens up front, so an illegal value never leaves a partial write behind.

        Example:
            ```{python}
            from pac_sim.protocols.legacy.modbus.data_block import DataBlock
            from pac_sim.protocols.legacy.modbus.exceptions import ModbusError

            coils = DataBlock(8, max_value=1)
            coils.set(0, [1, 0, 1])  # a normal write
            print(coils.get(0, 3))

            # values are checked up front, so an illegal write leaves the block untouched
            try:
                coils.set(3, [2])    # 2 exceeds max_value=1
            except ModbusError as exc:
                print(exc)
            print(coils.get(0, 4))   # unchanged — no partial write
            ```
        """
        items = list(values)
        self._check_range(address, len(items))
        for value in items:
            if not 0 <= value <= self._max_value:
                raise ModbusError(
                    ModbusExceptionCode.ILLEGAL_DATA_VALUE,
                    f"value {value} out of range 0..{self._max_value}",
                )
        for offset, value in enumerate(items):
            self._values[address + offset] = value

    def _check_range(self, address: int, count: int) -> None:
        if address < 0 or count < 0 or address + count > self._size:
            raise ModbusError(
                ModbusExceptionCode.ILLEGAL_DATA_ADDRESS,
                f"address range {address}..{address + count - 1} outside 0..{self._size - 1}",
            )
