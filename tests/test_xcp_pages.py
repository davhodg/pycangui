# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Calibration pages, over XCP and CCP, against the demo slaves' own code;
and CCP's DNLOAD_6 and PROGRAM_6, with a slave that has them and one that
does not."""

from __future__ import annotations

import queue
import struct
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, Qt
from test_xcp_slaves import FakeSlave, engine_for

from pycangui import resources
from pycangui.ccp import RESOURCE_CAL as CCP_CAL
from pycangui.ccp import RESOURCE_PGM as CCP_PGM
from pycangui.ccp.engine import CanCcpEngine, CcpError
from pycangui.core.bus import BusManager
from pycangui.core.context import Context
from pycangui.core.hooks import Hooks
from pycangui.core.signals import SignalHub
from pycangui.nodes import ccp_slave, xcp_slave
from pycangui.ui.confirm import Confirmations
from pycangui.ui.xcp_pages import COL_ECU, COL_XCP, PagesTab
from pycangui.xcp import RESOURCE_CAL
from pycangui.xcp.a2l import A2l
from pycangui.xcp.engine import DEFAULT_TIMEOUTS, NativeCanEngine, UnsupportedError, XcpError
from pycangui.xcp.manager import XcpManager

DEMO = A2l.load(str(resources.path("demo.a2l")))
ERR_WRITE_PROTECTED = 0x23
DNLOAD, DNLOAD_6, PROGRAM, PROGRAM_6 = 0x03, 0x23, 0x18, 0x22


class Direct:
    """A bus that hands each command straight to a demo slave's handler and
    its answers straight back, so a test runs the slave's own code."""

    def __init__(self, module, engine) -> None:
        self.module, self.engine = module, engine
        self.node = SimpleNamespace(state=SimpleNamespace())
        module.start(self.node, ctx=None)
        self.sent: list[bytes] = []

    def send(self, can_id, data, extended=False) -> None:
        self.sent.append(bytes(data))
        answer = self.module._handle(self.node, bytes(data))
        for packet in answer if isinstance(answer, list) else [answer] if answer else []:
            self.engine._responses.put(bytes(packet))

    def commands(self, *codes) -> list[bytes]:
        return [frame for frame in self.sent if frame[0] in codes]


def xcp_engine() -> tuple[NativeCanEngine, Direct]:
    engine = NativeCanEngine.__new__(NativeCanEngine)
    engine._responses = queue.Queue()
    engine._bus = bus = Direct(xcp_slave, engine)
    engine.cmd_id, engine.res_id, engine.extended = 0x7A0, 0x7A1, False
    engine.info, engine._max_cto_pgm, engine._pgm_block = None, 8, (False, 0, 0)
    engine.timeouts = {**DEFAULT_TIMEOUTS, "T1": 0.05, "T7": 0.01}
    engine.known_pages = tuple(DEMO.pages["XCP"])
    engine.connect()
    bus.node.state.unlocked = RESOURCE_CAL
    return engine, bus


def ccp_engine(known=True) -> tuple[CanCcpEngine, Direct]:
    engine = CanCcpEngine.__new__(CanCcpEngine)
    engine._responses = queue.Queue()
    engine._bus = bus = Direct(ccp_slave, engine)
    engine.cmd_id, engine.res_id, engine.extended = 0x7B0, 0x7B1, False
    engine.station, engine._counter, engine.info, engine._six = 1, 0, None, {}
    engine.known_pages = tuple(DEMO.pages["CCP"]) if known else ()
    engine.connect()
    bus.node.state.unlocked = CCP_CAL | CCP_PGM
    return engine, bus


# --- the A2L ---------------------------------------------------------------------------------
def test_the_a2l_gives_each_protocols_pages():
    xcp = DEMO.pages["XCP"]
    assert [(p.segment, p.number, p.writable) for p in xcp] == [(0, 0, True), (0, 1, False)]
    assert xcp[0].address == xcp_slave.SEGMENT_START
    ccp = DEMO.pages["CCP"]
    assert [(p.number, p.address, p.writable) for p in ccp] == [
        (1, ccp_slave.WORKING_PAGE, True),
        (2, ccp_slave.REFERENCE_PAGE, False),
    ]


