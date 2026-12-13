# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Measurements by DAQ, through the manager the XCP pane uses: on the event
the A2L gives them, polled where chosen or where they do not fit, stopped
when paused, and on pycangui's clock."""

from __future__ import annotations

import threading
import time

import pytest
from PySide6.QtCore import QCoreApplication

from pycangui import resources
from pycangui.core.bus import BusManager
from pycangui.core.context import Context
from pycangui.core.hooks import Hooks
from pycangui.core.signals import SignalHub
from pycangui.xcp.manager import XcpManager


def wait_until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not pred():
        QCoreApplication.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.005)


def settle(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture
def stack(app, tmp_path, monkeypatch, demo_device):
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    ctx = Context(log=print)
    hub = SignalHub()
    bus = BusManager()
    manager = XcpManager(bus, Hooks(ctx), hub, ctx)
    bus.connect_bus("virtual", "vcan_xcp_daq_manager", 500000, False)
    demo = demo_device(bus, kinds=["xcp_slave"])
    manager.load_a2l(str(resources.path("demo.a2l")))
    manager.set_ids(0x7A0, 0x7A1, False)
    manager.connect_slave()
    wait_until(lambda: manager.events)
    # The events are known before connecting has finished, and a test that sends a
    # command of its own must not do so while the worker is waiting for an answer.
    finished = threading.Event()
    manager._submit("connected", finished.set)
    wait_until(finished.is_set)
    yield manager, hub, bus, demo["xcp_slave"], ctx
    manager.shutdown()
    bus.disconnect_bus()


def samples(hub, name: str) -> int:
    series = hub.get(f"XCP/{name}")
    return len(series.times) if series is not None else 0


def test_the_events_are_the_a2ls(stack):
    manager, *_ = stack
    assert [e.name for e in manager.events] == ["10 ms", "100 ms"]


def test_each_measurement_starts_on_the_event_its_a2l_gives(stack):
    manager, *_ = stack
    assert manager.rate("EngineSpeed") == 0
    assert manager.rate("BatteryVoltage") == 1


def test_a_ticked_measurement_is_sent_by_the_ecu(stack):
    manager, hub, *_ = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    wait_until(lambda: samples(hub, "EngineSpeed") > 20)


def test_the_ecus_values_arrive_ten_times_as_fast_as_polling(stack):
    """Polling is every 100 ms; the 10 ms event is ten times that."""
    manager, hub, *_ = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    before = samples(hub, "EngineSpeed")
    settle(0.5)
    assert samples(hub, "EngineSpeed") - before > 15


def test_its_times_are_on_pycanguis_clock(stack):
    manager, hub, bus, *_ = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: samples(hub, "EngineSpeed") > 10)
    series = hub.get("XCP/EngineSpeed")
    assert abs(series.times[-1] - bus.now()) < 0.5
    assert list(series.times) == sorted(series.times)


def test_values_are_converted_as_the_a2l_says(stack):
    manager, hub, *_ = stack
    manager.set_polled("BatteryVoltage", True)
    wait_until(lambda: samples(hub, "BatteryVoltage") > 1)
    assert hub.get("XCP/BatteryVoltage").values[-1] == pytest.approx(13.2)


def test_the_rates_offered_are_each_event_and_every_so_many_times_it_happens(stack):
    manager, *_ = stack
    offered = [(event, every) for _label, event, every in manager.rates_for("EngineSpeed")]
    assert offered[0] == (0, 1), "the quickest first"
    assert (0, 5) in offered
    assert (1, 1) in offered
    assert (0, 10) not in offered, "the 100 ms event already gives that period"


def test_a_prescaled_rate_has_the_ecu_send_it_less_often(stack):
    manager, hub, _bus, node, _ctx = stack
    manager.set_rate("EngineSpeed", 0, 5)
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    assert [d["prescaler"] for d in node.state.daq.values() if d["running"]] == [5]
    before = samples(hub, "EngineSpeed")
    settle(0.5)
    assert 3 <= samples(hub, "EngineSpeed") - before <= 25, "about 20 a second, not 100"
    assert manager.prescaler("EngineSpeed") == 5


def test_chosen_polled_it_is_polled(stack):
    manager, hub, *_ = stack
    manager.set_rate("EngineSpeed", None)
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: samples(hub, "EngineSpeed") > 2)
    assert not manager.measured_by_daq("EngineSpeed")


def test_moving_it_to_polled_stops_the_ecu_sending_it(stack):
    manager, _hub, _bus, node, _ctx = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    manager.set_rate("EngineSpeed", None)
    wait_until(lambda: not manager.measured_by_daq("EngineSpeed"))
    wait_until(lambda: not any(d["running"] for d in node.state.daq.values()))


def test_the_choice_is_kept_for_next_time(stack):
    manager, _hub, _bus, _node, ctx = stack
    manager.set_rate("EngineSpeed", 1)
    assert XcpManager(BusManager(), Hooks(ctx), SignalHub(), ctx)._rates["EngineSpeed"] == 1


def test_unticked_the_ecu_stops_sending(stack):
    manager, _hub, _bus, node, _ctx = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: any(d["running"] for d in node.state.daq.values()))
    manager.set_polled("EngineSpeed", False)
    wait_until(lambda: not any(d["running"] for d in node.state.daq.values()))


