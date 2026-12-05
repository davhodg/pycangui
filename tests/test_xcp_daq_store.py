# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""DAQ lists stored in the slave: SET_REQUEST's STORE_DAQ with a session
configuration ID, taken up again on connecting, started where they were
stored without resume, and sent by the slave itself from power-up in resume
mode."""

from __future__ import annotations

import pytest
from test_xcp_daq_manager import samples, settle, stack, wait_until  # noqa: F401  (a fixture)

from pycangui.nodes import xcp_slave
from pycangui.xcp import daq
from pycangui.xcp.a2l import A2l
from pycangui.xcp.engine import XcpError
from pycangui.xcp.manager import STORED_KEY


def a_plan(event: int = 0) -> daq.Plan:
    processor = daq.Processor(dynamic=True, max_daq=4, timestamp_size=4)
    measured = [daq.Measured("a", 0x100, 2, event), daq.Measured("b", 0x200, 2, event, 0, 5)]
    return daq.plan(measured, processor, 8)


# --- the plan and its ID ----------------------------------------------------------------------
def test_a_plan_is_kept_as_plain_data_and_read_back_the_same():
    the_plan = a_plan()
    assert daq.plan_from_dict(daq.plan_to_dict(the_plan)) == the_plan


def test_the_configuration_id_is_the_plans_own_and_never_0():
    assert daq.config_id(a_plan()) == daq.config_id(a_plan())
    assert daq.config_id(a_plan()) != daq.config_id(a_plan(event=1))
    assert daq.config_id(daq.Plan([], [], True)) != 0


def test_the_slave_says_it_can_resume():
    answer = bytes([0xFF, daq.PROPERTY_RESUME, 1, 0, 1, 0, 0, 0])
    assert daq.parse_processor(answer, False).resume
    assert not daq.parse_processor(bytes(8), False).resume


def test_the_a2l_says_the_slave_can_resume():
    text = """
    /begin PROJECT p ""
    /begin MODULE m ""
    /begin IF_DATA XCP
      /begin DAQ DYNAMIC 2 1 0 OPTIMISATION_TYPE_DEFAULT ADDRESS_EXTENSION_FREE
          IDENTIFICATION_FIELD_TYPE_ABSOLUTE GRANULARITY_ODT_ENTRY_SIZE_DAQ_BYTE 7
          NO_OVERLOAD_INDICATION
          RESUME_SUPPORTED
      /end DAQ
    /end IF_DATA
    /end MODULE
    /end PROJECT
    """
    assert A2l.parse(text).daq_processor.resume


# --- against the demo slave -------------------------------------------------------------------
def measuring(manager, node):
    manager.set_rate("EngineSpeed", 0)
    manager.set_rate("CoolantTemp", 1)
    manager.set_polled("EngineSpeed", True)
    manager.set_polled("CoolantTemp", True)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    wait_until(lambda: manager.measured_by_daq("CoolantTemp"))


def stored(manager, node, ctx, resume: bool):
    measuring(manager, node)
    manager.store_daq(resume)
    wait_until(lambda: node.state.stored_daq is not None and ctx.settings.get(STORED_KEY))


def power_cycled(manager, node, before_connecting=lambda: None):
    """Disconnected, the ECU switched off and on, and connected again."""
    manager.disconnect_slave()
    wait_until(lambda: not manager.is_connected)
    xcp_slave.power_up(node)
    before_connecting()
    calls = []
    real = manager.engine.daq_start
    manager.engine.daq_start = lambda *a, **k: calls.append(a) or real(*a, **k)
    manager.connect_slave()
    wait_until(lambda: manager.is_connected and manager.events)
    return calls


def test_the_running_lists_are_stored_with_their_id(stack):  # noqa: F811
    manager, _hub, _bus, node, ctx = stack
    stored(manager, node, ctx, resume=False)
    kept = ctx.settings.get(STORED_KEY)
    assert node.state.stored_daq["id"] == kept["id"] != 0
    assert not node.state.stored_daq["resume"]
    numbers = {each["number"] for each in kept["plan"]["lists"]}
    assert set(node.state.stored_daq["lists"]) == numbers
    assert manager.engine.session().config_id == kept["id"]
    assert all(d["running"] for n, d in node.state.daq.items() if n in numbers), "still sent"


def test_stored_lists_are_started_as_they_are_on_connecting_again(stack):  # noqa: F811
    manager, hub, _bus, node, ctx = stack
    stored(manager, node, ctx, resume=False)
    numbers = set(node.state.stored_daq["lists"])

    def not_yet_sent():
        assert not any(node.state.daq[n]["running"] for n in numbers), "not until connected"

    calls = power_cycled(manager, node, not_yet_sent)
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    wait_until(lambda: all(node.state.daq[n]["running"] for n in numbers))
    before = samples(hub, "CoolantTemp")
    wait_until(lambda: samples(hub, "CoolantTemp") > before + 3)
    settle(0.5)
    assert calls == [], "nothing set up afresh"
    assert set(manager.polled) == {"EngineSpeed", "CoolantTemp"}


def test_lists_stored_to_resume_are_sent_from_power_up(stack):  # noqa: F811
    manager, hub, _bus, node, ctx = stack
    stored(manager, node, ctx, resume=True)
    assert manager.can_resume
    manager.disconnect_slave()
    wait_until(lambda: not manager.is_connected)
    xcp_slave.power_up(node)
    numbers = set(node.state.stored_daq["lists"])
    assert all(node.state.daq[n]["running"] for n in numbers), "before anything connects"
    assert node.state.resumed
    calls = []
    real = manager.engine.daq_start_stored
    manager.engine.daq_start_stored = lambda *a, **k: calls.append(k) or real(*a, **k)
    manager.connect_slave()
    wait_until(lambda: manager.measured_by_daq("EngineSpeed"))
    before = samples(hub, "EngineSpeed")
    wait_until(lambda: samples(hub, "EngineSpeed") > before + 10)
    assert calls == [{"start": False}], "left running as the slave started them"
    assert node.state.resumed


def test_lists_stored_by_another_configuration_are_not_taken_up(stack):  # noqa: F811
    manager, _hub, _bus, node, ctx = stack
    stored(manager, node, ctx, resume=False)
    kept = dict(ctx.settings.get(STORED_KEY))
    kept["id"] ^= 0x5555
    ctx.settings.set(STORED_KEY, kept)
    power_cycled(manager, node)
    settle(0.5)
    assert manager.polled == []
    assert not manager.measured_by_daq("EngineSpeed")


def test_the_stored_lists_are_cleared(stack):  # noqa: F811
    manager, _hub, _bus, node, ctx = stack
    stored(manager, node, ctx, resume=False)
    manager.clear_stored_daq()
    wait_until(lambda: node.state.stored_daq is None and not ctx.settings.get(STORED_KEY))
    assert manager.engine.session().config_id == 0


def test_nothing_running_is_not_stored(stack):  # noqa: F811
    manager, _hub, _bus, node, ctx = stack
    manager.store_daq(False)
    settle(0.3)
    assert node.state.stored_daq is None and not ctx.settings.get(STORED_KEY)


def test_the_demo_stores_only_selected_lists(stack):  # noqa: F811
    manager, *_ = stack
    with pytest.raises(XcpError):
        manager.engine.set_request(xcp_slave.REQUEST_STORE_DAQ_NO_RESUME, 5)


# --- the pane ---------------------------------------------------------------------------------
def test_the_pane_ticks_what_stored_lists_measure(stack):  # noqa: F811
    from PySide6.QtCore import Qt

    from pycangui.ui.xcp_view import ROLE_NAME, XcpView

    manager, _hub, _bus, node, ctx = stack
    view = XcpView(manager, ctx)
    view._show_daq_btn()
    assert not view.daq_btn.isHidden() and view.daq_btn.isEnabled()
    stored(manager, node, ctx, resume=True)
    view._daq_menu_shown()
    assert view.store_daq_action.isEnabled() and view.resume_daq_action.isEnabled()
    power_cycled(manager, node)
    wait_until(lambda: manager.measured_by_daq("CoolantTemp"))

    def ticked(name):
        row = next(r for r in view._rows() if r.data(0, ROLE_NAME) == name)
        return row.checkState(5) == Qt.Checked

    wait_until(lambda: ticked("EngineSpeed") and ticked("CoolantTemp"))
