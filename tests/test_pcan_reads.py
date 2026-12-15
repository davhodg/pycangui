# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A PCAN on a bus in trouble is waited for, rather than read without a pause.

python-can's own PCAN code over a driver made up here."""

from __future__ import annotations

import time
from collections import deque

import pytest
from can.interfaces.pcan import basic, pcan

from pycangui.core.bus import BusManager

EMPTY, LIGHT, HEAVY, OFF, PASSIVE = 0x20, 0x04, 0x08, 0x10, 0x40000


class Driver:
    """Answers each read with what is queued, then with ``idle`` for good."""

    def __init__(self) -> None:
        self.idle = EMPTY
        self.queued: deque = deque()
        self.reads = 0

    def Initialize(self, *_args):
        return 0

    def SetValue(self, *_args):
        return 0

    def GetValue(self, *_args):
        return 0, b"4.9.0.0"  # the version, which it checks on opening

    def GetStatus(self, *_args):
        return self.idle & ~EMPTY

    def Uninitialize(self, *_args):
        return 0

    def GetErrorText(self, *_args):
        return 0, b"the bus is in trouble"

    def Read(self, _channel):
        self.reads += 1
        code, can_id, *kind = self.queued.popleft() if self.queued else (self.idle, 0)
        msg = basic.TPCANMsg()
        msg.ID, msg.LEN = can_id, 0
        if kind:
            msg.MSGTYPE = kind[0]
        return code, msg, basic.TPCANTimestamp()


@pytest.fixture
def connected(app, monkeypatch):
    driver = Driver()
    monkeypatch.setattr(pcan, "PCANBasic", lambda: driver)
    monkeypatch.setattr(pcan, "HAS_EVENTS", False)  # it asks every 1 ms instead
    manager = BusManager()
    said: list[str] = []
    manager.error.connect(said.append)
    manager.connect_bus("pcan", "PCAN_USBBUS1", 500000, False)
    assert manager.is_connected, said
    yield manager, driver
    manager.disconnect_bus()


@pytest.mark.parametrize(
    "idle", [EMPTY, *(s | e for s in (LIGHT, HEAVY, OFF, PASSIVE) for e in (EMPTY, 0))]
)
def test_nothing_to_read_is_waited_for_whatever_state_the_bus_is_in(connected, idle):
    manager, driver = connected
    driver.idle = idle
    before = driver.reads
    time.sleep(0.5)
    assert driver.reads - before < 1500, "at most two each millisecond, not as fast as it can"
    assert manager.notifier.exception is None


@pytest.mark.parametrize("failure", [0x1400, 0x1C00, 0x4000000])  # unplugged, closed
def test_an_adapter_that_is_gone_is_not_read_as_fast_as_it_can(connected, failure):
    manager, driver = connected
    driver.idle = failure
    before = driver.reads
    time.sleep(0.5)
    assert 0 < driver.reads - before < 200
    assert manager.notifier.exception is not None, "and it is reported"


@pytest.mark.parametrize("status", [0, HEAVY, 0x1400])
def test_a_channel_that_hears_nothing_says_the_adapter_s_status(connected, status):
    manager, driver = connected
    driver.idle = status or EMPTY
    assert f"0x{status:X}" in manager._quiet_advice()


def test_a_frame_behind_the_state_of_the_bus_is_received(connected):
    manager, driver = connected
    driver.idle = HEAVY | EMPTY
    driver.queued.extend([(HEAVY, 0), (0, 0x123), (PASSIVE, 0), (0, 0x124)])
    deadline, got = time.monotonic() + 2, []
    while len(got) < 2 and time.monotonic() < deadline:
        got += manager._collector.drain()
        time.sleep(0.01)
    assert [f.can_id for f in got] == [0x123, 0x124]


def test_the_adapter_s_status_message_is_not_a_frame(connected):
    """Identifier 1, the status in four bytes: not a node on the bus."""
    manager, driver = connected
    status = basic.PCAN_MESSAGE_STATUS.value
    driver.queued.extend([(0, 1, status), (0, 1, status), (0, 0x123), (0, 1, status)])
    deadline, got = time.monotonic() + 2, []
    while time.monotonic() < deadline and (driver.queued or not got):
        got += manager._collector.drain()
        time.sleep(0.01)
    time.sleep(0.1)  # time for the last status message to arrive, if it were going to
    got += manager._collector.drain()
    assert [f.can_id for f in got] == [0x123]


def test_another_failure_is_still_reported(connected):
    manager, driver = connected
    driver.queued.append((0x40, 0))  # read too late: frames were lost
    deadline = time.monotonic() + 2
    while manager.notifier.exception is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert manager.notifier.exception is not None
