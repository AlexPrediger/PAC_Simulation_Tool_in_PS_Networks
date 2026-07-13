"""Tests for GOOSE encoding, framing, and publish/subscribe."""

from __future__ import annotations

import math

import pytest

from pac_sim.protocols.iec61850 import (
    IED,
    BasicType,
    DataAttribute,
    DataObject,
    DataSet,
    FunctionalConstraint,
    GooseDecodeError,
    GooseFrame,
    GooseMessage,
    GoosePublisher,
    GooseSubscriber,
    GooseType,
    GooseValue,
    LogicalDevice,
    LogicalNode,
    decode_goose_pdu,
    encode_goose_pdu,
    goose_values_from_dataset,
)
from pac_sim.protocols.iec61850.goose import GOOSE_ETHERTYPE


# -- value round trips ------------------------------------------------------
@pytest.mark.parametrize(
    "value",
    [
        GooseValue.boolean(True),
        GooseValue.boolean(False),
        GooseValue.integer(-1),
        GooseValue.integer(-128),
        GooseValue.integer(1000),
        GooseValue.unsigned(0),
        GooseValue.unsigned(65535),
        GooseValue.unsigned(200),
        GooseValue.visible_string("XCBR1"),
        GooseValue.bit_string(0b1101, bits=13),
        GooseValue.structure([GooseValue.boolean(True), GooseValue.unsigned(3)]),
    ],
)
def test_value_round_trips(value: GooseValue) -> None:
    message = GooseMessage(
        gocb_ref="X/LLN0.GO",
        dataset_ref="X/LLN0.DS",
        go_id="g",
        conf_rev=1,
        st_num=1,
        sq_num=0,
        timestamp=0.0,
        data=[value],
    )
    decoded = decode_goose_pdu(encode_goose_pdu(message))
    assert decoded.data == [value]


def test_utc_time_value_round_trip_is_close() -> None:
    message = GooseMessage(
        gocb_ref="X",
        dataset_ref="Y",
        go_id="g",
        conf_rev=1,
        st_num=1,
        sq_num=0,
        timestamp=0.0,
        data=[GooseValue.utc_time(1_700_000_000.5)],
    )
    decoded = decode_goose_pdu(encode_goose_pdu(message))
    result = decoded.data[0]
    assert result.type is GooseType.UTC_TIME
    assert isinstance(result.value, float)
    assert math.isclose(result.value, 1_700_000_000.5, abs_tol=1e-3)


def test_bit_string_rejects_negative_bits() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        GooseValue.bit_string(0, bits=-1)


def test_encode_scalar_type_with_list_payload_raises() -> None:
    bad = GooseValue(GooseType.INTEGER, [GooseValue.integer(1)])
    message = GooseMessage(
        gocb_ref="X",
        dataset_ref="Y",
        go_id="g",
        conf_rev=1,
        st_num=1,
        sq_num=0,
        timestamp=0.0,
        data=[bad],
    )
    with pytest.raises(TypeError):
        encode_goose_pdu(message)


def test_frame_rejects_bad_mac_length() -> None:
    with pytest.raises(ValueError, match="6 bytes"):
        GooseFrame(apdu=b"\x61\x00", source=b"\x00\x01").encode()


def test_float_round_trip_is_close() -> None:
    message = GooseMessage(
        gocb_ref="X",
        dataset_ref="Y",
        go_id="g",
        conf_rev=1,
        st_num=1,
        sq_num=0,
        timestamp=0.0,
        data=[GooseValue.float32(230.5)],
    )
    decoded = decode_goose_pdu(encode_goose_pdu(message))
    result = decoded.data[0]
    assert result.type is GooseType.FLOAT
    assert isinstance(result.value, float)
    assert math.isclose(result.value, 230.5, rel_tol=1e-6)


