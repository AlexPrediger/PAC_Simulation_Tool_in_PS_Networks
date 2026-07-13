"""Tests for the in-memory Modbus device model."""

from __future__ import annotations

import pytest

from pac_sim.protocols.legacy.modbus import (
    DataBlock,
    FunctionCode,
    ModbusDevice,
    ModbusError,
    ModbusExceptionCode,
)


def test_coils_round_trip() -> None:
    device = ModbusDevice(unit_id=1)
    device.write_multiple_coils(0, [True, False, True, True])
    assert device.read_coils(0, 4) == [True, False, True, True]


def test_write_single_coil() -> None:
    device = ModbusDevice()
    device.write_single_coil(10, value=True)
    assert device.read_coils(10, 1) == [True]


def test_holding_registers_round_trip() -> None:
    device = ModbusDevice()
    device.write_multiple_registers(100, [1, 2, 3])
    assert device.read_holding_registers(100, 3) == [1, 2, 3]


def test_write_single_register() -> None:
    device = ModbusDevice()
    device.write_single_register(5, 0xBEEF)
    assert device.read_holding_registers(5, 1) == [0xBEEF]


def test_unset_values_default_to_zero() -> None:
    device = ModbusDevice()
    assert device.read_holding_registers(0, 3) == [0, 0, 0]
    assert device.read_coils(0, 3) == [False, False, False]


def test_inputs_are_driven_through_the_block_directly() -> None:
    # Discrete inputs / input registers have no Modbus write FC; a simulation
    # drives them by writing the data block directly.
    device = ModbusDevice()
    device.input_registers.set(0, [11, 22])
    device.discrete_inputs.set(3, [1])
    assert device.read_input_registers(0, 2) == [11, 22]
    assert device.read_discrete_inputs(3, 1) == [True]


def test_read_out_of_range_raises_illegal_data_address() -> None:
    device = ModbusDevice(holding_register_count=10)
    with pytest.raises(ModbusError) as excinfo:
        device.read_holding_registers(8, 5)
    assert excinfo.value.code is ModbusExceptionCode.ILLEGAL_DATA_ADDRESS


def test_register_value_too_large_is_rejected_atomically() -> None:
    device = ModbusDevice()
    with pytest.raises(ModbusError) as excinfo:
        device.write_multiple_registers(0, [1, 2, 0x1_0000])  # 0x10000 > 0xFFFF
    assert excinfo.value.code is ModbusExceptionCode.ILLEGAL_DATA_VALUE
    assert device.read_holding_registers(0, 3) == [0, 0, 0]  # nothing written


def test_coil_block_rejects_non_bit_value() -> None:
    device = ModbusDevice()
    with pytest.raises(ModbusError) as excinfo:
        device.coils.set(0, [2])
    assert excinfo.value.code is ModbusExceptionCode.ILLEGAL_DATA_VALUE


def test_read_quantity_over_limit_raises_illegal_data_value() -> None:
    device = ModbusDevice()
    with pytest.raises(ModbusError) as excinfo:
        device.read_holding_registers(0, 126)  # max is 125
    assert excinfo.value.code is ModbusExceptionCode.ILLEGAL_DATA_VALUE


def test_zero_quantity_read_raises() -> None:
    device = ModbusDevice()
    with pytest.raises(ModbusError):
        device.read_coils(0, 0)


@pytest.mark.parametrize("unit_id", [-1, 256, 1000])
def test_invalid_unit_id_raises_value_error(unit_id: int) -> None:
    with pytest.raises(ValueError, match="unit_id"):
        ModbusDevice(unit_id=unit_id)


def test_data_block_rejects_oversized_size() -> None:
    with pytest.raises(ValueError, match="size"):
        DataBlock(0x1_0001)


def test_data_block_rejects_negative_max_value() -> None:
    with pytest.raises(ValueError, match="max_value"):
        DataBlock(4, max_value=-1)


def test_data_block_exposes_size_and_max_value() -> None:
    block = DataBlock(8, max_value=1)
    assert block.size == 8
    assert block.max_value == 1


def test_function_code_values() -> None:
    assert FunctionCode.READ_HOLDING_REGISTERS == 0x03
    assert FunctionCode.WRITE_MULTIPLE_REGISTERS == 0x10
