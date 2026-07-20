"""Pydantic request bodies for the web API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SignalIn(BaseModel):
    name: str
    kind: Literal["bool", "int", "float"]
    value: bool | int | float = 0


class CreateGooseDevice(BaseModel):
    name: str
    signals: list[SignalIn] = Field(default_factory=list)
    subscribes_to: list[str] = Field(default_factory=list)


class CreateModbusDevice(BaseModel):
    name: str
    host: str = "127.0.0.1"
    port: int | None = None


class MappingIn(BaseModel):
    direction: Literal["goose_to_modbus", "modbus_to_goose"]
    signal: str
    table: Literal["coils", "discrete_inputs", "holding_registers", "input_registers"]
    address: int


class CreateGateway(BaseModel):
    name: str
    goose_id: str
    modbus_id: str
    mappings: list[MappingIn] = Field(default_factory=list)
    poll_interval_ms: int = Field(default=1000, gt=0)


class SetSignal(BaseModel):
    name: str
    value: bool | int | float


class SpoofGoose(BaseModel):
    """Forge a GOOSE frame impersonating a GOOSE device (attack simulation)."""

    overrides: dict[str, bool | int | float] = Field(default_factory=dict)
    st_num: int | None = None


class PoisonGoose(BaseModel):
    """Inject a high-``stNum`` GOOSE frame to lock subscribers out of genuine events."""

    st_num: int | None = None


class ModbusWrite(BaseModel):
    table: Literal["coils", "discrete_inputs", "holding_registers", "input_registers"]
    address: int
    values: list[int]