def test_paused_the_ecu_stops_sending_and_starts_again_after(stack):
    manager, _hub, _bus, node, ctx = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: any(d["running"] for d in node.state.daq.values()))
    ctx.pause.set_by_hand(True)
    wait_until(lambda: not any(d["running"] for d in node.state.daq.values()))
    ctx.pause.set_by_hand(False)
    wait_until(lambda: any(d["running"] for d in node.state.daq.values()))


def test_on_a_static_slave_too(stack):
    manager, hub, _bus, node, _ctx = stack
    from pycangui.nodes import xcp_slave

    manager.disconnect_slave()
    wait_until(lambda: not manager.is_connected)
    node.state.daq_dynamic = False
    xcp_slave._free_daq(node)
    manager.connect_slave()
    wait_until(lambda: manager.events)
    manager.set_polled("EngineSpeed", True)
    manager.set_polled("BatteryVoltage", True)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    wait_until(lambda: samples(hub, "BatteryVoltage") > 1)
    assert manager.measured_by_daq("BatteryVoltage")


def test_disconnecting_forgets_the_events(stack):
    manager, *_ = stack
    manager.disconnect_slave()
    wait_until(lambda: not manager.is_connected)
    assert manager.events == []
    assert manager.rate("EngineSpeed") is None


# --- the pane's Rate column ---------------------------------------------------------------
def _row(view, name):
    from pycangui.ui.xcp_view import ROLE_NAME

    return next(r for r in view._rows() if r.data(0, ROLE_NAME) == name)


def test_the_rate_column_shows_with_daq_and_goes_without(stack):
    from pycangui.ui.xcp_view import RATE_COLUMN, XcpView

    manager, *_ = stack
    view = XcpView(manager, manager._ctx)
    view._on_events(manager.events)
    assert not view.tree.isColumnHidden(RATE_COLUMN)
    assert _row(view, "EngineSpeed").text(RATE_COLUMN) == manager.events[0].shown
    manager.disconnect_slave()
    wait_until(lambda: view.tree.isColumnHidden(RATE_COLUMN))


def test_picking_a_rate_from_the_menu_sets_it(stack, monkeypatch):
    from PySide6.QtWidgets import QMenu

    from pycangui.ui import xcp_view
    from pycangui.ui.xcp_view import POLLED, RATE_COLUMN, XcpView

    class PicksPolled(QMenu):
        def exec(self, *_args):
            return next(a for a in self.actions() if a.data()[0] is None)

    manager, *_ = stack
    view = XcpView(manager, manager._ctx)
    view._on_events(manager.events)
    monkeypatch.setattr(xcp_view, "QMenu", PicksPolled)
    row = _row(view, "EngineSpeed")
    view._on_clicked(row, RATE_COLUMN)
    assert manager.rate("EngineSpeed") is None
    assert row.text(RATE_COLUMN) == POLLED


def test_a_transfer_stops_the_lists_and_they_start_again_after(stack, tmp_path):
    from pycangui.xcp.a2l import Area

    manager, _hub, _bus, node, _ctx = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    seen = []
    manager.transferred.connect(lambda _done: seen.append(running(node)))
    manager.upload(str(tmp_path / "read.hex"), [Area("a", 0x1000, 0x10)])
    wait_until(lambda: seen)
    assert seen == [False], "not running while the transfer ran"
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    wait_until(lambda: running(node))


def running(node) -> bool:
    return any(d["running"] for d in node.state.daq.values())


KEY_HOOK = "def compute_key(resource, seed, *, ctx):\n    return bytes(b ^ 0xFF for b in seed)\n"


def _locked_daq(manager, node, module, with_key: bool) -> None:
    """Reconnect to the slave with DAQ protected, with or without a key hook."""
    from pycangui.core import workspaces

    manager.disconnect_slave()
    wait_until(lambda: not manager.is_connected)
    node.state.protected |= module.RESOURCE_DAQ
    node.state.unlocked = 0
    if with_key:
        (workspaces.hooks_dir() / "xcp.py").write_text(KEY_HOOK)
        manager._hooks.reload()
    manager.connect_slave()
    wait_until(lambda: manager.is_connected)


def test_a_slave_that_locks_daq_is_unlocked_with_the_key_hook(stack):
    from pycangui.nodes import xcp_slave

    manager, _hub, _bus, node, _ctx = stack
    _locked_daq(manager, node, xcp_slave, with_key=True)
    wait_until(lambda: manager.events)
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    assert node.state.unlocked & xcp_slave.RESOURCE_DAQ


def test_without_a_key_a_locked_daq_leaves_it_polled(stack):
    from pycangui.nodes import xcp_slave

    manager, hub, _bus, node, _ctx = stack
    _locked_daq(manager, node, xcp_slave, with_key=False)
    manager.set_polled("EngineSpeed", True)
    before = samples(hub, "EngineSpeed")
    wait_until(lambda: samples(hub, "EngineSpeed") > before + 2)
    assert manager.events == []
    assert not manager.measured_by_daq("EngineSpeed")
