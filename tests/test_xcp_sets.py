# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Calibration sets against the demo XCP slave: every kind of characteristic
saved to a DCM file, compared with the ECU, and loaded back into it."""

from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QCoreApplication

from pycangui import resources
from pycangui.core.bus import BusManager
from pycangui.core.context import Context
from pycangui.core.hooks import Hooks
from pycangui.core.signals import SignalHub
from pycangui.nodes import xcp_slave
from pycangui.xcp import calset
from pycangui.xcp.calset import AXIS, CURVE, MAP, TEXT, VALUE
from pycangui.xcp.manager import XcpManager


def wait_until(pred, timeout=10.0):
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
    bus.connect_bus("virtual", "vcan_xcp_sets", 500000, False)
    node = demo_device(bus, kinds=["xcp_slave"])["xcp_slave"]
    manager.load_a2l(str(resources.path("demo.a2l")))
    manager.set_ids(0x7A0, 0x7A1, False)
    manager.connect_slave()
    wait_until(lambda: manager.is_connected)
    node.state.unlocked |= xcp_slave.RESOURCE_CAL  # as after Unlock CAL
    yield manager, node, tmp_path
    manager.shutdown()
    bus.disconnect_bus()


def run(manager, start) -> None:
    """Start a set job and wait for it to say it is done."""
    ended = []

    def end() -> None:
        ended.append(True)

    manager.set_finished.connect(end)
    start()
    wait_until(lambda: ended)
    manager.set_finished.disconnect(end)


def saved(manager, path, names=None) -> calset.CalSet:
    run(manager, lambda: manager.save_set(str(path), names))
    return calset.from_dcm(path.read_text(encoding="utf-8"))


def differences(manager, path) -> list[calset.Difference]:
    found = []
    manager.compared.connect(lambda d, _path: found.append(d))
    run(manager, lambda: manager.compare_set(str(path)))
    return found[-1]


def test_every_kind_of_characteristic_is_saved(stack):
    manager, _node, tmp = stack
    read = saved(manager, tmp / "all.dcm")
    kinds = {name: e.kind for name, e in read.entries.items()}
    assert kinds["SpeedLimit"] == VALUE
    assert kinds["IdleCurve"] == CURVE
    assert kinds["IgnitionMap"] == MAP
    assert kinds["SpeedAxis"] == AXIS
    assert kinds["PartNumber"] == TEXT
    ignition = read.entries["IgnitionMap"]
    assert ignition.axis_names[0] == "SpeedAxis"
    assert ignition.axes[0] == tuple(read.entries["SpeedAxis"].values)
    assert len(ignition.values) == len(ignition.axes[0]) * len(ignition.axes[1])
    assert "IgnitionCorrection" not in read.entries, "DCM has no block for a cuboid"
    trim = read.entries["IdleTrim"]
    assert trim.kind == CURVE and trim.axes[0] == (0, 1, 2, 3), "against its places"


def test_only_those_asked_for(stack):
    manager, _node, tmp = stack
    assert list(saved(manager, tmp / "two.dcm", ["SpeedLimit", "IdleCurve"]).entries) == [
        "SpeedLimit",
        "IdleCurve",
    ]


def test_a_set_just_saved_is_the_ecu(stack):
    manager, _node, tmp = stack
    saved(manager, tmp / "all.dcm")
    assert differences(manager, tmp / "all.dcm") == []


def test_compared_after_the_ecu_changed_it_says_which(stack):
    manager, _node, tmp = stack
    saved(manager, tmp / "all.dcm")
    manager.write("SpeedLimit", "5000")
    # Limits.speed is the same memory, in the demo's structure.
    assert {(d.name, d.what) for d in differences(manager, tmp / "all.dcm")} == {
        ("SpeedLimit", "values"),
        ("Limits.speed", "values"),
    }


def _edited(path, name, change) -> None:
    read = calset.from_dcm(path.read_text(encoding="utf-8"))
    change(read.entries[name])
    path.write_text(calset.to_dcm(read), encoding="utf-8")


def test_loading_a_set_writes_it_into_the_ecu(stack):
    manager, _node, tmp = stack
    path = tmp / "some.dcm"
    # Not the demo's Limits, which is the same memory as SpeedLimit: the set
    # would write SpeedLimit and then its old value back over it.
    saved(manager, path, ["SpeedLimit", "IdleCurve", "SpeedAxis", "IgnitionMap", "PartNumber"])
    _edited(path, "SpeedLimit", lambda e: setattr(e, "values", [4321]))
    _edited(path, "IdleCurve", lambda e: setattr(e, "values", [v + 10 for v in e.values]))
    # Its own axis, kept in its record, goes with it.
    _edited(path, "IdleCurve", lambda e: setattr(e, "axes", (tuple(x + 1 for x in e.axes[0]),)))
    _edited(path, "IgnitionMap", lambda e: setattr(e, "values", [1.5] * len(e.values)))
    _edited(path, "PartNumber", lambda e: setattr(e, "text", "NEW-PART"))
    assert {d.name for d in differences(manager, path)} == {
        "SpeedLimit",
        "IdleCurve",
        "IgnitionMap",
        "PartNumber",
    }
    run(manager, lambda: manager.load_set(str(path)))
    assert differences(manager, path) == []


def test_a_value_outside_the_limits_is_not_written_unless_meant(stack):
    manager, _node, tmp = stack
    path = tmp / "one.dcm"
    saved(manager, path, ["SpeedLimit", "IdleTarget"])
    _edited(path, "SpeedLimit", lambda e: setattr(e, "values", [9999]))
    _edited(path, "IdleTarget", lambda e: setattr(e, "values", [900]))
    run(manager, lambda: manager.load_set(str(path)))
    assert [d.name for d in differences(manager, path)] == ["SpeedLimit"], "the rest written"
    run(manager, lambda: manager.load_set(str(path), beyond_limits=True))
    assert differences(manager, path) == []


def test_a_curve_against_a_shared_axis_that_differs_is_not_written(stack):
    manager, _node, tmp = stack
    path = tmp / "map.dcm"
    saved(manager, path, ["IgnitionMap"])
    _edited(path, "IgnitionMap", lambda e: setattr(e, "axes", ((9, 9, 9, 9, 9), e.axes[1])))
    _edited(path, "IgnitionMap", lambda e: setattr(e, "values", [2.0] * len(e.values)))
    run(manager, lambda: manager.load_set(str(path)))
    assert {d.what for d in differences(manager, path)} == {"values"}, "values left as they were"


def test_names_the_a2l_does_not_have_are_left_out(stack):
    manager, _node, tmp = stack
    path = tmp / "other.dcm"
    path.write_text("FESTWERT Elsewhere\n   WERT 1\nEND\nFESTWERT SpeedLimit\n   WERT 3000\nEND\n")
    run(manager, lambda: manager.load_set(str(path)))
    assert differences(manager, path) == [], "SpeedLimit written, and Elsewhere not compared"


# --- the pane ------------------------------------------------------------------------------
def _view(manager):
    from pycangui.ui.xcp_view import XcpView

    return XcpView(manager, manager._ctx)


def test_the_pane_saves_what_the_list_shows(stack):
    manager, _node, tmp = stack
    view = _view(manager)
    view.search.setText("idle")
    view._apply_filter()
    path = tmp / "shown.dcm"
    run(manager, lambda: view.sets.save_set(str(path)))
    assert set(calset.from_dcm(path.read_text(encoding="utf-8")).entries) == {
        "IdleTarget",
        "IdleCurve",
        "IdleTrimPlace",
        "IdleTrim",
        "Limits.idle",
    }


def test_the_pane_shows_what_differs(stack):
    manager, _node, tmp = stack
    view = _view(manager)
    path = tmp / "all.dcm"
    saved(manager, path)
    _edited(path, "IdleTarget", lambda e: setattr(e, "values", [700]))
    run(manager, lambda: view.sets.compare_set(str(path)))
    wait_until(lambda: view.sets.compare_window is not None)
    table = view.sets.compare_window.table
    names = {table.item(row, 0).text() for row in range(table.rowCount())}
    assert names == {"IdleTarget"}


def test_the_pane_loads_a_set_when_told_to(stack):
    manager, _node, tmp = stack
    view = _view(manager)
    path = tmp / "one.dcm"
    path.write_text("FESTWERT IdleTarget\n   WERT 950\nEND\n")
    run(manager, lambda: view.sets.load_set(str(path), ask=False))
    assert differences(manager, path) == []


def test_without_a_connection_the_sets_cannot_be_used(stack):
    manager, *_ = stack
    view = _view(manager)
    assert view.sets.save.isEnabled()
    manager.disconnect_slave()
    wait_until(lambda: not view.sets.save.isEnabled())
    assert not view.sets.load.isEnabled() and not view.sets.compare.isEnabled()
