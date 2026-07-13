"""Build verification tests (BVT) for the IEC 61850 / GOOSE feature.

A minimal, fast smoke suite proving the GOOSE critical path works end to end:
build a dataset from the information model, publish it as a GOOSE frame, and
subscribe to decode the same bytes back. Deliberately overlaps the detailed
tests — it exists to catch a fundamentally broken build fast.

Run just this suite with ``uv run pytest -m bvt``.
"""

from __future__ import annotations

import pytest

from pac_sim.protocols.iec61850 import (
    IED,
    BasicType,
    DataAttribute,
    DataObject,
    DataSet,
    FunctionalConstraint,
    GoosePublisher,
    GooseSubscriber,
    GooseValue,
    LogicalDevice,
    LogicalNode,
    goose_values_from_dataset,
)

pytestmark = pytest.mark.bvt


def test_bvt_goose_publish_subscribe_round_trip() -> None:
    """A dataset is published as a GOOSE frame and decoded back unchanged."""
    ied = IED("SIM")
    ld = ied.add(LogicalDevice("SIMLD"))
    ln = ld.add(LogicalNode("XCBR1"))
    pos = ln.add(DataObject("Pos"))
    pos.add(DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST, value=True))
    pos.add(DataAttribute("q", BasicType.INT16U, FunctionalConstraint.ST, value=0))
    dataset = DataSet("GooseDs", ["SIMLD/XCBR1.Pos.stVal", "SIMLD/XCBR1.Pos.q"])

    publisher = GoosePublisher("SIMLD/LLN0.GO$gcb01", "SIMLD/LLN0.GooseDs", "Trip", appid=0x0001)
    subscriber = GooseSubscriber(appid=0x0001, gocb_ref="SIMLD/LLN0.GO$gcb01")

    frame = publisher.publish(goose_values_from_dataset(ied, dataset), timestamp=1_700_000_000.0)

    reception = subscriber.receive(frame)
    assert reception.message.data == [GooseValue.boolean(True), GooseValue.unsigned(0)]
    assert reception.message.st_num == 1
    assert reception.message.sq_num == 0
