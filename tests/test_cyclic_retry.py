# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A cyclic message the bus will not take keeps trying, and is warned of once.

Alone on the bus nothing acknowledges a frame, the adapter's queue fills and
every send fails; python-can ended the message's thread on the first.
"""

import threading
import time

import can
import pytest

from pycangui.core import cyclic_retry
from pycangui.core.bus import BusManager


@pytest.fixture
def bus(app, monkeypatch):
    monkeypatch.setattr(cyclic_retry, "QUIET_S", 0.1)
    made = BusManager("CAN 1")
    made.connect_bus("virtual", "vcan_cyclic_retry", 500_000, False)
    made.alone = True
    made.sent = 0
    real = made.bus.send

    def send(msg, timeout=None):
        if made.alone:
            raise can.CanOperationError("The transmit queue is full")
        made.sent += 1
        real(msg, timeout)

    made.bus.send = send
    made.warnings, made.notes = [], []
    made.warning.connect(made.warnings.append)
    made.note.connect(made.notes.append)
    yield made
    made.disconnect_bus()


@pytest.fixture
def escaped(monkeypatch):
    """What got out of a thread, which pycangui reports as a bug of its own."""
    caught = []
    monkeypatch.setattr(threading, "excepthook", caught.append)
    return caught


def until(condition, seconds=5.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    return condition()


def report(bus):
    bus._report_failed_sends(time.monotonic())


def lost(bus):
    return sum(each.lost for each in bus._retry._failing.values())


def test_it_keeps_trying_and_is_sent_once_there_is_somebody_there(bus, escaped):
    first = bus.send_periodic(0x118, b"\x01", 0.01)
    second = bus.send_periodic(0x119, b"\x01", 0.01)
    assert until(lambda: lost(bus) > 10)
    report(bus)
    report(bus)
    assert len(bus.warnings) == 1, "once for the channel, however many messages or tries"

    bus.alone = False
    assert until(lambda: bus.sent > 4)
    assert until(lambda: report(bus) or bus.notes)
    assert len(bus.notes) == 1 and len(bus.warnings) == 1
    assert not first.stopped and not second.stopped and not escaped

    bus.alone = True
    assert until(lambda: lost(bus) > 0)
    report(bus)
    assert len(bus.warnings) == 2, "a second time is news again"


def test_one_stopped_while_failing_is_not_said_to_be_sent_again(bus, escaped):
    task = bus.send_periodic(0x118, b"\x01", 0.01)
    assert until(lambda: lost(bus) > 0)
    report(bus)
    task.stop()
    task.thread.join(2)
    assert not task.thread.is_alive(), "stopping it still stops it"
    report(bus)
    assert not bus.notes and not bus.cyclic() and not escaped


def test_one_a_protocol_library_starts_is_covered_too(bus, escaped):
    """CANopen's SYNC, straight to python-can."""
    task = bus.bus.send_periodic(can.Message(arbitration_id=0x80), 0.01)
    assert until(lambda: lost(bus) > 3)
    assert not task.stopped and not escaped


def test_one_asked_not_to_start_does_not(bus):
    task = bus.bus.send_periodic(can.Message(arbitration_id=0x80), 0.01, autostart=False)
    assert task.stopped
