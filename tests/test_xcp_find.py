# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Finding XCP slaves with GET_SLAVE_ID, a session the slave ends itself, a
checksum split where the slave sums less at once, and lost DAQ cycles told
-- against the demo slave's own code where there is one."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication

from pycangui import resources
from pycangui.core.bus import BusManager
from pycangui.core.context import Context
from pycangui.core.hooks import Hooks
from pycangui.core.signals import SignalHub
from pycangui.nodes import xcp_slave
from pycangui.xcp import ERR_OUT_OF_RANGE
from pycangui.xcp.engine import FoundSlave, XcpError
from pycangui.xcp.manager import XcpManager


def wait_until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not pred():
        QCoreApplication.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.005)


@pytest.fixture
def stack(app, tmp_path, monkeypatch, demo_device):
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    ctx = Context(log=print)
    bus = BusManager()
    manager = XcpManager(bus, Hooks(ctx), SignalHub(), ctx)
    bus.connect_bus("virtual", "vcan_xcp_find", 500000, False)
    node = demo_device(bus, kinds=["xcp_slave"])["xcp_slave"]
    manager.set_ids(xcp_slave.COMMAND_ID, xcp_slave.RESPONSE_ID, False)
    manager.load_a2l(str(resources.path("demo.a2l")))
    yield manager, node
    manager.shutdown()
    bus.disconnect_bus()


def test_the_demo_slave_is_found_on_the_broadcast_identifier(stack):
    manager, _node = stack
    found = []
    manager.slaves_found.connect(found.append)
    manager.find_slaves(xcp_slave.BROADCAST_ID, False)
    wait_until(lambda: found)
    assert found[0] == [FoundSlave(xcp_slave.COMMAND_ID, xcp_slave.RESPONSE_ID, False)]


def test_nothing_is_found_on_an_identifier_no_slave_listens_on(stack):
    manager, _node = stack
    found = []
    manager.slaves_found.connect(found.append)
    manager.find_slaves(0x123, False)
    wait_until(lambda: found)
    assert found[0] == []


def test_find_in_the_pane_puts_the_slave_found_in_the_boxes(stack, monkeypatch):
    from pycangui.ui import xcp_view
    from pycangui.ui.xcp_view import XcpView

    manager, _node = stack
    view = XcpView(manager, manager._ctx)
    view.cmd_id.setText("0x111")
    monkeypatch.setattr(
        xcp_view.QInputDialog,
        "getText",
        lambda *a, **k: (f"0x{xcp_slave.BROADCAST_ID:X}", True),
    )
    view._find()
    wait_until(lambda: view._id_of(view.cmd_id.text()) == xcp_slave.COMMAND_ID)
    assert view._id_of(view.res_id.text()) == xcp_slave.RESPONSE_ID
    assert not view.from_a2l.isChecked()


def test_a_session_the_slave_ends_leaves_pycangui_disconnected(stack):
    manager, node = stack
    manager.connect_slave()
    wait_until(lambda: manager.is_connected)
    xcp_slave.end_session(node)
    wait_until(lambda: not manager.is_connected)


# --- BUILD_CHECKSUM in blocks the slave takes ---------------------------------------------------
class Summing:
    """A slave's BUILD_CHECKSUM summing no more than ``most`` bytes at once,
    and saying so when asked more."""

    def __init__(self, most: int) -> None:
        self.most = most
        self.asked: list[tuple[int, int]] = []

    def __call__(self, address, size, **_space):
        self.asked.append((address, size))
        if size > self.most:
            exc = XcpError(ERR_OUT_OF_RANGE)
            exc.max_block = self.most
            raise exc
        return 0x09, address ^ size, 4


def test_a_checksum_too_big_for_the_slave_is_asked_again_in_smaller_blocks(stack, monkeypatch):
    manager, _node = stack
    engine = Summing(0x40)
    monkeypatch.setattr(manager.engine, "checksum", engine)
    blocks = [(a, part) for a, part, _found in manager._summed(0x1000, 0x100, {})]
    assert blocks == [(0x1000 + n * 0x40, 0x40) for n in range(4)]
    assert engine.asked[0] == (0x1000, 0x100), "the whole asked first"
    engine.asked.clear()
    list(manager._summed(0x2000, 0x80, {}))
    assert engine.asked == [(0x2000, 0x40), (0x2040, 0x40)], "and remembered"


def test_a_slave_refusing_a_block_no_smaller_is_an_error(stack, monkeypatch):
    manager, _node = stack
    monkeypatch.setattr(manager.engine, "checksum", Summing(0))
    with pytest.raises(XcpError):
        list(manager._summed(0x1000, 0x100, {}))


# --- lost DAQ cycles ----------------------------------------------------------------------------
def test_lost_daq_cycles_are_told_no_more_than_once_a_second(stack, monkeypatch):
    manager, _node = stack
    told = []
    manager.result.connect(told.append)
    manager._decoder = decoder = SimpleNamespace(overloads=0, decode=lambda data: None)
    for count in (1, 2, 3):
        decoder.overloads = count
        manager._on_daq(b"\x00", 0.0)
    assert len(told) == 1
    clock = time.monotonic() + 2.0
    monkeypatch.setattr("pycangui.xcp.manager.time.monotonic", lambda: clock)
    decoder.overloads = 4
    manager._on_daq(b"\x00", 0.0)
    assert len(told) == 2
    manager._on_daq(b"\x00", 0.0)
    assert len(told) == 2, "nothing new, nothing told"
