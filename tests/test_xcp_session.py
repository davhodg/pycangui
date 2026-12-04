# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The XCP session: what GET_STATUS says the slave lost cleared and set up
again, the calibration stored in the slave's non-volatile memory, and a
segment frozen so that storing keeps the page in use -- against the demo
slave's own code."""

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
from pycangui.ui.confirm import Confirmations
from pycangui.ui.xcp_pages import PagesTab
from pycangui.xcp import RESOURCE_CAL
from pycangui.xcp.manager import XcpManager

SEGMENT = slice(xcp_slave.SEGMENT_START, xcp_slave.SEGMENT_START + xcp_slave.SEGMENT_BYTES)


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
    bus.connect_bus("virtual", "vcan_xcp_session", 500000, False)
    node = demo_device(bus, kinds=["xcp_slave"])["xcp_slave"]
    manager.set_ids(xcp_slave.COMMAND_ID, xcp_slave.RESPONSE_ID, False)
    manager.load_a2l(str(resources.path("demo.a2l")))
    said: list[str] = []
    manager.result.connect(said.append)
    yield manager, node, said
    manager.shutdown()
    bus.disconnect_bus()


def connected(manager, node) -> None:
    manager.connect_slave()
    wait_until(lambda: manager.is_connected and manager.pages)
    node.state.unlocked |= RESOURCE_CAL


def daq_running(node) -> bool:
    return any(d["running"] for d in node.state.daq.values())


# --- what the slave lost ---------------------------------------------------------------------
def test_a_setup_lost_before_connecting_is_cleared_on_connecting(stack):
    manager, node, _said = stack
    node.state.lost = xcp_slave.SESSION_CAL_LOST | xcp_slave.SESSION_DAQ_LOST
    connected(manager, node)
    wait_until(lambda: node.state.lost == 0)


def test_an_ecu_that_changes_state_has_its_daq_lists_set_up_again(stack):
    manager, node, _said = stack
    connected(manager, node)
    manager.set_rate("EngineSpeed", 0)
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: daq_running(node) and manager.measured_by_daq("EngineSpeed"))
    xcp_slave.ecu_state_change(node)
    assert not daq_running(node)
    wait_until(lambda: daq_running(node))
    assert node.state.lost == 0, "the flags cleared before the lists were made again"


def test_a_slave_that_will_not_clear_the_flags_is_connected_all_the_same(stack, monkeypatch):
    manager, node, _said = stack
    node.state.lost = xcp_slave.SESSION_CAL_LOST
    monkeypatch.setattr(xcp_slave, "_request", lambda _node, _data: bytes([xcp_slave.ERROR, 0x20]))
    connected(manager, node)
    assert manager.is_connected


# --- storing ---------------------------------------------------------------------------------
def test_the_calibration_is_stored_once_the_slave_says_it_has(stack):
    manager, node, said = stack
    connected(manager, node)
    manager.write("IdleTarget", "900")
    wait_until(lambda: node.state.memory[SEGMENT] != node.state.stored)
    before = len(said)
    manager.store_calibration()
    wait_until(lambda: len(said) > before and node.state.store_due is None)
    assert node.state.stored == bytes(node.state.memory[SEGMENT])


def test_a_frozen_segment_stores_the_page_in_use_as_its_page_0(stack):
    manager, node, _said = stack
    connected(manager, node)
    manager.write("IdleTarget", "900")
    wait_until(lambda: node.state.memory[SEGMENT] != node.state.pages[xcp_slave.REFERENCE])
    reference = node.state.pages[xcp_slave.REFERENCE]
    assert all(page.frozen is False for page in manager.pages)
    manager.set_freeze(0, True)
    wait_until(lambda: all(page.frozen for page in manager.pages))
    manager.set_page(0, xcp_slave.REFERENCE, ecu=False)
    wait_until(lambda: manager.active.get(0) == (xcp_slave.WORKING, xcp_slave.REFERENCE))
    manager.store_calibration()
    wait_until(lambda: node.state.pages[xcp_slave.WORKING] == reference)
    assert node.state.stored == reference, "page 0, now the reference's, is what is stored"


# --- the tab ---------------------------------------------------------------------------------
def test_the_tab_freezes_the_selected_segment_and_stores(stack):
    manager, node, _said = stack
    confirm = Confirmations()
    confirm.ask = lambda *_args, **_kwargs: True
    tab = PagesTab(manager, confirm)
    assert not tab.store_btn.isEnabled()
    connected(manager, node)
    wait_until(lambda: tab.tree.topLevelItemCount() == 2)
    assert tab.store_btn.isEnabled()
    tab.tree.topLevelItem(0).setSelected(True)
    assert tab.freeze_btn.isEnabled() and not tab.freeze_btn.isChecked()
    tab.freeze_btn.click()
    wait_until(lambda: node.state.frozen)
    wait_until(lambda: tab.tree.topLevelItemCount() == 2 and manager.pages[0].frozen)
    tab.tree.topLevelItem(0).setSelected(True)
    assert tab.freeze_btn.isChecked()
    before = node.state.stored
    manager.write("IdleTarget", "900")
    wait_until(lambda: node.state.memory[SEGMENT] != before)
    tab.store()
    wait_until(lambda: node.state.stored != before)
    assert node.state.stored == bytes(node.state.memory[SEGMENT])


def test_a_store_not_confirmed_is_not_asked_for(stack):
    manager, node, _said = stack
    confirm = Confirmations()
    confirm.ask = lambda *_args, **_kwargs: False
    tab = PagesTab(manager, confirm)
    connected(manager, node)
    asked = []
    manager.store_calibration = lambda: asked.append(True)
    tab.store()
    assert not asked
