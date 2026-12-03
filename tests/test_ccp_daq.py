# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""DAQ lists over CCP: the slave's own lists, the A2L's RASTERs for events,
no timestamps, and START_STOP one by one where START_STOP_ALL is missing."""

from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QCoreApplication

from pycangui import resources
from pycangui.core.bus import BusManager
from pycangui.core.context import Context
from pycangui.core.hooks import Hooks
from pycangui.core.signals import SignalHub
from pycangui.xcp.a2l import A2l
from pycangui.xcp.manager import XcpManager


def wait_until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not pred():
        QCoreApplication.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.005)


def test_the_a2ls_qp_blobs_tie_lists_to_rasters():
    assert A2l.load(str(resources.path("demo.a2l"))).ccp_lists == {0: (1,), 1: (2,)}


def test_a_list_tied_to_a_raster_is_the_one_used_for_it(stack):
    manager, _hub, node = stack
    manager.set_rate("EngineSpeed", 2)
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: running(node))
    assert [n for n, d in node.state.daq.items() if d["running"]] == [1]


def test_the_a2ls_rasters_are_the_events():
    a2l = A2l.load(str(resources.path("demo.a2l")))
    assert [(e.channel, e.name, e.period) for e in a2l.ccp_events] == [
        (1, "10 ms", pytest.approx(0.01)),
        (2, "100 ms", pytest.approx(0.1)),
    ]


@pytest.fixture
def ccp(app, tmp_path, monkeypatch, demo_device):
    """A CCP slave on the bus and a manager for it, not yet connected."""
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    ctx = Context(log=print)
    hub = SignalHub()
    bus = BusManager()
    manager = XcpManager(bus, Hooks(ctx), hub, ctx)
    manager.set_component("ccp-builtin")
    bus.connect_bus("virtual", "vcan_ccp_daq", 500000, False)
    node = demo_device(bus, kinds=["ccp_slave"])["ccp_slave"]
    manager.set_ids(0x7B0, 0x7B1, False)
    manager.set_station(1)
    manager.load_a2l(str(resources.path("demo.a2l")))
    yield manager, hub, node
    manager.shutdown()
    bus.disconnect_bus()


@pytest.fixture
def stack(ccp):
    manager, _hub, _node = ccp
    manager.connect_slave()
    wait_until(lambda: manager.events)
    return ccp


def samples(hub, name: str) -> int:
    series = hub.get(f"XCP/{name}")
    return len(series.times) if series is not None else 0


def running(node) -> bool:
    return any(d["running"] for d in node.state.daq.values())


def test_the_events_are_the_rasters_and_the_fastest_is_the_default(stack):
    manager, *_ = stack
    assert [e.channel for e in manager.events] == [1, 2]
    assert manager.rate("EngineSpeed") == 1, "CCP's A2L ties no measurement to an event"


def test_a_ticked_measurement_is_sent_by_the_ecu(stack):
    manager, hub, _node = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    before = samples(hub, "EngineSpeed")
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    assert samples(hub, "EngineSpeed") - before > 15, "faster than polling's ten a second"


def test_two_events_take_two_lists_and_values_are_converted(stack):
    manager, hub, node = stack
    manager.set_polled("EngineSpeed", True)
    manager.set_rate("BatteryVoltage", 2)
    manager.set_polled("BatteryVoltage", True)
    wait_until(lambda: manager.measured_by_daq("BatteryVoltage"))
    assert manager.measured_by_daq("EngineSpeed")
    before = samples(hub, "BatteryVoltage")
    wait_until(lambda: samples(hub, "BatteryVoltage") > before)
    assert sum(d["running"] for d in node.state.daq.values()) == 2
    assert hub.get("XCP/BatteryVoltage").values[-1] == pytest.approx(13.2)


def test_times_are_when_the_values_arrived(stack):
    manager, hub, *_ = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: samples(hub, "EngineSpeed") > 10)
    times = list(hub.get("XCP/EngineSpeed").times)
    assert times == sorted(times)


def test_unticked_the_ecu_stops_sending(stack):
    manager, _hub, node = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: running(node))
    manager.set_polled("EngineSpeed", False)
    wait_until(lambda: not running(node))


def test_without_start_stop_all_each_list_is_started_and_stopped_by_itself(stack):
    manager, _hub, node = stack
    manager.engine._all = False  # as a slave that refused START_STOP_ALL leaves it
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: running(node))
    manager.set_polled("EngineSpeed", False)
    wait_until(lambda: not running(node))


def test_a_slave_without_daq_lists_is_polled(ccp):
    manager, hub, node = ccp
    node.state.daq = {}  # GET_DAQ_SIZE says there is no list 0
    manager.connect_slave()
    wait_until(lambda: manager.is_connected)
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: samples(hub, "EngineSpeed") > 2)
    assert manager.events == []
    assert not manager.measured_by_daq("EngineSpeed")


def test_a_prescaled_rate_is_sent_with_start_stop(stack):
    manager, _hub, node = stack
    manager.set_rate("EngineSpeed", 1, 2)
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: running(node))
    assert [d["prescaler"] for d in node.state.daq.values() if d["running"]] == [2]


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
    from pycangui.nodes import ccp_slave

    manager, _hub, node = stack
    _locked_daq(manager, node, ccp_slave, with_key=True)
    wait_until(lambda: manager.events)
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: running(node))
    assert node.state.unlocked & ccp_slave.RESOURCE_DAQ


def test_without_a_key_a_locked_daq_leaves_it_polled(stack):
    from pycangui.nodes import ccp_slave

    manager, hub, node = stack
    _locked_daq(manager, node, ccp_slave, with_key=False)
    manager.set_polled("EngineSpeed", True)
    before = samples(hub, "EngineSpeed")
    wait_until(lambda: samples(hub, "EngineSpeed") > before + 2)
    assert manager.events == []
    assert not running(node)


def test_max_refresh_is_how_often_the_ecu_changes_it():
    a2l = A2l.load(str(resources.path("demo.a2l")))
    assert a2l.parameters["CoolantTemp"].refresh == pytest.approx(0.1)
    assert a2l.parameters["EngineSpeed"].refresh is None
    odd = A2l.parse(
        '/begin MEASUREMENT A "" UBYTE NO_COMPU_METHOD 0 0 0 1 ECU_ADDRESS 1 MAX_REFRESH 998 1'
        " /end MEASUREMENT"
    )
    assert odd.parameters["A"].refresh is None, "998: when it changes, which is not a time"


def test_a_measurement_starts_on_the_rate_its_max_refresh_gives(stack):
    manager, *_ = stack
    assert (manager.rate("CoolantTemp"), manager.prescaler("CoolantTemp")) == (2, 1)


@pytest.mark.parametrize(
    ("refresh", "chosen"),
    [(0.05, (1, 5)), (0.3, (2, 5)), (5.0, (2, 10)), (0.001, (1, 1))],
    ids=["a prescaled rate", "the next slower", "slower than all", "faster than all"],
)
def test_max_refresh_picks_the_quickest_rate_not_faster_than_it(stack, refresh, chosen):
    manager, *_ = stack
    manager.a2l.find("EngineSpeed").refresh = refresh
    assert (manager.rate("EngineSpeed"), manager.prescaler("EngineSpeed")) == chosen


def test_a_rate_chosen_by_hand_wins_over_max_refresh(stack):
    manager, *_ = stack
    manager.set_rate("CoolantTemp", 1)
    assert manager.rate("CoolantTemp") == 1
