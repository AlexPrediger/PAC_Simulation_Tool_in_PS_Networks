"""Modbus exception codes and the error type raised on illegal requests."""

from __future__ import annotations

from enum import IntEnum


class ModbusExceptionCode(IntEnum):
    """Standard Modbus exception codes (Modbus application protocol, §7)."""

    ILLEGAL_FUNCTION = 0x01
    ILLEGAL_DATA_ADDRESS = 0x02
    ILLEGAL_DATA_VALUE = 0x03
    SERVER_DEVICE_FAILURE = 0x04
    ACKNOWLEDGE = 0x05
    SERVER_DEVICE_BUSY = 0x06
    MEMORY_PARITY_ERROR = 0x08
    GATEWAY_PATH_UNAVAILABLE = 0x0A
    GATEWAY_TARGET_NO_RESPONSE = 0x0B


class ModbusError(Exception):
    """Raised on an illegal Modbus request; carries the exception ``code``.

    A transport layer maps this to an exception response PDU: the request function code with its
    high bit set, followed by this ``code``.
    """

    def __init__(self, code: ModbusExceptionCode, message: str = "") -> None:
        self.code: ModbusExceptionCode = code
        super().__init__(message or code.name)