# -- APDU round trip --------------------------------------------------------
def test_pdu_round_trip_preserves_all_fields() -> None:
    message = GooseMessage(
        gocb_ref="SIMLD/LLN0.GO$gcb01",
        dataset_ref="SIMLD/LLN0.GooseDs",
        go_id="Trip",
        conf_rev=3,
        st_num=7,
        sq_num=42,
        timestamp=1_700_000_000.25,
        data=[GooseValue.boolean(True), GooseValue.unsigned(1)],
        time_allowed_to_live=1500,
        needs_commissioning=True,
        test=True,
    )
    decoded = decode_goose_pdu(encode_goose_pdu(message))
    assert decoded.gocb_ref == message.gocb_ref
    assert decoded.dataset_ref == message.dataset_ref
    assert decoded.go_id == message.go_id
    assert decoded.conf_rev == 3
    assert decoded.st_num == 7
    assert decoded.sq_num == 42
    assert decoded.time_allowed_to_live == 1500
    assert decoded.needs_commissioning is True
    assert decoded.test is True
    assert decoded.num_dataset_entries == 2
    assert math.isclose(decoded.timestamp, 1_700_000_000.25, abs_tol=1e-6)


def test_decode_rejects_non_goose_pdu() -> None:
    with pytest.raises(GooseDecodeError):
        decode_goose_pdu(b"\x30\x00")  # SEQUENCE, not [APPLICATION 1]


def test_long_form_length_round_trip() -> None:
    """A dataset whose allData exceeds 127 bytes exercises long-form BER length."""
    message = GooseMessage(
        gocb_ref="X",
        dataset_ref="Y",
        go_id="g",
        conf_rev=1,
        st_num=1,
        sq_num=0,
        timestamp=0.0,
        data=[GooseValue.visible_string("A" * 200)],
    )
    decoded = decode_goose_pdu(encode_goose_pdu(message))
    assert decoded.data == [GooseValue.visible_string("A" * 200)]


def test_decode_rejects_unsupported_data_tag() -> None:
    # A GOOSE PDU carrying an allData member with an octet-string tag (0x89),
    # which this codec does not support.
    message = GooseMessage(
        gocb_ref="X",
        dataset_ref="Y",
        go_id="g",
        conf_rev=1,
        st_num=1,
        sq_num=0,
        timestamp=0.0,
        data=[GooseValue.boolean(True)],
    )
    pdu = bytearray(encode_goose_pdu(message))
    # The final allData member is the last two bytes: tag 0x83, len 0x01, value.
    # Flip the data tag to an unsupported one and re-decode.
    pdu[pdu.rindex(0x83)] = 0x89
    with pytest.raises(GooseDecodeError):
        decode_goose_pdu(bytes(pdu))


def test_truncated_tlv_raises() -> None:
    with pytest.raises(GooseDecodeError):
        decode_goose_pdu(b"\x61\x05\x80\x03A")  # claims 3-byte content, only 1 present


# -- link-layer frame -------------------------------------------------------
def test_frame_round_trip_without_vlan() -> None:
    frame = GooseFrame(apdu=b"\x61\x03\x80\x01A", appid=0x1234)
    decoded = GooseFrame.decode(frame.encode())
    assert decoded.appid == 0x1234
    assert decoded.apdu == b"\x61\x03\x80\x01A"
    assert decoded.vlan_id is None


def test_frame_round_trip_with_vlan() -> None:
    frame = GooseFrame(apdu=b"\x61\x00", appid=0x0001, vlan_id=100, vlan_priority=5)
    decoded = GooseFrame.decode(frame.encode())
    assert decoded.vlan_id == 100
    assert decoded.vlan_priority == 5
    assert decoded.apdu == b"\x61\x00"


def test_frame_uses_goose_ethertype() -> None:
    raw = GooseFrame(apdu=b"\x61\x00").encode()
    assert raw[12:14] == GOOSE_ETHERTYPE.to_bytes(2, "big")


def test_frame_rejects_non_goose_ethertype() -> None:
    raw = bytearray(GooseFrame(apdu=b"\x61\x00").encode())
    raw[12:14] = (0x0800).to_bytes(2, "big")  # IPv4
    with pytest.raises(GooseDecodeError):
        GooseFrame.decode(bytes(raw))


