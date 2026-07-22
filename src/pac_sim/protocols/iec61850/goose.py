"""GOOSE (Generic Object Oriented Substation Event), IEC 61850-8-1.

GOOSE is the Ethernet-based publish/subscribe mechanism IEC 61850 uses to multicast time-critical
status changes (trips, interlocks) directly over layer 2. This module models it end to end:

* the ``allData`` value types and their ASN.1 BER encoding (`GooseValue`);
* the GOOSE APDU — the ``IECGoosePdu`` of IEC 61850-8-1 — with `encode_goose_pdu` /
  `decode_goose_pdu`;
* the ISO/IEC 8802-3 link frame that carries it (EtherType ``0x88B8``), via `GooseFrame`;
* a `GoosePublisher` that maintains the ``stNum`` / ``sqNum`` state machine, and a
  `GooseSubscriber` that decodes frames and flags state changes.

Everything works on ``bytes`` so it is fully testable without raw-socket privileges: publish
produces the exact frame a NIC would put on the wire, and a subscriber decodes those same bytes.
Handing the frames to an actual layer-2 transport is left to the network layer.

Example:
    Publish a value change and decode it on the subscriber side:

    ```{python}
    from pac_sim.protocols.iec61850.goose import (
        GooseMessage, GoosePublisher, GooseSubscriber, GooseValue,
        decode_goose_pdu, encode_goose_pdu,
    )

    publisher = GoosePublisher("cbRef", "dsRef", "GID")
    frame = publisher.publish([GooseValue.boolean(True)], timestamp=0.0)
    reception = GooseSubscriber().receive(frame)
    print(reception.message.data[0].value)
    print((reception.message.st_num, reception.message.sq_num))
    ```

    The APDU codec round-trips on its own:

    ```{python}
    message = GooseMessage(
        "cbRef", "dsRef", "GID", conf_rev=1, st_num=1, sq_num=0,
        timestamp=0.0, data=[GooseValue.integer(5)],
    )
    print(decode_goose_pdu(encode_goose_pdu(message)).data[0].value)
    ```
"""

from __future__ import annotations

import struct
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum

from pac_sim.protocols.iec61850.exceptions import GooseDecodeError
from pac_sim.protocols.iec61850.model import IED, BasicType, DataSet

# -- link-layer constants ---------------------------------------------------
GOOSE_ETHERTYPE = 0x88B8
VLAN_ETHERTYPE = 0x8100
# Default GOOSE destination is a reserved multicast group (IEC 61850-8-1 C.3).
DEFAULT_DESTINATION = bytes.fromhex("010CCD010000")
DEFAULT_SOURCE = bytes.fromhex("000000000001")
DEFAULT_APPID = 0x0001

# -- BER tags used by the GOOSE APDU ----------------------------------------
_TAG_GOOSE_PDU = 0x61  # [APPLICATION 1] IMPLICIT SEQUENCE
_TAG_ALL_DATA = 0xAB  # [11] IMPLICIT SEQUENCE OF Data (constructed)
# GOOSE Data choice, context class, tag numbers 1..17.
_TAG_STRUCTURE = 0xA2  # [2] constructed
_TAG_BOOLEAN = 0x83  # [3]
_TAG_BIT_STRING = 0x84  # [4]
_TAG_INTEGER = 0x85  # [5]
_TAG_UNSIGNED = 0x86  # [6]
_TAG_FLOAT = 0x87  # [7]
_TAG_VISIBLE_STRING = 0x8A  # [10]
_TAG_UTC_TIME = 0x91  # [17]


class GooseType(Enum):
    """The subset of the GOOSE ``Data`` choice this codec supports."""

    STRUCTURE = "structure"
    BOOLEAN = "boolean"
    BIT_STRING = "bit-string"
    INTEGER = "integer"
    UNSIGNED = "unsigned"
    FLOAT = "floating-point"
    VISIBLE_STRING = "visible-string"
    UTC_TIME = "utc-time"


# A GOOSE value's payload: a scalar, or a list of nested values for a structure.
GooseScalar = bool | int | float | str
GoosePayload = GooseScalar | list["GooseValue"]


