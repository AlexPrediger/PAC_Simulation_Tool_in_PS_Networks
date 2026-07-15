"""IEC 61850 information model.

A compact, transport-agnostic model of the IEC 61850 object hierarchy
(IEC 61850-7-x): a server / IED contains logical devices, each containing
logical nodes, each containing data objects, which in turn contain data
attributes (the addressable leaf values). Every leaf carries a functional
constraint (FC) and a basic type.

Objects are addressed with the standard object-reference syntax
``LDName/LNName.DoName.DaName`` (dotted path). Datasets collect an ordered list
of such references; a GOOSE control block later publishes their values (see
:mod:`pac_sim.protocols.iec61850.goose`).

The model here is deliberately independent of any wire encoding — it stays
useful for non-networked simulation and tests, mirroring how the Modbus device
model is kept separate from its TCP server.

Example:
    Build a small model, resolve a leaf by its object reference, and expand a
    dataset to the attribute values a GOOSE frame would carry::

        >>> ied = IED("Relay")
        >>> ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("XCBR1"))
        >>> pos = ln.add(DataObject("Pos"))
        >>> stval = DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST)
        >>> _ = pos.add(stval)
        >>> stval.value = True
        >>> ied.resolve("LD0/XCBR1.Pos.stVal").value
        True
        >>> dataset = DataSet("DS", ["LD0/XCBR1.Pos.stVal"])
        >>> [(leaf.name, leaf.value) for leaf in dataset.leaves(ied)]
        [('stVal', True)]
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum

from pac_sim.protocols.iec61850.exceptions import ObjectNotFoundError

# A leaf value carried by a data attribute. Kept to the scalar basic types the
# model needs; structured values are expressed as nested data objects.
AttributeValue = bool | int | float | str


class FunctionalConstraint(Enum):
    """IEC 61850-7-2 functional constraints (the common subset)."""

    ST = "ST"  # status information
    MX = "MX"  # measurands (analogue values)
    CO = "CO"  # control
    SP = "SP"  # setpoint
    SV = "SV"  # substitution
    CF = "CF"  # configuration
    DC = "DC"  # description
    SG = "SG"  # setting group
    EX = "EX"  # extended definition


class BasicType(Enum):
    """IEC 61850-7-2 basic data types supported by the model."""

    BOOLEAN = "BOOLEAN"
    INT8 = "INT8"
    INT16 = "INT16"
    INT32 = "INT32"
    INT8U = "INT8U"
    INT16U = "INT16U"
    INT32U = "INT32U"
    FLOAT32 = "FLOAT32"
    VISIBLE_STRING = "VisString255"


@dataclass
class DataAttribute:
    """An addressable leaf value with a basic type and functional constraint."""

    name: str
    basic_type: BasicType
    fc: FunctionalConstraint
    value: AttributeValue = 0


@dataclass
class DataObject:
    """A named node holding child data objects and/or data attributes."""

    name: str
    children: dict[str, DataNode] = field(default_factory=dict)

    def add(self, node: DataNode) -> DataNode:
        """Add a child node (keyed by its name) and return it."""
        self.children[node.name] = node
        return node


@dataclass
class LogicalNode:
    """A logical node (e.g. ``LLN0``, ``XCBR1``) grouping data objects."""

    name: str
    data_objects: dict[str, DataObject] = field(default_factory=dict)

    def add(self, data_object: DataObject) -> DataObject:
        self.data_objects[data_object.name] = data_object
        return data_object


@dataclass
class LogicalDevice:
    """A logical device grouping logical nodes."""

    name: str
    logical_nodes: dict[str, LogicalNode] = field(default_factory=dict)

    def add(self, logical_node: LogicalNode) -> LogicalNode:
        self.logical_nodes[logical_node.name] = logical_node
        return logical_node


@dataclass
class IED:
    """An intelligent electronic device (server) containing logical devices."""

    name: str
    logical_devices: dict[str, LogicalDevice] = field(default_factory=dict)

    def add(self, logical_device: LogicalDevice) -> LogicalDevice:
        self.logical_devices[logical_device.name] = logical_device
        return logical_device

    def resolve(self, reference: str) -> DataNode:
        """Resolve an object reference ``LDName/LNName.DoName[.DaName...]``.

        Example:
            >>> ied = IED("Relay")
            >>> ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("XCBR1"))
            >>> _ = ln.add(DataObject("Pos"))
            >>> ied.resolve("LD0/XCBR1.Pos").name
            'Pos'

        Raises:
            ObjectNotFoundError: if any segment of the path does not exist, or
                the reference is malformed (missing ``/`` or data object).
        """
        if "/" not in reference:
            raise ObjectNotFoundError(f"reference {reference!r} is missing '/' (LDName/…)")
        ld_name, tail = reference.split("/", 1)
        segments = tail.split(".")
        if len(segments) < 2:
            raise ObjectNotFoundError(f"reference {reference!r} must name at least LNName.DoName")
        ln_name, do_name, *rest = segments

        ld = self.logical_devices.get(ld_name)
        if ld is None:
            raise ObjectNotFoundError(f"no logical device {ld_name!r} in IED {self.name!r}")
        ln = ld.logical_nodes.get(ln_name)
        if ln is None:
            raise ObjectNotFoundError(f"no logical node {ln_name!r} in {ld_name!r}")
        do = ln.data_objects.get(do_name)
        if do is None:
            raise ObjectNotFoundError(f"no data object {do_name!r} in {ld_name}/{ln_name}")

        node: DataNode = do
        walked = f"{ld_name}/{ln_name}.{do_name}"
        for segment in rest:
            if not isinstance(node, DataObject):
                raise ObjectNotFoundError(f"{walked!r} is a leaf; cannot descend into {segment!r}")
            child = node.children.get(segment)
            if child is None:
                raise ObjectNotFoundError(f"no child {segment!r} under {walked!r}")
            node = child
            walked = f"{walked}.{segment}"
        return node


# Recursive union of the two node kinds a data object may contain.
DataNode = DataObject | DataAttribute


@dataclass
class DataSet:
    """An ordered collection of object references published together.

    Members are object references into an :class:`IED`. A reference may point at
    a :class:`DataAttribute` (a single value) or a :class:`DataObject` (a
    structure of its descendant attributes), matching how FCDA/FCD dataset
    entries work in IEC 61850.
    """

    name: str
    members: list[str] = field(default_factory=list)

    def leaves(self, ied: IED) -> Iterator[DataAttribute]:
        """Yield every data attribute the dataset expands to, in member order."""
        for reference in self.members:
            yield from _iter_attributes(ied.resolve(reference))


def _iter_attributes(node: DataNode) -> Iterator[DataAttribute]:
    """Depth-first yield of the attribute leaves reachable from ``node``."""
    if isinstance(node, DataAttribute):
        yield node
        return
    for child in node.children.values():
        yield from _iter_attributes(child)
