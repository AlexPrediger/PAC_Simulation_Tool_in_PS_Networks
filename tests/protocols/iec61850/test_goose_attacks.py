"""GOOSE spoofing / false-data-injection attack simulation.

These tests exercise `GooseAttacker` as a *defensive* demonstration: they prove that, because base
GOOSE (IEC 61850-8-1) carries no authentication, a subscriber accepts a counterfeit frame as
genuine — and they show the physical consequence (a circuit breaker opening on a forged trip).

The mitigations these tests implicitly motivate:

* **IEC 62351-6** — cryptographically signed GOOSE, so a forged frame fails signature verification.
* **``stNum`` sanity / rate checks** — a subscriber flagging implausible ``stNum`` jumps.
* **Network segmentation** — VLANs / access control so an attacker never reaches the bus.
* **GOOSE-aware IDS** — detecting two publishers claiming one ``gocbRef``, or a source-MAC change.
"""

from __future__ import annotations

from pac_sim.protocols.iec61850 import (
    IED,
    BasicType,
    DataAttribute,
    DataObject,
    FunctionalConstraint,
    GooseAttacker,
    GooseDevice,
    GooseFrame,
    GoosePublisher,
    GooseReception,
    GooseSubscriber,
    GooseValue,
    LogicalDevice,
    LogicalNode,
    decode_goose_pdu,
)
from pac_sim.protocols.iec61850.goose import DEFAULT_SOURCE

APPID = 0x1001
GOCB_REF = "RELAYLD/LLN0$GO$gcbTrip"
DATASET_REF = "RELAYLD/LLN0$TripDs"


def _legitimate_relay() -> GoosePublisher:
    """A protection relay publishing a single boolean trip, source MAC de:ad:be:ef:00:01."""
    return GoosePublisher(
        GOCB_REF,
        DATASET_REF,
        "RelayTrip",
        appid=APPID,
        source=bytes.fromhex("DEADBEEF0001"),
    )


# -- reconnaissance ---------------------------------------------------------
def test_from_frame_recovers_every_identifier_from_plaintext() -> None:
    """One sniffed frame reveals all the identifiers needed to impersonate the publisher."""
    relay = _legitimate_relay()
    genuine = relay.publish([GooseValue.boolean(False)], timestamp=1_700_000_000.0)

    attacker = GooseAttacker.from_frame(genuine)

    assert attacker.gocb_ref == GOCB_REF
    assert attacker.dataset_ref == DATASET_REF
    assert attacker.go_id == "RelayTrip"
    assert attacker.appid == APPID
    assert attacker.conf_rev == relay.conf_rev
    # By default the attacker also spoofs the victim's source MAC (full L2 impersonation).
    assert attacker.source == bytes.fromhex("DEADBEEF0001")


def test_from_frame_can_keep_attacker_own_mac() -> None:
    """Opting out of source-MAC spoofing leaves a MAC-based-detection footprint."""
    genuine = _legitimate_relay().publish([GooseValue.boolean(False)], timestamp=1_700_000_000.0)

    attacker = GooseAttacker.from_frame(genuine, impersonate_source=False)

    assert attacker.source == DEFAULT_SOURCE
    assert attacker.source != bytes.fromhex("DEADBEEF0001")


# -- false-data injection ---------------------------------------------------
def test_subscriber_cannot_distinguish_forged_frame() -> None:
    """A subscriber filtering by APPID + gocbRef still accepts the forgery: no authentication."""
    relay = _legitimate_relay()
    genuine = relay.publish([GooseValue.boolean(False)], timestamp=1_700_000_000.0)
    attacker = GooseAttacker.from_frame(genuine)

    forged = attacker.forge([GooseValue.boolean(True)], st_num=2, timestamp=1_700_000_000.5)

    sub = GooseSubscriber(appid=APPID, gocb_ref=GOCB_REF)
    _ = sub.receive(genuine)  # genuine state: stNum=1, trip=False
    reception = sub.receive(forged)

    assert reception.state_changed is True
    assert reception.message.st_num == 2
    assert reception.message.data == [GooseValue.boolean(True)]


def test_forged_frame_is_indistinguishable_at_the_bytes() -> None:
    """The forgery is bit-for-bit what the real device would emit for the same values/state."""
    relay = _legitimate_relay()
    genuine_false = relay.publish([GooseValue.boolean(False)], timestamp=1_700_000_000.0)
    attacker = GooseAttacker.from_frame(genuine_false)

    # What the genuine relay would put on the wire if it truly tripped at stNum=2 …
    relay.publish([GooseValue.boolean(True)], timestamp=1_700_000_000.5)
    genuine_trip = relay.frame().encode()
    # … equals what the attacker forges. Same bytes → nothing to detect at this layer.
    forged_trip = attacker.forge([GooseValue.boolean(True)], st_num=2, timestamp=1_700_000_000.5)

    assert forged_trip == genuine_trip


