"""Tests for the IEC 61850 information model."""

from __future__ import annotations

import pytest

from pac_sim.protocols.iec61850 import (
    IED,
    BasicType,
    DataAttribute,
    DataObject,
    DataSet,
    FunctionalConstraint,
    LogicalDevice,
    LogicalNode,
    ObjectNotFoundError,
)


def _breaker_ied() -> IED:
    """A small IED: SIMLD/XCBR1.Pos with stVal (status) and q (quality)."""
    ied = IED("SIM")
    ld = ied.add(LogicalDevice("SIMLD"))
    ln = ld.add(LogicalNode("XCBR1"))
    pos = ln.add(DataObject("Pos"))
    pos.add(DataAttribute("stVal", BasicType.INT8, FunctionalConstraint.ST, value=2))
    pos.add(DataAttribute("q", BasicType.INT16U, FunctionalConstraint.ST, value=0))
    return ied


def test_resolve_data_attribute() -> None:
    ied = _breaker_ied()
    node = ied.resolve("SIMLD/XCBR1.Pos.stVal")
    assert isinstance(node, DataAttribute)
    assert node.value == 2
    assert node.fc is FunctionalConstraint.ST


def test_resolve_data_object() -> None:
    ied = _breaker_ied()
    node = ied.resolve("SIMLD/XCBR1.Pos")
    assert isinstance(node, DataObject)
    assert set(node.children) == {"stVal", "q"}


def test_resolve_missing_reference_raises() -> None:
    ied = _breaker_ied()
    with pytest.raises(ObjectNotFoundError):
        ied.resolve("SIMLD/XCBR1.Pos.ctlVal")


def test_resolve_without_slash_raises() -> None:
    ied = _breaker_ied()
    with pytest.raises(ObjectNotFoundError):
        ied.resolve("SIMLD.XCBR1.Pos")


def test_resolve_descend_into_leaf_raises() -> None:
    ied = _breaker_ied()
    with pytest.raises(ObjectNotFoundError):
        ied.resolve("SIMLD/XCBR1.Pos.stVal.nope")


def test_resolve_too_few_segments_raises() -> None:
    ied = _breaker_ied()
    with pytest.raises(ObjectNotFoundError):
        ied.resolve("SIMLD/XCBR1")  # LNName only, no DoName


def test_resolve_unknown_logical_device_raises() -> None:
    ied = _breaker_ied()
    with pytest.raises(ObjectNotFoundError):
        ied.resolve("NOPE/XCBR1.Pos")


def test_resolve_unknown_logical_node_raises() -> None:
    ied = _breaker_ied()
    with pytest.raises(ObjectNotFoundError):
        ied.resolve("SIMLD/NOPE.Pos")


def test_resolve_unknown_data_object_raises() -> None:
    ied = _breaker_ied()
    with pytest.raises(ObjectNotFoundError):
        ied.resolve("SIMLD/XCBR1.Nope")


def test_dataset_leaves_expand_object_and_attribute() -> None:
    ied = _breaker_ied()
    # First member is a whole data object (expands to its two attributes),
    # second is a single attribute.
    dataset = DataSet("GooseDs", ["SIMLD/XCBR1.Pos", "SIMLD/XCBR1.Pos.stVal"])
    leaves = list(dataset.leaves(ied))
    assert [leaf.name for leaf in leaves] == ["stVal", "q", "stVal"]


def test_dataset_preserves_member_order() -> None:
    ied = _breaker_ied()
    dataset = DataSet("Ds", ["SIMLD/XCBR1.Pos.q", "SIMLD/XCBR1.Pos.stVal"])
    assert [leaf.name for leaf in dataset.leaves(ied)] == ["q", "stVal"]