@dataclass
class GooseValue:
    """One member of a GOOSE dataset's ``allData``.

    ``bits`` is only meaningful for ``GooseType.BIT_STRING`` (the number of significant bits). Use
    the classmethod constructors for clarity.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.goose import GooseValue

        values = [GooseValue.boolean(True), GooseValue.integer(-3), GooseValue.float32(1.5)]
        print([v.value for v in values])
        print(GooseValue.bit_string(0b10, bits=2).bits)  # bits matter only for BIT_STRING
        ```
    """

    type: GooseType
    value: GoosePayload
    bits: int = 0

    @classmethod
    def boolean(cls, value: bool) -> GooseValue:
        """A ``BOOLEAN`` dataset member."""
        return cls(GooseType.BOOLEAN, value)

    @classmethod
    def integer(cls, value: int) -> GooseValue:
        """A signed ``INTEGER`` dataset member."""
        return cls(GooseType.INTEGER, value)

    @classmethod
    def unsigned(cls, value: int) -> GooseValue:
        """An ``UNSIGNED`` (non-negative integer) dataset member."""
        return cls(GooseType.UNSIGNED, value)

    @classmethod
    def float32(cls, value: float) -> GooseValue:
        """A 32-bit ``FLOAT`` dataset member."""
        return cls(GooseType.FLOAT, value)

    @classmethod
    def visible_string(cls, value: str) -> GooseValue:
        """A ``VISIBLE_STRING`` dataset member."""
        return cls(GooseType.VISIBLE_STRING, value)

    @classmethod
    def bit_string(cls, value: int, bits: int) -> GooseValue:
        """A ``BIT_STRING`` of ``bits`` bits (e.g. a quality/``Dbpos`` value).

        Raises:
            ValueError: if ``bits`` is negative.
        """
        if bits < 0:
            raise ValueError(f"bits {bits} must be non-negative")
        return cls(GooseType.BIT_STRING, value, bits=bits)

    @classmethod
    def utc_time(cls, value: float) -> GooseValue:
        """A ``UTC_TIME`` dataset member (seconds since the Unix epoch)."""
        return cls(GooseType.UTC_TIME, value)

    @classmethod
    def structure(cls, members: Sequence[GooseValue]) -> GooseValue:
        """A ``STRUCTURE`` grouping nested dataset members."""
        return cls(GooseType.STRUCTURE, list(members))


# -- BER primitives ---------------------------------------------------------
def _encode_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _encode_length(len(content)) + content


def _encode_signed(value: int) -> bytes:
    length = 1
    while True:
        try:
            return value.to_bytes(length, "big", signed=True)
        except OverflowError:
            length += 1


def _encode_unsigned(value: int) -> bytes:
    if value < 0:
        raise ValueError(f"unsigned value {value} must be non-negative")
    encoded = value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")
    if encoded[0] & 0x80:  # keep the leading bit clear so it stays unsigned
        encoded = b"\x00" + encoded
    return encoded


def _encode_bit_string(value: int, bits: int) -> bytes:
    if value < 0:
        raise ValueError(f"bit-string value {value} must be non-negative")
    num_bytes = (bits + 7) // 8
    padding = num_bytes * 8 - bits
    raw = (value << padding).to_bytes(num_bytes, "big") if num_bytes else b""
    return bytes([padding]) + raw


def _encode_utc_time(seconds: float) -> bytes:
    whole = int(seconds)
    fraction = int((seconds - whole) * (1 << 24)) & 0xFFFFFF
    quality = 0  # time-quality byte; 0 = no leap-second / accuracy info
    return whole.to_bytes(4, "big") + fraction.to_bytes(3, "big") + bytes([quality])


def _decode_utc_time(content: bytes) -> float:
    if len(content) != 8:
        raise GooseDecodeError(f"UtcTime must be 8 bytes, got {len(content)}")
    whole = int.from_bytes(content[0:4], "big")
    fraction = int.from_bytes(content[4:7], "big")
    return whole + fraction / (1 << 24)


def _read_length(data: bytes, offset: int) -> tuple[int, int]:
    if offset >= len(data):
        raise GooseDecodeError("truncated length field")
    first = data[offset]
    offset += 1
    if first < 0x80:
        return first, offset
    num = first & 0x7F
    if offset + num > len(data):
        raise GooseDecodeError("truncated long-form length")
    return int.from_bytes(data[offset : offset + num], "big"), offset + num


