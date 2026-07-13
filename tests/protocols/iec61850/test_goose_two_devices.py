"""Scenario test: two IEC 61850 devices communicating over GOOSE.

GOOSE is peer-to-peer publish/subscribe — an IED multicasts a dataset over
layer 2 and any interested IED subscribes; there is no master. So "two devices
communicating" is modelled the way protection schemes actually work: a
protection relay publishes a trip signal, and a circuit-breaker IED subscribes
to it and opens its breaker in response.

    RELAY (PTRC1.Tr.general) ── GOOSE trip ──▶ BREAKER (XCBR1.Pos.stVal)

Each device is a :class:`GooseDevice` wrapping its own information model; the
relay's control block publishes on :meth:`step`, and the frames it emits are
handed to the breaker's :meth:`deliver` — exactly what a multicast Ethernet
segment would carry between them.
"""

from __future__ import annotations

from pac_sim.protocols.iec61850 import (
    IED,
    BasicType,
    DataAttribute,
    DataObject,
    DataSet,
    FunctionalConstraint,
    GooseDevice,
    GooseReception,
    GooseValue,
    LogicalDevice,
    LogicalNode,
)

APPID = 0x1001
GOCB_REF = "RELAYLD/LLN0.GO$gcbTrip"
DATASET_REF = "RELAYLD/LLN0.TripDs"


def _build_relay() -> tuple[GooseDevice, DataAttribute]:
    """A protection relay whose PTRC1.Tr.general trip is published over GOOSE."""
    relay = IED("RELAY")
    ld = relay.add(LogicalDevice("RELAYLD"))
    ptrc = ld.add(LogicalNode("PTRC1"))  # protection trip conditioning
    tr = ptrc.add(DataObject("Tr"))
    general = tr.add(DataAttribute("general", BasicType.BOOLEAN, FunctionalConstraint.ST))
    assert isinstance(general, DataAttribute)

    device = GooseDevice(relay)
    device.add_control_block(
        GOCB_REF,
        DataSet("TripDs", ["RELAYLD/PTRC1.Tr.general"]),
        DATASET_REF,
        "RelayTrip",
        appid=APPID,
    )
    return device, general


def _build_breaker() -> tuple[GooseDevice, DataAttribute]:
    """A circuit breaker; XCBR1.Pos.stVal is True while the breaker is closed."""
    breaker = IED("BREAKER")
    ld = breaker.add(LogicalDevice("BRKLD"))
    xcbr = ld.add(LogicalNode("XCBR1"))
    pos = xcbr.add(DataObject("Pos"))
    st_val = pos.add(DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST, value=True))
    assert isinstance(st_val, DataAttribute)

    device = GooseDevice(breaker)

    def on_trip(reception: GooseReception) -> None:
        trip = reception.message.data[0]
        if reception.state_changed and trip == GooseValue.boolean(True):
            st_val.value = False  # open the breaker

    device.subscribe(APPID, GOCB_REF, on_trip)
    return device, st_val


def _relay_to_breaker(relay: GooseDevice, breaker: GooseDevice, *, at: float) -> None:
    """One simulation tick: the relay emits GOOSE, the breaker receives it."""
    for frame in relay.step(timestamp=at):
        breaker.deliver(frame)


def test_relay_trips_breaker_over_goose() -> None:
    relay, relay_trip = _build_relay()
    breaker, breaker_position = _build_breaker()

    # 1. Steady state: relay publishes "no trip"; breaker stays closed.
    _relay_to_breaker(relay, breaker, at=1.0)
    assert breaker_position.value is True  # still closed

    # 2. Heartbeat tick: no change, so the relay retransmits; breaker unaffected.
    _relay_to_breaker(relay, breaker, at=1.0)
    assert breaker_position.value is True

    # 3. Fault: the relay asserts its trip; the next tick publishes a new state.
    relay_trip.value = True
    _relay_to_breaker(relay, breaker, at=2.0)

    # The breaker saw the state change carrying a trip and opened — visible in
    # its own information model.
    assert breaker_position.value is False
    resolved = breaker.ied.resolve("BRKLD/XCBR1.Pos.stVal")
    assert isinstance(resolved, DataAttribute)
    assert resolved.value is False
