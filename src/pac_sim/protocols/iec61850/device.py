"""A cohesive GOOSE device binding an information model to its communication.

`IED` (in ``pac_sim.protocols.iec61850.model``) is just the data model — a device's object tree. A
real IEC 61850 device also *publishes* some datasets as GOOSE control blocks and *subscribes* to
others, reacting to what it receives. `GooseDevice` composes those concerns: one instance per
physical IED, owning its control blocks and subscriptions.

Publishers pull their values straight from the device's own `DataSet`s, so mutating the model (e.g.
``trip.value = True``) and calling `GooseDevice.step` is all it takes to emit the right GOOSE — a
state-change frame when a dataset changed, a heartbeat retransmission otherwise.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from pac_sim.protocols.iec61850.goose import (
    DEFAULT_APPID,
    DEFAULT_DESTINATION,
    DEFAULT_SOURCE,
    GooseFrame,
    GoosePublisher,
    GooseReception,
    GooseSubscriber,
    GooseValue,
    decode_goose_pdu,
    goose_values_from_dataset,
)
from pac_sim.protocols.iec61850.model import IED, DataSet

ReceiveCallback = Callable[[GooseReception], None]


@dataclass
class _ControlBlock:
    """A GOOSE control block the device publishes, plus its last snapshot."""

    publisher: GoosePublisher
    dataset: DataSet
    last_values: list[GooseValue] | None = None


@dataclass
class _Subscription:
    """A GOOSE stream the device listens to and a callback to react to it."""

    appid: int
    gocb_ref: str
    subscriber: GooseSubscriber
    callback: ReceiveCallback


class GooseDevice:
    """An IEC 61850 device: an `IED` plus the GOOSE it
    publishes/subscribes.

    Register the control blocks it publishes with `GooseDevice.add_control_block` and the streams
    it consumes with `GooseDevice.subscribe`, then drive it with `GooseDevice.step` (emit due
    frames) and `GooseDevice.deliver` (handle an inbound frame).

    Example:
        Build an IED with one boolean, publish it, then flip it and observe the
        state-change framing (``stNum`` bumps, ``sqNum`` resets):

        ```{python}
        from pac_sim.protocols.iec61850 import (
            IED, DataSet, GooseDevice, GooseFrame, decode_goose_pdu,
        )
        from pac_sim.protocols.iec61850.model import (
            BasicType, DataAttribute, DataObject, FunctionalConstraint,
            LogicalDevice, LogicalNode,
        )

        ied = IED("Relay")
        ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("GGIO1"))
        trip = DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST)
        _ = ln.add(DataObject("Trip")).add(trip)
        dataset = DataSet("DS", ["LD0/GGIO1.Trip.stVal"])
        device = GooseDevice(ied)
        cb = device.add_control_block("Relay/LLN0$GO$gcb", dataset, "Relay/LLN0$DS", "GID")
        _ = device.step(timestamp=0.0)       # first publish (stNum=1, sqNum=0)
        trip.value = True
        frames = device.step(timestamp=1.0)  # value changed -> new state
        message = decode_goose_pdu(GooseFrame.decode(frames[0]).apdu)
        print((message.st_num, message.sq_num))
        ```
    """

    def __init__(self, ied: IED | str) -> None:
        """Wrap an `IED`, or a name for a fresh empty one to
        build up later."""
        self.ied = IED(ied) if isinstance(ied, str) else ied
        self._blocks: list[_ControlBlock] = []
        self._subscriptions: list[_Subscription] = []

    @property
    def name(self) -> str:
        return self.ied.name

    @property
    def max_st_num(self) -> int:
        """The highest ``stNum`` across the device's control blocks (0 if none published).

        Useful to an observer (or an attacker sniffing the bus) that wants to pick a ``stNum``
        ahead of the device's current state so a subscriber treats a new frame as a fresh event.
        """
        return max((block.publisher.st_num for block in self._blocks), default=0)

    def add_control_block(
        self,
        gocb_ref: str,
        dataset: DataSet,
        dataset_ref: str,
        go_id: str,
        *,
        appid: int = DEFAULT_APPID,
        conf_rev: int = 1,
        destination: bytes = DEFAULT_DESTINATION,
        source: bytes = DEFAULT_SOURCE,
        time_allowed_to_live: int = 2000,
        vlan_id: int | None = None,
    ) -> GoosePublisher:
        """Publish ``dataset`` as a GOOSE control block; returns its publisher."""
        publisher = GoosePublisher(
            gocb_ref,
            dataset_ref,
            go_id,
            conf_rev=conf_rev,
            appid=appid,
            destination=destination,
            source=source,
            time_allowed_to_live=time_allowed_to_live,
            vlan_id=vlan_id,
        )
        self._blocks.append(_ControlBlock(publisher=publisher, dataset=dataset))
        return publisher

    def subscribe(self, appid: int, gocb_ref: str, on_receive: ReceiveCallback) -> None:
        """React to GOOSE matching ``appid`` and ``gocb_ref`` via ``on_receive``.

        Example:
            ```{python}
            from pac_sim.protocols.iec61850 import GoosePublisher, GooseDevice, GooseValue

            relay = GoosePublisher("gcb", "DS", "GID", appid=0x1001)
            breaker = GooseDevice("Breaker")
            seen = []
            breaker.subscribe(0x1001, "gcb", lambda r: seen.append(r.message.data[0].value))
            _ = breaker.deliver(relay.publish([GooseValue.boolean(True)], timestamp=0.0))
            print(seen)  # the callback fired with the delivered value
            ```
        """
        self._subscriptions.append(
            _Subscription(
                appid=appid,
                gocb_ref=gocb_ref,
                subscriber=GooseSubscriber(appid=appid, gocb_ref=gocb_ref),
                callback=on_receive,
            )
        )

    def step(self, *, timestamp: float | None = None) -> list[bytes]:
        """Emit one frame per control block.

        A control block whose dataset changed since it was last published sends a state-change
        frame (``stNum`` bumped, ``sqNum`` reset); an unchanged one sends a heartbeat
        retransmission (``sqNum`` bumped).

        Example:
            ```{python}
            from pac_sim.protocols.iec61850 import (
                IED, DataSet, GooseDevice, GooseFrame, decode_goose_pdu,
            )
            from pac_sim.protocols.iec61850.model import (
                BasicType, DataAttribute, DataObject, FunctionalConstraint,
                LogicalDevice, LogicalNode,
            )

            ied = IED("Relay")
            ln = ied.add(LogicalDevice("LD0")).add(LogicalNode("GGIO1"))
            trip = DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST)
            _ = ln.add(DataObject("Trip")).add(trip)
            device = GooseDevice(ied)
            _ = device.add_control_block(
                "gcb", DataSet("DS", ["LD0/GGIO1.Trip.stVal"]), "DS", "GID"
            )

            def st_sq(frame):
                m = decode_goose_pdu(GooseFrame.decode(frame).apdu)
                return (m.st_num, m.sq_num)

            print(st_sq(device.step(timestamp=0.0)[0]))  # first publish
            print(st_sq(device.step(timestamp=1.0)[0]))  # unchanged -> heartbeat, sqNum++
            trip.value = True
            print(st_sq(device.step(timestamp=2.0)[0]))  # changed -> state change, stNum++, sqNum=0
            ```
        """
        moment = time.time() if timestamp is None else timestamp
        frames: list[bytes] = []
        for block in self._blocks:
            values = goose_values_from_dataset(self.ied, block.dataset)
            if block.last_values is None or values != block.last_values:
                frame = block.publisher.publish(values, timestamp=moment)
                block.last_values = values
            else:
                frame = block.publisher.resend()
            frames.append(frame)
        return frames

    def deliver(self, frame: bytes) -> list[GooseReception]:
        """Route an inbound frame to every matching subscription.

        Returns the receptions delivered (empty if nothing subscribed to it).

        Example:
            ```{python}
            from pac_sim.protocols.iec61850 import GoosePublisher, GooseDevice, GooseValue

            relay = GoosePublisher("gcb", "DS", "GID", appid=0x1001)
            breaker = GooseDevice("Breaker")
            breaker.subscribe(0x1001, "gcb", lambda r: None)
            frame = relay.publish([GooseValue.boolean(True)], timestamp=0.0)
            print(len(breaker.deliver(frame)))  # 1 matching subscription
            other = GoosePublisher("other", "DS", "GID", appid=0x2002)
            print(len(breaker.deliver(other.publish([GooseValue.boolean(True)]))))  # no match -> 0
            ```
        """
        parsed = GooseFrame.decode(frame)
        gocb_ref = decode_goose_pdu(parsed.apdu).gocb_ref
        receptions: list[GooseReception] = []
        for subscription in self._subscriptions:
            if subscription.appid == parsed.appid and subscription.gocb_ref == gocb_ref:
                reception = subscription.subscriber.receive(frame)
                subscription.callback(reception)
                receptions.append(reception)
        return receptions