# --- XCP -------------------------------------------------------------------------------------
def speed_limit(engine, big_endian=False) -> int:
    return struct.unpack(">H" if big_endian else "<H", engine.read(xcp_slave.SPEED_LIMIT, 2))[0]


def test_xcp_asks_the_slave_for_its_pages():
    engine, _bus = xcp_engine()
    pages = engine.pages()
    assert [(p.segment, p.number, p.writable) for p in pages] == [(0, 0, True), (0, 1, False)]
    assert {(p.address, p.size) for p in pages} == {
        (xcp_slave.SEGMENT_START, xcp_slave.SEGMENT_BYTES)
    }
    assert engine.get_page(0) == (0, 0)


def test_xcp_switches_the_master_to_the_reference_page_and_back():
    engine, _bus = xcp_engine()
    engine.write(xcp_slave.SPEED_LIMIT, struct.pack("<H", 4000))
    engine.set_page(0, 1, ecu=False)
    assert engine.get_page(0) == (0, 1), "the ECU stays on the working page"
    assert speed_limit(engine) == 6500, "the reference page has what shipped"
    with pytest.raises(XcpError) as refused:
        engine.write(xcp_slave.SPEED_LIMIT, struct.pack("<H", 1))
    assert refused.value.code == ERR_WRITE_PROTECTED
    engine.set_page(0, 0)
    assert speed_limit(engine) == 4000, "what was written stayed on its page"


def test_xcp_switches_the_ecu_alone_and_every_segment():
    engine, _bus = xcp_engine()
    engine.set_page(0, 1, xcp=False)
    assert engine.get_page(0) == (1, 0)
    engine.set_page(0, 1, every=True)
    assert engine.get_page(0) == (1, 1)


def test_xcp_copies_the_reference_over_the_working_page():
    engine, _bus = xcp_engine()
    engine.write(xcp_slave.SPEED_LIMIT, struct.pack("<H", 4000))
    engine.copy_page(0, 1, 0)
    assert speed_limit(engine) == 6500
    with pytest.raises(XcpError):
        engine.copy_page(0, 0, 1)  # the reference may not be written


def test_a_slave_without_page_commands_has_the_a2ls_pages_or_none():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    engine.known_pages = ()
    with pytest.raises(UnsupportedError):
        engine.pages()
    engine.known_pages = tuple(DEMO.pages["XCP"])
    assert engine.pages() == list(DEMO.pages["XCP"])


# --- CCP -------------------------------------------------------------------------------------
def test_ccp_pages_come_from_the_a2l_alone():
    engine, _bus = ccp_engine(known=False)
    with pytest.raises(UnsupportedError):
        engine.pages()
    engine, _bus = ccp_engine()
    assert [p.number for p in engine.pages()] == [1, 2]
    assert engine.get_page() == (1, 1), "one active page, the ECU's and the master's"


def test_ccp_selects_a_page_and_moves_one_over_another():
    engine, bus = ccp_engine()
    engine.write(ccp_slave.SPEED_LIMIT, struct.pack(">H", 4000))
    engine.set_page(0, 2)
    assert engine.get_page() == (2, 2)
    assert bus.node.state.active == ccp_slave.REFERENCE_PAGE
    engine.set_page(0, 1)
    engine.copy_page(0, 2, 1)
    assert engine.read(ccp_slave.SPEED_LIMIT, 2) == struct.pack(">H", 6500)
    with pytest.raises(CcpError):
        engine.copy_page(0, 1, 2)  # the reference page is read-only


def test_a_page_the_a2l_does_not_list_is_said_to_be_none_of_them():
    engine, bus = ccp_engine()
    bus.node.state.active = 0x2800
    assert engine.get_page() == (None, None)