def _ascii(content: bytes) -> str:
    """Decode a VisibleString field, mapping bad bytes to a GOOSE decode error."""
    try:
        return content.decode("ascii")
    except UnicodeDecodeError as exc:
        raise GooseDecodeError(f"non-ASCII string content: {content!r}") from exc


def _read_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    if offset >= len(data):
        raise GooseDecodeError("truncated TLV: missing tag")
    tag = data[offset]
    length, offset = _read_length(data, offset + 1)
    end = offset + length
    if end > len(data):
        raise GooseDecodeError(f"TLV content of {length} bytes overruns buffer")
    return tag, data[offset:end], end


# -- GOOSE value encoding / decoding ----------------------------------------
def _encode_value(value: GooseValue) -> bytes:
    payload = value.value
    if value.type is GooseType.STRUCTURE:
        if not isinstance(payload, list):
            raise TypeError("structure value must be a list of GooseValue")
        return _tlv(_TAG_STRUCTURE, b"".join(_encode_value(member) for member in payload))
    if isinstance(payload, list):
        raise TypeError(f"{value.type.name} value must be a scalar, not a list")
    if value.type is GooseType.BOOLEAN:
        return _tlv(_TAG_BOOLEAN, b"\xff" if bool(payload) else b"\x00")
    if value.type is GooseType.INTEGER:
        return _tlv(_TAG_INTEGER, _encode_signed(int(payload)))
    if value.type is GooseType.UNSIGNED:
        return _tlv(_TAG_UNSIGNED, _encode_unsigned(int(payload)))
    if value.type is GooseType.FLOAT:
        return _tlv(_TAG_FLOAT, bytes([8]) + struct.pack(">f", float(payload)))
    if value.type is GooseType.VISIBLE_STRING:
        return _tlv(_TAG_VISIBLE_STRING, str(payload).encode("ascii"))
    if value.type is GooseType.UTC_TIME:
        return _tlv(_TAG_UTC_TIME, _encode_utc_time(float(payload)))
    # BIT_STRING
    return _tlv(_TAG_BIT_STRING, _encode_bit_string(int(payload), value.bits))


def _decode_value(tag: int, content: bytes) -> GooseValue:
    if tag == _TAG_STRUCTURE:
        return GooseValue.structure(_decode_values(content))
    if tag == _TAG_BOOLEAN:
        return GooseValue.boolean(any(byte != 0 for byte in content))
    if tag == _TAG_INTEGER:
        return GooseValue.integer(int.from_bytes(content, "big", signed=True))
    if tag == _TAG_UNSIGNED:
        return GooseValue.unsigned(int.from_bytes(content, "big", signed=False))
    if tag == _TAG_FLOAT:
        if len(content) != 5:
            raise GooseDecodeError(f"expected 32-bit float payload, got {len(content)} bytes")
        return GooseValue.float32(struct.unpack(">f", content[1:5])[0])
    if tag == _TAG_VISIBLE_STRING:
        return GooseValue.visible_string(_ascii(content))
    if tag == _TAG_UTC_TIME:
        return GooseValue.utc_time(_decode_utc_time(content))
    if tag == _TAG_BIT_STRING:
        if not content:
            raise GooseDecodeError("bit-string missing padding byte")
        padding = content[0]
        bits = (len(content) - 1) * 8 - padding
        return GooseValue.bit_string(int.from_bytes(content[1:], "big") >> padding, bits)
    raise GooseDecodeError(f"unsupported GOOSE data tag 0x{tag:02X}")


def _decode_values(content: bytes) -> list[GooseValue]:
    values: list[GooseValue] = []
    offset = 0
    while offset < len(content):
        tag, inner, offset = _read_tlv(content, offset)
        values.append(_decode_value(tag, inner))
    return values


# -- GOOSE APDU -------------------------------------------------------------
@dataclass
class GooseMessage:
    """A decoded GOOSE APDU (``IECGoosePdu``).

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.goose import GooseMessage, GooseValue

        msg = GooseMessage(
            "cbRef", "dsRef", "GID", conf_rev=1, st_num=3, sq_num=0,
            timestamp=0.0, data=[GooseValue.boolean(True), GooseValue.integer(5)],
        )
        print(msg.num_dataset_entries)
        print([v.value for v in msg.data])
        ```
    """

    gocb_ref: str
    dataset_ref: str
    go_id: str
    conf_rev: int
    st_num: int
    sq_num: int
    timestamp: float
    data: list[GooseValue] = field(default_factory=list)
    time_allowed_to_live: int = 2000
    needs_commissioning: bool = False
    test: bool = False

    @property
    def num_dataset_entries(self) -> int:
        """The ``numDatSetEntries`` field: the number of ``allData`` members."""
        return len(self.data)


