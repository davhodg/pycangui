# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The graph beside a curve's or a map's table: drawn from the values read,
a line for each point of a map's Y axis, and drawn again as they change."""

from __future__ import annotations

import math
import time

import pytest
from PySide6.QtCore import QCoreApplication

from pycangui import resources
from pycangui.core.bus import BusManager
from pycangui.core.context import Context
from pycangui.core.hooks import Hooks
from pycangui.core.signals import SignalHub
from pycangui.nodes import xcp_slave
from pycangui.ui.xcp_table import TableWindow
from pycangui.xcp.manager import XcpManager


def wait_until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not pred():
        QCoreApplication.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.005)


@pytest.fixture
def manager(app, tmp_path, monkeypatch, demo_device):
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    ctx = Context(log=print)
    bus = BusManager()
    manager = XcpManager(bus, Hooks(ctx), SignalHub(), ctx)
    bus.connect_bus("virtual", "vcan_xcp_table_graph", 500000, False)
    node = demo_device(bus, kinds=["xcp_slave"])["xcp_slave"]
    manager.load_a2l(str(resources.path("demo.a2l")))
    manager.set_ids(0x7A0, 0x7A1, False)
    manager.connect_slave()
    wait_until(lambda: manager.is_connected)
    node.state.unlocked |= xcp_slave.RESOURCE_CAL
    yield manager
    manager.shutdown()
    bus.disconnect_bus()


def opened(manager, name) -> TableWindow:
    window = TableWindow(manager, name, lambda _name, _text: True)
    manager.read(name)
    wait_until(lambda: window.lines and all(drawn(line) for line in window.lines))
    return window


def drawn(line) -> bool:
    _x, y = line.getData()
    return y is not None and len(y) > 0 and all(math.isfinite(v) for v in y)


def test_a_curve_is_drawn_against_its_axis(manager):
    window = opened(manager, "IdleCurve")
    assert len(window.lines) == 1
    x, y = window.lines[0].getData()
    curve = manager.a2l.find("IdleCurve")
    assert len(y) == curve.sizes[0]
    assert list(y) == [window._numbers[f"IdleCurve[{i}]"] for i in range(len(y))]
    assert list(x) == sorted(x), "against its axis points, which rise"


def test_a_map_is_a_line_for_each_point_of_its_y_axis(manager):
    window = opened(manager, "IgnitionMap")
    across, down = manager.a2l.find("IgnitionMap").sizes
    assert len(window.lines) == down
    x, y = window.lines[2].getData()
    assert len(x) == across
    assert list(y) == [window._numbers[f"IgnitionMap[{i}][2]"] for i in range(across)]
    assert list(x) == [window._numbers[f"SpeedAxis[{i}]"] for i in range(across)]


def test_a_shared_axis_is_its_points_in_order(manager):
    window = opened(manager, "SpeedAxis")
    x, y = window.lines[0].getData()
    assert list(x) == list(range(len(y)))


def test_a_value_written_is_drawn_again(manager):
    window = opened(manager, "IdleCurve")
    manager.write("IdleCurve[1]", "1234")
    manager.read("IdleCurve")
    wait_until(lambda: window.lines[0].getData()[1][1] == pytest.approx(1234))


def test_before_anything_is_read_there_is_nothing_drawn(manager):
    window = TableWindow(manager, "IgnitionMap", lambda _name, _text: True)
    assert not any(drawn(line) for line in window.lines)


def test_a_curve_normalised_by_another_is_drawn_against_its_places(manager):
    """The demo's IdleTrim is a CURVE_AXIS: it keeps no points, and is read
    and drawn against its places along the table, which IdleTrimPlace turns
    a coolant temperature into."""
    window = opened(manager, "IdleTrim")
    x, y = window.lines[0].getData()
    assert list(x) == [0, 1, 2, 3]
    assert list(y) == list(xcp_slave.IDLE_TRIMS)
    normalising = opened(manager, "IdleTrimPlace")
    _temps, places = normalising.lines[0].getData()
    assert list(places) == [p / 100 for p in xcp_slave.TRIM_PLACES]
