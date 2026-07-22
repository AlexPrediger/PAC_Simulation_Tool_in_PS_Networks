"""IEC 61850 information model.

A compact, transport-agnostic model of the IEC 61850 object hierarchy (IEC 61850-7-x): a server /
IED contains logical devices, each containing logical nodes, each containing data objects, which in
turn contain data attributes (the addressable leaf values). Every leaf carries a functional
constraint (FC) and a basic type.

Objects are addressed with the standard object-reference syntax ``LDName/LNName.DoName.DaName``
(dotted path). Datasets collect an ordered list of such references; a GOOSE control block later
publishes their values (see ``pac_sim.protocols.iec61850.goose``).

The model here is deliberately independent of any wire encoding — it stays useful for non-networked
simulation and tests, mirroring how the Modbus device model is kept separate from its TCP server.

Example:
    Build a small model, resolve a leaf by its object reference, and expand a
    dataset to the attribute values a GOOSE frame would carry:

    ```{python}
    from pac_sim.protocols.iec61850.model import (
        IED, BasicType, DataAttribute, DataObject, DataSet,
        FunctionalConstraint, LogicalDevice, LogicalNode,
    )

    ied = IED("Relay")
    ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("XCBR1"))
    pos = ln.add(DataObject("Pos"))
    stval = DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST)
    _ = pos.add(stval)
    stval.value = True
    print(ied.resolve("LD0/XCBR1.Pos.stVal").value)
    dataset = DataSet("DS", ["LD0/XCBR1.Pos.stVal"])
    print([(leaf.name, leaf.value) for leaf in dataset.leaves(ied)])
    ```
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
    """An addressable leaf value with a basic type and functional constraint.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.model import BasicType, DataAttribute, FunctionalConstraint

        stval = DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST)
        stval.value = True
        print((stval.name, stval.value))
        print(stval.basic_type.value)
        ```
    """

    name: str
    basic_type: BasicType
    fc: FunctionalConstraint
    value: AttributeValue = 0


@dataclass
class DataObject:
    """A named node holding child data objects and/or data attributes.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.model import (
            BasicType, DataAttribute, DataObject, FunctionalConstraint,
        )

        pos = DataObject("Pos")
        stval = pos.add(DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST))
        print(list(pos.children))  # children are keyed by name
        print(stval.name)          # add() returns the child it stored
        ```
    """

    name: str
    children: dict[str, DataNode] = field(default_factory=dict)

    def add(self, node: DataNode) -> DataNode:
        """Add a child node (keyed by its name) and return it."""
        self.children[node.name] = node
        return node


@dataclass
class LogicalNode:
    """A logical node (e.g. ``LLN0``, ``XCBR1``) grouping data objects.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.model import DataObject, LogicalNode

        xcbr = LogicalNode("XCBR1")
        xcbr.add(DataObject("Pos"))
        print(list(xcbr.data_objects))
        ```
    """

    name: str
    data_objects: dict[str, DataObject] = field(default_factory=dict)

    def add(self, data_object: DataObject) -> DataObject:
        """Add a data object (keyed by its name) and return it."""
        self.data_objects[data_object.name] = data_object
        return data_object


@dataclass
class LogicalDevice:
    """A logical device grouping logical nodes.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.model import LogicalDevice, LogicalNode

        ld = LogicalDevice("LD0")
        ld.add(LogicalNode("LLN0"))
        ld.add(LogicalNode("XCBR1"))
        print(list(ld.logical_nodes))
        ```
    """

    name: str
    logical_nodes: dict[str, LogicalNode] = field(default_factory=dict)

    def add(self, logical_node: LogicalNode) -> LogicalNode:
        """Add a logical node (keyed by its name) and return it."""
        self.logical_nodes[logical_node.name] = logical_node
        return logical_node


@dataclass
class IED:
    """An intelligent electronic device (server) containing logical devices.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.model import (
            IED, BasicType, DataAttribute, DataObject, FunctionalConstraint,
            LogicalDevice, LogicalNode,
        )

        ied = IED("Relay")
        ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("XCBR1"))
        pos = ln.add(DataObject("Pos"))
        _ = pos.add(DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST))
        print(list(ied.logical_devices))
        print(ied.resolve("LD0/XCBR1.Pos.stVal").name)  # address a leaf by object reference
        ```
    """

    name: str
    logical_devices: dict[str, LogicalDevice] = field(default_factory=dict)

    def add(self, logical_device: LogicalDevice) -> LogicalDevice:
        """Add a logical device (keyed by its name) and return it."""
        self.logical_devices[logical_device.name] = logical_device
        return logical_device

    def resolve(self, reference: str) -> DataNode:
        """Resolve an object reference ``LDName/LNName.DoName[.DaName...]``.

        Example:
            ```{python}
            from pac_sim.protocols.iec61850.model import (
                IED, DataObject, LogicalDevice, LogicalNode,
            )

            ied = IED("Relay")
            ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("XCBR1"))
            _ = ln.add(DataObject("Pos"))
            print(ied.resolve("LD0/XCBR1.Pos").name)
            ```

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

    Members are object references into an `IED`. A reference may point at a `DataAttribute` (a
    single value) or a `DataObject` (a structure of its descendant attributes), matching how
    FCDA/FCD dataset entries work in IEC 61850.

    Example:
        ```{python}
        from pac_sim.protocols.iec61850.model import (
            IED, BasicType, DataAttribute, DataObject, DataSet,
            FunctionalConstraint, LogicalDevice, LogicalNode,
        )

        ied = IED("Relay")
        ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("GGIO1"))
        trip = DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST)
        trip.value = True
        _ = ln.add(DataObject("Trip")).add(trip)
        ds = DataSet("DS", ["LD0/GGIO1.Trip.stVal"])
        print([(leaf.name, leaf.value) for leaf in ds.leaves(ied)])
        ```
    """

    name: str
    members: list[str] = field(default_factory=list)

    def leaves(self, ied: IED) -> Iterator[DataAttribute]:
        """Yield every data attribute the dataset expands to, in member order.

        Example:
            ```{python}
            from pac_sim.protocols.iec61850.model import (
                IED, BasicType, DataAttribute, DataObject, DataSet,
                FunctionalConstraint, LogicalDevice, LogicalNode,
            )

            ied = IED("Relay")
            ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("GGIO1"))
            pos = ln.add(DataObject("Pos"))
            _ = pos.add(DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST))
            _ = pos.add(DataAttribute("q", BasicType.INT16U, FunctionalConstraint.ST))
            # a reference to the DataObject expands to all its attribute leaves, in order
            print([leaf.name for leaf in DataSet("DS", ["LD0/GGIO1.Pos"]).leaves(ied)])
            ```
        """
        for reference in self.members:
            yield from _iter_attributes(ied.resolve(reference))


def _iter_attributes(node: DataNode) -> Iterator[DataAttribute]:
    """Depth-first yield of the attribute leaves reachable from ``node``."""
    if isinstance(node, DataAttribute):
        yield node
        return
    for child in node.children.values():
        yield from _iter_attributes(child)