def encode_goose_pdu(message: GooseMessage) -> bytes:
    """Encode a `GooseMessage` into a BER ``IECGoosePdu``.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.goose import (
            GooseMessage, GooseValue, decode_goose_pdu, encode_goose_pdu,
        )

        msg = GooseMessage(
            "cbRef", "dsRef", "GID", conf_rev=1, st_num=1, sq_num=0,
            timestamp=0.0, data=[GooseValue.boolean(True)],
        )
        apdu = encode_goose_pdu(msg)
        print(isinstance(apdu, bytes))
        print(decode_goose_pdu(apdu).data[0].value)  # round-trips back to the value
        ```

    Raises:
        ValueError: if a value is malformed for its type (e.g. a negative unsigned).
        TypeError: if a value's payload does not match its `GooseType` (e.g. a list
            for a scalar type).
    """
    fields = [
        _tlv(0x80, message.gocb_ref.encode("ascii")),
        _tlv(0x81, _encode_unsigned(message.time_allowed_to_live)),
        _tlv(0x82, message.dataset_ref.encode("ascii")),
        _tlv(0x83, message.go_id.encode("ascii")),
        _tlv(0x84, _encode_utc_time(message.timestamp)),
        _tlv(0x85, _encode_unsigned(message.st_num)),
        _tlv(0x86, _encode_unsigned(message.sq_num)),
        _tlv(0x87, b"\xff" if message.test else b"\x00"),
        _tlv(0x88, _encode_unsigned(message.conf_rev)),
        _tlv(0x89, b"\xff" if message.needs_commissioning else b"\x00"),
        _tlv(0x8A, _encode_unsigned(message.num_dataset_entries)),
        _tlv(_TAG_ALL_DATA, b"".join(_encode_value(value) for value in message.data)),
    ]
    return _tlv(_TAG_GOOSE_PDU, b"".join(fields))


def decode_goose_pdu(data: bytes) -> GooseMessage:
    """Decode a BER ``IECGoosePdu`` into a `GooseMessage`.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.goose import (
            GooseMessage, GooseValue, decode_goose_pdu, encode_goose_pdu,
        )

        apdu = encode_goose_pdu(
            GooseMessage("cbRef", "dsRef", "GID", conf_rev=1, st_num=7, sq_num=2,
                         timestamp=0.0, data=[GooseValue.integer(42)])
        )
        message = decode_goose_pdu(apdu)
        print((message.st_num, message.sq_num))
        print(message.data[0].value)
        ```

    Raises:
        GooseDecodeError: if the bytes are not a well-formed ``IECGoosePdu``.
    """
    tag, body, _ = _read_tlv(data, 0)
    if tag != _TAG_GOOSE_PDU:
        raise GooseDecodeError(f"expected GOOSE PDU tag 0x61, got 0x{tag:02X}")

    gocb_ref = ""
    dataset_ref = ""
    go_id = ""
    conf_rev = 0
    st_num = 0
    sq_num = 0
    timestamp = 0.0
    tal = 2000
    test = False
    needs_commissioning = False
    values: list[GooseValue] = []

    offset = 0
    while offset < len(body):
        field_tag, content, offset = _read_tlv(body, offset)
        if field_tag == 0x80:
            gocb_ref = _ascii(content)
        elif field_tag == 0x81:
            tal = int.from_bytes(content, "big", signed=False)
        elif field_tag == 0x82:
            dataset_ref = _ascii(content)
        elif field_tag == 0x83:
            go_id = _ascii(content)
        elif field_tag == 0x84:
            timestamp = _decode_utc_time(content)
        elif field_tag == 0x85:
            st_num = int.from_bytes(content, "big", signed=False)
        elif field_tag == 0x86:
            sq_num = int.from_bytes(content, "big", signed=False)
        elif field_tag == 0x87:
            test = any(byte != 0 for byte in content)
        elif field_tag == 0x88:
            conf_rev = int.from_bytes(content, "big", signed=False)
        elif field_tag == 0x89:
            needs_commissioning = any(byte != 0 for byte in content)
        elif field_tag == 0x8A:
            pass  # numDatSetEntries is derived from allData on decode
        elif field_tag == _TAG_ALL_DATA:
            values = _decode_values(content)
        # Unknown context tags are ignored for forward compatibility.

    return GooseMessage(
        gocb_ref=gocb_ref,
        dataset_ref=dataset_ref,
        go_id=go_id,
        conf_rev=conf_rev,
        st_num=st_num,
        sq_num=sq_num,
        timestamp=timestamp,
        data=values,
        time_allowed_to_live=tal,
        needs_commissioning=needs_commissioning,
        test=test,
    )