# --- CCP's six-byte writes -------------------------------------------------------------------
def test_dnload_6_writes_six_bytes_a_frame_and_dnload_the_rest():
    engine, bus = ccp_engine()
    data = bytes(range(1, 21))
    engine.write(0x2600, data)
    assert bytes(bus.node.state.memory[0x2600:0x2614]) == data
    assert len(bus.commands(DNLOAD_6)) == 3
    assert [frame[2] for frame in bus.commands(DNLOAD)] == [2], "the last two with a size"


def test_a_slave_without_dnload_6_is_written_in_fives_and_asked_once():
    engine, bus = ccp_engine()
    real = ccp_slave._handle

    def without(node, data):
        if data[0] in (DNLOAD_6, PROGRAM_6):
            return ccp_slave._answer(0x30, data[1])  # unknown command
        return real(node, data)

    bus.module = SimpleNamespace(_handle=without)
    data = bytes(range(1, 31))
    engine.write(0x2600, data)
    engine.write(0x2700, data)
    assert bytes(bus.node.state.memory[0x2600:0x261E]) == data
    assert bytes(bus.node.state.memory[0x2700:0x271E]) == data
    assert len(bus.commands(DNLOAD_6)) == 1, "refused once, not asked again"
    assert len(bus.commands(DNLOAD)) == 12


def test_program_6_flashes_six_bytes_a_frame():
    engine, bus = ccp_engine()
    image = bytes(range(40))
    engine.program_clear(0x4000, 0x100)
    engine.program(0x4000, image)
    assert bytes(bus.node.state.memory[0x4000:0x4028]) == image
    assert len(bus.commands(PROGRAM_6)) == 6
    assert len(bus.commands(PROGRAM)) == 1


# --- the pane --------------------------------------------------------------------------------
def wait_until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not pred():
        QCoreApplication.processEvents()
        if time.monotonic() > deadline and not pred():
            raise AssertionError("timed out")
        time.sleep(0.005)


@pytest.fixture
def stack(app, tmp_path, monkeypatch, demo_device):
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    ctx = Context(log=print)
    bus = BusManager()
    manager = XcpManager(bus, Hooks(ctx), SignalHub(), ctx)
    bus.connect_bus("virtual", "vcan_pages", 500000, False)
    demo_device(bus, kinds=["xcp_slave"])
    manager.set_ids(xcp_slave.COMMAND_ID, xcp_slave.RESPONSE_ID, False)
    manager.load_a2l(str(resources.path("demo.a2l")))
    yield manager
    manager.shutdown()
    bus.disconnect_bus()


def test_connecting_reads_the_pages_and_the_tab_switches_them(stack):
    manager = stack
    tab = PagesTab(manager, Confirmations())
    manager.connect_slave()
    wait_until(lambda: tab.tree.topLevelItemCount() == 2)
    rows = [tab.tree.topLevelItem(i) for i in range(2)]
    assert [row.checkState(COL_ECU) for row in rows] == [Qt.Checked, Qt.Unchecked]
    assert [row.checkState(COL_XCP) for row in rows] == [Qt.Checked, Qt.Unchecked]
    rows[1].setSelected(True)
    assert tab.use_btn.isEnabled()
    assert tab.copy_targets() == [manager.pages[0]], "only the working page may be copied over"
    tab._xcp()
    wait_until(lambda: manager.active == {0: (0, 1)})
    wait_until(lambda: tab.tree.topLevelItem(1).checkState(COL_XCP) == Qt.Checked)
    assert tab.tree.topLevelItem(1).checkState(COL_ECU) == Qt.Unchecked


def test_disconnecting_forgets_the_pages(stack):
    manager = stack
    seen = []
    manager.paged.connect(lambda pages, active: seen.append((pages, active)))
    manager.connect_slave()
    wait_until(lambda: manager.active)
    manager.disconnect_slave()
    wait_until(lambda: seen and seen[-1] == ([], {}))
    assert not manager.pages
