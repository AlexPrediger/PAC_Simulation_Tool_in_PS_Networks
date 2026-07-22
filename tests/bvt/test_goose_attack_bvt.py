"""Build verification test (BVT) for the GOOSE spoofing attack simulation.

A minimal smoke test of the attack critical path: sniff a legitimate frame, forge a counterfeit
with a bumped ``stNum``, and confirm a subscriber accepts the attacker's value as a genuine state
change. Deliberately overlaps the detailed tests in
``tests/protocols/iec61850/test_goose_attacks.py`` — it exists to catch a fundamentally broken
build fast.

Run just this suite with ``uv run pytest -m bvt``.
"""

from __future__ import annotations

import pytest

from pac_sim.protocols.iec61850 import (
    GooseAttacker,
    GoosePublisher,
    GooseSubscriber,
    GooseValue,
)

pytestmark = pytest.mark.bvt


def test_bvt_forged_goose_is_accepted_as_genuine() -> None:
    relay = GoosePublisher("LD0/LLN0$GO$gcb", "LD0/LLN0$DS", "Relay", appid=0x1001)
    genuine = relay.publish([GooseValue.boolean(False)], timestamp=1_700_000_000.0)

    attacker = GooseAttacker.from_frame(genuine)
    forged = attacker.forge([GooseValue.boolean(True)], st_num=2, timestamp=1_700_000_000.5)

    sub = GooseSubscriber(appid=0x1001, gocb_ref="LD0/LLN0$GO$gcb")
    _ = sub.receive(genuine)
    reception = sub.receive(forged)

    assert reception.state_changed is True
    assert reception.message.data == [GooseValue.boolean(True)]
