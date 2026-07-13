"""Modbus device model and TCP server for simulating Modbus communication.

A transport-agnostic model of a Modbus server/slave (:class:`ModbusDevice`)
plus a pymodbus-backed :class:`ModbusTcpSimulator` that serves it over TCP.
"""

from pac_sim.protocols.legacy.modbus.data_block import DataBlock
from pac_sim.protocols.legacy.modbus.device import FunctionCode, ModbusDevice
from pac_sim.protocols.legacy.modbus.exceptions import ModbusError, ModbusExceptionCode
from pac_sim.protocols.legacy.modbus.tcp_server import ModbusTcpSimulator, build_sim_device

__all__ = [
    "DataBlock",
    "FunctionCode",
    "ModbusDevice",
    "ModbusError",
    "ModbusExceptionCode",
    "ModbusTcpSimulator",
    "build_sim_device",
]
