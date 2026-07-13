"""Exceptions raised by the IEC 61850 model and GOOSE codec."""

from __future__ import annotations


class IEC61850Error(Exception):
    """Base class for all IEC 61850 errors."""


class ObjectNotFoundError(IEC61850Error):
    """Raised when an object reference cannot be resolved in the model."""


class GooseDecodeError(IEC61850Error):
    """Raised when a byte stream cannot be decoded as a GOOSE frame or APDU."""