# -- physical consequence: a forged trip opens a breaker --------------------
def _breaker_subscribed_to_relay() -> tuple[GooseDevice, DataAttribute]:
    """A breaker IED (closed) that opens when it receives a trip on the relay's control block."""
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


def test_forged_trip_opens_a_healthy_breaker() -> None:
    """End-to-end consequence: no real fault, yet the attacker opens the breaker (loss of load)."""
    relay = _legitimate_relay()
    genuine = relay.publish([GooseValue.boolean(False)], timestamp=1_700_000_000.0)
    breaker, position = _breaker_subscribed_to_relay()

    # Steady state: the breaker has seen the genuine "no trip" and is closed.
    breaker.deliver(genuine)
    assert position.value is True

    # The attacker sniffs that frame and injects a counterfeit trip with a higher stNum.
    attacker = GooseAttacker.from_frame(genuine)
    forged = attacker.forge([GooseValue.boolean(True)], st_num=2, timestamp=1_700_000_000.5)
    receptions = breaker.deliver(forged)

    # The breaker acted on the forgery exactly as if the relay had commanded a trip.
    assert receptions and receptions[0].state_changed
    assert position.value is False  # breaker tripped open by a frame no real device sent


def test_forged_hold_masks_a_genuine_trip() -> None:
    """The inverse attack: a forged 'no trip' at a high stNum suppresses the relay's real trip.

    A subscriber tracks the last stNum it saw; the attacker races ahead with a counterfeit
    ``trip=False`` at a large stNum, so the relay's genuine trip (a lower stNum) looks like a stale
    retransmission and is discarded — protection fails to operate (equipment left on a fault).
    """
    relay = _legitimate_relay()
    genuine_idle = relay.publish([GooseValue.boolean(False)], timestamp=1_700_000_000.0)
    attacker = GooseAttacker.from_frame(genuine_idle)

    # A subscriber that only reacts to a strictly increasing stNum (typical real-IED behaviour).
    breaker, position = _breaker_subscribed_to_relay_with_stnum_gate()
    breaker.deliver(genuine_idle)
    assert position.value is True

    # Attacker floods a forged idle state far ahead of the relay's counter.
    forged_idle = attacker.forge(
        [GooseValue.boolean(False)], st_num=1000, timestamp=1_700_000_000.1
    )
    breaker.deliver(forged_idle)

    # Now the relay genuinely trips — but at stNum=2, below the poisoned high-water mark.
    genuine_trip = relay.publish([GooseValue.boolean(True)], timestamp=1_700_000_001.0)
    assert decode_goose_pdu(GooseFrame.decode(genuine_trip).apdu).st_num == 2
    breaker.deliver(genuine_trip)

    # The real trip was ignored as stale: the breaker stayed closed on a live fault.
    assert position.value is True


def _breaker_subscribed_to_relay_with_stnum_gate() -> tuple[GooseDevice, DataAttribute]:
    """As above, but the breaker only accepts frames whose stNum advances the high-water mark."""
    breaker = IED("BREAKER")
    ld = breaker.add(LogicalDevice("BRKLD"))
    xcbr = ld.add(LogicalNode("XCBR1"))
    pos = xcbr.add(DataObject("Pos"))
    st_val = pos.add(DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST, value=True))
    assert isinstance(st_val, DataAttribute)

    device = GooseDevice(breaker)
    highest: dict[str, int] = {"st_num": -1}

    def on_trip(reception: GooseReception) -> None:
        if reception.message.st_num <= highest["st_num"]:
            return  # a frame at/behind the high-water mark is treated as stale
        highest["st_num"] = reception.message.st_num
        if reception.message.data[0] == GooseValue.boolean(True):
            st_val.value = False

    device.subscribe(APPID, GOCB_REF, on_trip)
    return device, st_val


# -- replay -----------------------------------------------------------------
def test_replay_reproduces_captured_bytes() -> None:
    """A replayed frame is the captured bytes unchanged, and still passes subscriber filters."""
    genuine = _legitimate_relay().publish([GooseValue.boolean(True)], timestamp=1_700_000_000.0)

    replayed = GooseAttacker.replay(genuine)

    assert replayed == genuine
    fresh_sub = GooseSubscriber(appid=APPID, gocb_ref=GOCB_REF)
    reception = fresh_sub.receive(replayed)
    assert reception.message.data == [GooseValue.boolean(True)]