# -- link-layer frame -------------------------------------------------------
@dataclass
class GooseFrame:
    """An ISO/IEC 8802-3 frame carrying a GOOSE APDU (EtherType 0x88B8).

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.goose import GooseFrame

        frame = GooseFrame(apdu=b"apdu-bytes", appid=0x1001)
        raw = frame.encode()                 # the exact bytes a NIC would put on the wire
        parsed = GooseFrame.decode(raw)
        print(parsed.appid == 0x1001)
        print(parsed.apdu == frame.apdu)     # link-layer framing round-trips
        ```
    """

    apdu: bytes
    destination: bytes = DEFAULT_DESTINATION
    source: bytes = DEFAULT_SOURCE
    appid: int = DEFAULT_APPID
    vlan_id: int | None = None
    vlan_priority: int = 4

    def encode(self) -> bytes:
        """Serialize to the on-the-wire ISO/IEC 8802-3 frame bytes (with any VLAN tag).

        Raises:
            ValueError: if the source or destination MAC is not exactly 6 bytes.
        """
        if len(self.destination) != 6 or len(self.source) != 6:
            raise ValueError("MAC addresses must be exactly 6 bytes")
        header = bytearray(self.destination + self.source)
        if self.vlan_id is not None:
            tci = ((self.vlan_priority & 0x7) << 13) | (self.vlan_id & 0x0FFF)
            header += struct.pack(">HH", VLAN_ETHERTYPE, tci)
        header += struct.pack(">H", GOOSE_ETHERTYPE)
        # length spans APPID, Length, Reserved1, Reserved2 (8 bytes) plus APDU.
        length = 8 + len(self.apdu)
        header += struct.pack(">HHHH", self.appid, length, 0, 0)
        return bytes(header) + self.apdu

    @classmethod
    def decode(cls, frame: bytes) -> GooseFrame:
        """Parse raw frame bytes into a `GooseFrame` (MACs, optional VLAN, APPID, APDU).

        Raises:
            GooseDecodeError: if the bytes are too short or not a GOOSE frame (wrong
                EtherType, or a length field inconsistent with the frame size).
        """
        if len(frame) < 26:
            raise GooseDecodeError(f"frame too short ({len(frame)} bytes) for GOOSE")
        destination = frame[0:6]
        source = frame[6:12]
        offset = 12
        vlan_id: int | None = None
        vlan_priority = 4
        (ethertype,) = struct.unpack_from(">H", frame, offset)
        offset += 2
        if ethertype == VLAN_ETHERTYPE:
            (tci,) = struct.unpack_from(">H", frame, offset)
            offset += 2
            vlan_priority = (tci >> 13) & 0x7
            vlan_id = tci & 0x0FFF
            (ethertype,) = struct.unpack_from(">H", frame, offset)
            offset += 2
        if ethertype != GOOSE_ETHERTYPE:
            raise GooseDecodeError(f"not a GOOSE frame: EtherType 0x{ethertype:04X}")
        appid, length = struct.unpack_from(">HH", frame, offset)
        offset += 4  # APPID + Length
        offset += 4  # Reserved1 + Reserved2
        apdu_len = length - 8
        if apdu_len < 0 or offset + apdu_len > len(frame):
            raise GooseDecodeError("GOOSE length field inconsistent with frame size")
        apdu = frame[offset : offset + apdu_len]
        return cls(
            apdu=apdu,
            destination=destination,
            source=source,
            appid=appid,
            vlan_id=vlan_id,
            vlan_priority=vlan_priority,
        )


