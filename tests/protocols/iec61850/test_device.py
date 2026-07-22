"""Tests for GooseDevice — the model-bound GOOSE device."""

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

APPID = 0x2001
GOCB_REF = "LD0/LLN0.GO$gcb"
DATASET_REF = "LD0/LLN0.Ds"


def _device_with_flag() -> tuple[GooseDevice, DataAttribute]:
    ied = IED("IED1")
    ld = ied.add(LogicalDevice("LD0"))
    ln = ld.add(LogicalNode("GGIO1"))
    do = ln.add(DataObject("Ind1"))
    st_val = do.add(DataAttribute("stVal", BasicType.BOOLEAN, FunctionalConstraint.ST))
    assert isinstance(st_val, DataAttribute)
    device = GooseDevice(ied)
    device.add_control_block(
        GOCB_REF, DataSet("Ds", ["LD0/GGIO1.Ind1.stVal"]), DATASET_REF, "id", appid=APPID
    )
    return device, st_val


def test_name_delegates_to_ied() -> None:
    device, _ = _device_with_flag()
    assert device.name == "IED1"


def test_constructing_from_a_name_builds_an_empty_ied() -> None:
    device = GooseDevice("GW")
    assert device.name == "GW"
    assert device.ied.logical_devices == {}


def test_constructing_from_an_ied_keeps_it() -> None:
    ied = IED("EXISTING")
    device = GooseDevice(ied)
    assert device.ied is ied


def test_step_emits_one_frame_per_control_block() -> None:
    device, _ = _device_with_flag()
    assert len(device.step(timestamp=1.0)) == 1
    assert all(isinstance(frame, bytes) for frame in device.step(timestamp=1.0))


def test_step_emits_state_change_on_dataset_mutation() -> None:
    device, flag = _device_with_flag()
    receiver, _ = _device_with_flag()  # a second device just to decode/observe
    captured: list[GooseReception] = []
    receiver.subscribe(APPID, GOCB_REF, captured.append)

    for frame in device.step(timestamp=1.0):
        receiver.deliver(frame)
    assert captured[-1].message.st_num == 1
    assert captured[-1].message.data == [GooseValue.boolean(False)]

    # Heartbeat: same state, sqNum advances but stNum does not.
    for frame in device.step(timestamp=1.0):
        receiver.deliver(frame)
    assert captured[-1].message.st_num == 1
    assert captured[-1].message.sq_num == 1
    assert captured[-1].state_changed is False

    # Mutate the model → the next step publishes a new state.
    flag.value = True
    for frame in device.step(timestamp=2.0):
        receiver.deliver(frame)
    assert captured[-1].message.st_num == 2
    assert captured[-1].message.sq_num == 0
    assert captured[-1].state_changed is True
    assert captured[-1].message.data == [GooseValue.boolean(True)]


def test_deliver_routes_only_matching_subscriptions() -> None:
    publisher, _ = _device_with_flag()
    listener = GooseDevice("LISTENER")
    matched: list[GooseReception] = []
    other: list[GooseReception] = []
    listener.subscribe(APPID, GOCB_REF, matched.append)
    listener.subscribe(APPID + 1, GOCB_REF, other.append)  # wrong APPID

    frame = publisher.step(timestamp=1.0)[0]
    delivered = listener.deliver(frame)

    assert len(delivered) == 1
    assert len(matched) == 1
    assert other == []


def test_deliver_ignores_unsubscribed_frame() -> None:
    publisher, _ = _device_with_flag()
    listener = GooseDevice("LISTENER")  # no subscriptions
    assert listener.deliver(publisher.step(timestamp=1.0)[0]) == []


def test_device_with_no_control_blocks_emits_nothing() -> None:
    device = GooseDevice("IDLE")
    assert device.step(timestamp=1.0) == []


def test_max_st_num_tracks_the_highest_published_state() -> None:
    device = GooseDevice("IDLE")
    assert device.max_st_num == 0  # nothing published yet

    publisher, flag = _device_with_flag()
    _ = publisher.step(timestamp=1.0)  # first publish → stNum 1
    assert publisher.max_st_num == 1
    flag.value = True
    _ = publisher.step(timestamp=2.0)  # state change → stNum 2
    assert publisher.max_st_num == 2