# -- publisher / subscriber -------------------------------------------------
def test_publisher_state_and_sequence_numbers() -> None:
    pub = GoosePublisher("SIMLD/LLN0.GO", "SIMLD/LLN0.DS", "Trip", appid=0x0001)
    pub.publish([GooseValue.boolean(False)], timestamp=1.0)
    assert (pub.st_num, pub.sq_num) == (1, 0)

    pub.resend()
    assert (pub.st_num, pub.sq_num) == (1, 1)

    pub.publish([GooseValue.boolean(True)], timestamp=2.0)  # value change
    assert (pub.st_num, pub.sq_num) == (2, 0)


def test_resend_before_publish_raises() -> None:
    pub = GoosePublisher("g", "d", "id")
    with pytest.raises(RuntimeError):
        pub.resend()


def test_retransmission_keeps_state_timestamp() -> None:
    pub = GoosePublisher("g", "d", "id")
    pub.publish([GooseValue.boolean(True)], timestamp=5.0)
    resend = decode_goose_pdu(GooseFrame.decode(pub.resend()).apdu)
    assert math.isclose(resend.timestamp, 5.0, abs_tol=1e-6)


def test_publisher_subscriber_round_trip_detects_state_change() -> None:
    pub = GoosePublisher("SIMLD/LLN0.GO", "SIMLD/LLN0.DS", "Trip", appid=0x0007)
    sub = GooseSubscriber(appid=0x0007, gocb_ref="SIMLD/LLN0.GO")

    first = sub.receive(pub.publish([GooseValue.boolean(False)], timestamp=1.0))
    assert first.state_changed is False  # nothing seen before
    assert first.message.data == [GooseValue.boolean(False)]

    resend = sub.receive(pub.resend())
    assert resend.state_changed is False  # same stNum

    changed = sub.receive(pub.publish([GooseValue.boolean(True)], timestamp=2.0))
    assert changed.state_changed is True
    assert changed.message.data == [GooseValue.boolean(True)]


def test_subscriber_rejects_wrong_appid() -> None:
    pub = GoosePublisher("g", "d", "id", appid=0x0001)
    sub = GooseSubscriber(appid=0x0002)
    with pytest.raises(GooseDecodeError):
        sub.receive(pub.publish([GooseValue.boolean(True)], timestamp=1.0))


def test_subscriber_rejects_wrong_gocb_ref() -> None:
    pub = GoosePublisher("actual/gcb", "d", "id")
    sub = GooseSubscriber(gocb_ref="expected/gcb")
    with pytest.raises(GooseDecodeError):
        sub.receive(pub.publish([GooseValue.boolean(True)], timestamp=1.0))


def test_subscriber_is_stale_before_any_frame() -> None:
    assert GooseSubscriber().is_stale() is True


def test_subscriber_staleness_follows_time_allowed_to_live() -> None:
    now = [100.0]
    sub = GooseSubscriber(clock=lambda: now[0])
    pub = GoosePublisher("g", "d", "id", time_allowed_to_live=2000)  # 2 s

    sub.receive(pub.publish([GooseValue.boolean(True)], timestamp=1.0))
    now[0] = 101.0  # 1 s later, within TAL
    assert sub.is_stale() is False

    now[0] = 102.5  # 2.5 s later, past TAL
    assert sub.is_stale() is True

    # A fresh frame revives it.
    sub.receive(pub.resend())
    assert sub.is_stale() is False


# -- bridge from the information model --------------------------------------
def test_goose_values_from_dataset_maps_basic_types() -> None:
    ied = IED("SIM")
    ld = ied.add(LogicalDevice("SIMLD"))
    ln = ld.add(LogicalNode("MMXU1"))
    do = ln.add(DataObject("TotW"))
    do.add(DataAttribute("mag", BasicType.FLOAT32, FunctionalConstraint.MX, value=12.5))
    do.add(DataAttribute("q", BasicType.INT16U, FunctionalConstraint.MX, value=0))

    dataset = DataSet("Ds", ["SIMLD/MMXU1.TotW"])
    values = goose_values_from_dataset(ied, dataset)
    assert [v.type for v in values] == [GooseType.FLOAT, GooseType.UNSIGNED]