# -- publisher / subscriber -------------------------------------------------
class GoosePublisher:
    """Publish a GOOSE control block, maintaining its ``stNum`` / ``sqNum``.

    Per IEC 61850-8-1, ``stNum`` increments (and ``sqNum`` resets to 0) on every value change,
    while ``sqNum`` increments on each stable retransmission. The timestamp ``t`` is fixed at the
    moment of the state change and carried unchanged through the retransmissions.
    """

    def __init__(
        self,
        gocb_ref: str,
        dataset_ref: str,
        go_id: str,
        *,
        conf_rev: int = 1,
        appid: int = DEFAULT_APPID,
        destination: bytes = DEFAULT_DESTINATION,
        source: bytes = DEFAULT_SOURCE,
        time_allowed_to_live: int = 2000,
        vlan_id: int | None = None,
    ) -> None:
        self.gocb_ref = gocb_ref
        self.dataset_ref = dataset_ref
        self.go_id = go_id
        self.conf_rev = conf_rev
        self.appid = appid
        self.destination = destination
        self.source = source
        self.time_allowed_to_live = time_allowed_to_live
        self.vlan_id = vlan_id
        self.st_num = 0
        self.sq_num = 0
        self._data: list[GooseValue] = []
        self._timestamp = 0.0

    def message(self) -> GooseMessage:
        """The current GOOSE APDU as a `GooseMessage`."""
        return GooseMessage(
            gocb_ref=self.gocb_ref,
            dataset_ref=self.dataset_ref,
            go_id=self.go_id,
            conf_rev=self.conf_rev,
            st_num=self.st_num,
            sq_num=self.sq_num,
            timestamp=self._timestamp,
            data=list(self._data),
            time_allowed_to_live=self.time_allowed_to_live,
        )

    def frame(self) -> GooseFrame:
        """The current GOOSE APDU wrapped in a link-layer frame."""
        return GooseFrame(
            apdu=encode_goose_pdu(self.message()),
            destination=self.destination,
            source=self.source,
            appid=self.appid,
            vlan_id=self.vlan_id,
        )

    def publish(self, data: Sequence[GooseValue], *, timestamp: float | None = None) -> bytes:
        """Record a value change and return the encoded frame.

        Increments ``stNum`` and resets ``sqNum`` to 0.

        Example:
            ```{python}
            from pac_sim.protocols.iec61850.goose import GoosePublisher, GooseValue

            pub = GoosePublisher("cbRef", "dsRef", "GID")
            _ = pub.publish([GooseValue.boolean(False)], timestamp=0.0)
            _ = pub.publish([GooseValue.boolean(True)], timestamp=1.0)
            print((pub.st_num, pub.sq_num))  # each publish bumps stNum, resets sqNum
            ```
        """
        self._data = list(data)
        self.st_num += 1
        self.sq_num = 0
        self._timestamp = time.time() if timestamp is None else timestamp
        return self.frame().encode()

    def resend(self) -> bytes:
        """Retransmit the current values, incrementing ``sqNum``.

        Raises:
            RuntimeError: if nothing has been published yet.
        """
        if self.st_num == 0:
            raise RuntimeError("nothing has been published yet")
        self.sq_num += 1
        return self.frame().encode()


@dataclass
class GooseReception:
    """The result of a subscriber handling one frame."""

    message: GooseMessage
    state_changed: bool


