"""Conformance (known-answer) tests for the GOOSE wire format.

Every other GOOSE test feeds our encoder into our decoder, which proves
round-trip *consistency* but not conformance to IEC 61850-8-1 — a systematic BER
mistake would round-trip cleanly. These tests instead pin the exact bytes.

Because no reference capture was available, the golden vectors below are derived
by hand from the ASN.1 in IEC 61850-8-1 (the ``IECGoosePdu`` context tags and the
GOOSE ``Data`` choice tags), independently of the encoder's implementation. The
byte-by-byte breakdown is annotated so the derivation can be checked against the
standard. If the encoder and these vectors disagree, one of them is wrong — that
is the point.
"""

from __future__ import annotations

from pac_sim.protocols.iec61850 import (
    GooseFrame,
    GooseMessage,
    GooseValue,
    decode_goose_pdu,
    encode_goose_pdu,
)

# IECGoosePdu ::= [APPLICATION 1] IMPLICIT SEQUENCE, total content 0x51 = 81 bytes.
GOLDEN_APDU = bytes.fromhex(
    "6151"  # [APPLICATION 1] (0x61), length 81
    "80104C44302F4C4C4E3024474F2467636230"  # [0] gocbRef  "LD0/LLN0$GO$gcb0" (16)
    "810207D0"  # [1] timeAllowedToLive = 2000
    "820B4C44302F4C4C4E30244453"  # [2] datSet   "LD0/LLN0$DS" (11)
    "8306474F4F534531"  # [3] goID     "GOOSE1" (6)
    "84083B9ACA0000000000"  # [4] t = 1_000_000_000 s, 0 fraction, quality 0
    "850101"  # [5] stNum = 1
    "860100"  # [6] sqNum = 0
    "870100"  # [7] simulation = FALSE
    "880101"  # [8] confRev = 1
    "890100"  # [9] ndsCom = FALSE
    "8A0102"  # [10] numDatSetEntries = 2
    "AB08"  # [11] allData, content 8 bytes:
    "8301FF"  #   [3] boolean TRUE
    "8403030000"  #   [4] bit-string, 13 bits, all zero (3 padding bits)
)

# ISO/IEC 8802-3 frame carrying the APDU: dst/src MAC, EtherType 0x88B8, APPID,
# length (8 header + 83 APDU = 91), two reserved words, then the APDU.
GOLDEN_FRAME = (
    bytes.fromhex(
        "010CCD010000"  # destination MAC (reserved GOOSE multicast)
        "000000000001"  # source MAC
        "88B8"  # EtherType = GOOSE
        "0001"  # APPID = 1
        "005B"  # length = 91
        "00000000"  # reserved1, reserved2
    )
    + GOLDEN_APDU
)


def _golden_message() -> GooseMessage:
    return GooseMessage(
        gocb_ref="LD0/LLN0$GO$gcb0",
        dataset_ref="LD0/LLN0$DS",
        go_id="GOOSE1",
        conf_rev=1,
        st_num=1,
        sq_num=0,
        timestamp=1_000_000_000.0,
        data=[GooseValue.boolean(True), GooseValue.bit_string(0, 13)],
        time_allowed_to_live=2000,
    )


def test_golden_lengths() -> None:
    assert len(GOLDEN_APDU) == 83  # 2-byte tag/len header + 81-byte body
    assert len(GOLDEN_FRAME) == 105  # 22-byte link header + 83-byte APDU


def test_encode_matches_spec_derived_apdu() -> None:
    assert encode_goose_pdu(_golden_message()) == GOLDEN_APDU


def test_decode_spec_derived_apdu() -> None:
    message = decode_goose_pdu(GOLDEN_APDU)
    assert message.gocb_ref == "LD0/LLN0$GO$gcb0"
    assert message.dataset_ref == "LD0/LLN0$DS"
    assert message.go_id == "GOOSE1"
    assert message.time_allowed_to_live == 2000
    assert message.st_num == 1
    assert message.sq_num == 0
    assert message.conf_rev == 1
    assert message.test is False
    assert message.needs_commissioning is False
    assert message.timestamp == 1_000_000_000.0
    assert message.data == [GooseValue.boolean(True), GooseValue.bit_string(0, 13)]


def test_encode_matches_spec_derived_frame() -> None:
    frame = GooseFrame(apdu=encode_goose_pdu(_golden_message()))
    assert frame.encode() == GOLDEN_FRAME


def test_decode_spec_derived_frame() -> None:
    frame = GooseFrame.decode(GOLDEN_FRAME)
    assert frame.appid == 1
    assert frame.destination == bytes.fromhex("010CCD010000")
    assert frame.apdu == GOLDEN_APDU
    assert decode_goose_pdu(frame.apdu).go_id == "GOOSE1"
