"""Simulation engine: scenario orchestration and time stepping.

Includes :class:`ProtocolGateway`, which bridges Modbus TCP and IEC 61850 GOOSE.
"""

from pac_sim.simulation.gateway import ModbusTable, ProtocolGateway

__all__ = ["ModbusTable", "ProtocolGateway"]