class GooseSubscriber:
    """Decode inbound GOOSE frames and track publisher state changes.

    Optionally filter by APPID and/or gocbRef; a frame that does not match a configured filter
    raises `GooseDecodeError`.

    The subscriber also tracks liveness: each publisher promises the next frame within its
    ``timeAllowedToLive``, so `GooseSubscriber.is_stale` reports when that deadline has passed (or
    nothing has been received yet). ``clock`` is the monotonic time source in seconds and can be
    injected for testing.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.goose import (
            GoosePublisher, GooseSubscriber, GooseValue,
        )

        pub = GoosePublisher("cbRef", "dsRef", "GID")
        sub = GooseSubscriber()
        first = sub.receive(pub.publish([GooseValue.boolean(False)], timestamp=0.0))
        print(first.state_changed)   # first frame seen -> no change yet
        second = sub.receive(pub.publish([GooseValue.boolean(True)], timestamp=1.0))
        print(second.state_changed)  # stNum advanced -> state change
        print(second.message.data[0].value)
        ```
    """

    def __init__(
        self,
        *,
        appid: int | None = None,
        gocb_ref: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.appid = appid
        self.gocb_ref = gocb_ref
        self.last_st_num: int | None = None
        self.last_sq_num: int | None = None
        self._clock = clock
        self._last_seen: float | None = None
        self._tal_seconds: float | None = None

    def receive(self, frame: bytes) -> GooseReception:
        """Decode an inbound frame and report it as a `GooseReception` (flags state changes).

        Raises:
            GooseDecodeError: if the frame's ``APPID`` or ``gocbRef`` does not match the
                subscriber's configured expectations, or the bytes are not valid GOOSE.
        """
        parsed = GooseFrame.decode(frame)
        if self.appid is not None and parsed.appid != self.appid:
            raise GooseDecodeError(
                f"APPID 0x{parsed.appid:04X} does not match expected 0x{self.appid:04X}"
            )
        message = decode_goose_pdu(parsed.apdu)
        if self.gocb_ref is not None and message.gocb_ref != self.gocb_ref:
            raise GooseDecodeError(
                f"gocbRef {message.gocb_ref!r} does not match expected {self.gocb_ref!r}"
            )
        state_changed = self.last_st_num is not None and message.st_num != self.last_st_num
        self.last_st_num = message.st_num
        self.last_sq_num = message.sq_num
        self._last_seen = self._clock()
        self._tal_seconds = message.time_allowed_to_live / 1000.0
        return GooseReception(message=message, state_changed=state_changed)

    def is_stale(self) -> bool:
        """Whether the publisher's ``timeAllowedToLive`` has elapsed.

        True before the first frame is received, and once more than ``timeAllowedToLive`` has
        passed since the last one.

        Example:
            ```{python}
            from pac_sim.protocols.iec61850.goose import (
                GoosePublisher, GooseSubscriber, GooseValue,
            )

            clock = [0.0]  # an injected time source, in seconds
            sub = GooseSubscriber(clock=lambda: clock[0])
            print(sub.is_stale())  # nothing received yet -> stale
            pub = GoosePublisher("cbRef", "dsRef", "GID")  # TAL defaults to 2000 ms
            _ = sub.receive(pub.publish([GooseValue.boolean(True)], timestamp=0.0))
            print(sub.is_stale())  # just heard from the publisher -> fresh
            clock[0] = 3.0         # 3 s later — past the 2 s deadline
            print(sub.is_stale())  # missed the next frame -> stale again
            ```
        """
        if self._last_seen is None or self._tal_seconds is None:
            return True
        return self._clock() - self._last_seen > self._tal_seconds


# -- bridge to the information model ----------------------------------------
_BASIC_TYPE_TO_GOOSE = {
    BasicType.BOOLEAN: GooseType.BOOLEAN,
    BasicType.INT8: GooseType.INTEGER,
    BasicType.INT16: GooseType.INTEGER,
    BasicType.INT32: GooseType.INTEGER,
    BasicType.INT8U: GooseType.UNSIGNED,
    BasicType.INT16U: GooseType.UNSIGNED,
    BasicType.INT32U: GooseType.UNSIGNED,
    BasicType.FLOAT32: GooseType.FLOAT,
    BasicType.VISIBLE_STRING: GooseType.VISIBLE_STRING,
}


def goose_values_from_dataset(ied: IED, dataset: DataSet) -> list[GooseValue]:
    """Snapshot a dataset's current attribute values as GOOSE data members.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.goose import goose_values_from_dataset
        from pac_sim.protocols.iec61850.model import (
            IED, BasicType, DataAttribute, DataObject, DataSet,
            FunctionalConstraint, LogicalDevice, LogicalNode,
        )

        ied = IED("Relay")
        ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("GGIO1"))
        stval = DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST)
        stval.value = True
        _ = ln.add(DataObject("Trip")).add(stval)
        values = goose_values_from_dataset(ied, DataSet("DS", ["LD0/GGIO1.Trip.stVal"]))
        print([v.value for v in values])  # ready to hand to a GoosePublisher
        ```
    """
    return [
        GooseValue(_BASIC_TYPE_TO_GOOSE[attribute.basic_type], attribute.value)
        for attribute in dataset.leaves(ied)
    ]
