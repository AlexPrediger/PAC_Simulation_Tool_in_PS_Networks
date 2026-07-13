"""Property-based and fuzz tests for the GOOSE codec (Hypothesis).

Two kinds of property:

* **Round-trip** — ``decode(encode(x)) == x`` over generated values and PDUs,
  which is far stronger than the hand-picked examples in ``test_goose.py``.
* **Robustness** — decoding *arbitrary* bytes must only ever raise
  :class:`GooseDecodeError`, never a leaked ``UnicodeDecodeError`` / ``struct``
  error / ``IndexError``. This is what guards a subscriber fed a malformed or
  hostile frame off the wire.
"""

from __future__ import annotations

import contextlib

from hypothesis import given
from hypothesis import strategies as st

from pac_sim.protocols.iec61850 import (
    GooseDecodeError,
    GooseFrame,
    GooseMessage,
    GooseValue,
    decode_goose_pdu,
    encode_goose_pdu,
)


@st.composite
def _bit_strings(draw: st.DrawFn) -> GooseValue:
    bits = draw(st.integers(min_value=1, max_value=32))
    value = draw(st.integers(min_value=0, max_value=(1 << bits) - 1))
    return GooseValue.bit_string(value, bits)


# Scalars use ranges that round-trip exactly: 32-bit floats are drawn at width 32
# so BER's IEEE-754 packing is lossless, and strings stay in printable ASCII.
_scalars = st.one_of(
    st.booleans().map(GooseValue.boolean),
    st.integers(min_value=-(2**31), max_value=2**31 - 1).map(GooseValue.integer),
    st.integers(min_value=0, max_value=2**32 - 1).map(GooseValue.unsigned),
    st.floats(allow_nan=False, allow_infinity=False, width=32).map(GooseValue.float32),
    st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), max_size=16).map(
        GooseValue.visible_string
    ),
    _bit_strings(),
)

# Values may nest as structures, bounded so fuzzed input stays small.
_values = st.recursive(
    _scalars,
    lambda children: st.lists(children, max_size=4).map(GooseValue.structure),
    max_leaves=8,
)


@given(_values)
def test_value_encode_decode_round_trip(value: GooseValue) -> None:
    message = GooseMessage(
        gocb_ref="g",
        dataset_ref="d",
        go_id="i",
        conf_rev=1,
        st_num=1,
        sq_num=0,
        timestamp=0.0,
        data=[value],
    )
    assert decode_goose_pdu(encode_goose_pdu(message)).data == [value]


@given(
    data=st.lists(_values, max_size=6),
    st_num=st.integers(min_value=0, max_value=2**32 - 1),
    sq_num=st.integers(min_value=0, max_value=2**32 - 1),
    conf_rev=st.integers(min_value=0, max_value=2**32 - 1),
    tal=st.integers(min_value=0, max_value=2**32 - 1),
    test=st.booleans(),
    nds_com=st.booleans(),
)
def test_pdu_fields_round_trip(
    data: list[GooseValue],
    st_num: int,
    sq_num: int,
    conf_rev: int,
    tal: int,
    test: bool,
    nds_com: bool,
) -> None:
    message = GooseMessage(
        gocb_ref="LD/LLN0$GO$gcb",
        dataset_ref="LD/LLN0$DS",
        go_id="id",
        conf_rev=conf_rev,
        st_num=st_num,
        sq_num=sq_num,
        timestamp=0.0,  # fixed: UtcTime quantises the fraction, so not exact
        data=data,
        time_allowed_to_live=tal,
        test=test,
        needs_commissioning=nds_com,
    )
    decoded = decode_goose_pdu(encode_goose_pdu(message))
    assert (decoded.st_num, decoded.sq_num, decoded.conf_rev) == (st_num, sq_num, conf_rev)
    assert decoded.time_allowed_to_live == tal
    assert (decoded.test, decoded.needs_commissioning) == (test, nds_com)
    assert decoded.data == data
    assert decoded.num_dataset_entries == len(data)


@given(st.binary(max_size=256))
def test_decode_pdu_only_raises_goose_error(data: bytes) -> None:
    """Arbitrary bytes decode to a message or a GooseDecodeError — nothing else."""
    with contextlib.suppress(GooseDecodeError):
        decode_goose_pdu(data)


@given(st.binary(max_size=256))
def test_decode_frame_only_raises_goose_error(data: bytes) -> None:
    with contextlib.suppress(GooseDecodeError):
        GooseFrame.decode(data)
