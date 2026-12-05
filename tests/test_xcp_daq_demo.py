# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""DAQ lists against the demo slave on the virtual bus: set up, dynamic and
static, started, and its packets read back into the values in its memory,
with its timestamps."""

from __future__ import annotations

import struct
import time

import pytest
from PySide6.QtCore import QCoreApplication

from pycangui.core.bus import BusManager
from pycangui.nodes import xcp_slave
from pycangui.xcp import daq
from pycangui.xcp.daq import Decoder, Measured
from pycangui.xcp.engine import NativeCanEngine, XcpError


def wait_until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not pred():
        QCoreApplication.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.005)


@pytest.fixture
def slave(app, tmp_path, monkeypatch, demo_device):
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    bus = BusManager()
    bus.connect_bus("virtual", "vcan_xcp_daq", 500000, False)
    demo = demo_device(bus, kinds=["xcp_slave"])
    engine = NativeCanEngine(bus)
    engine.set_ids(xcp_slave.COMMAND_ID, xcp_slave.RESPONSE_ID, False)
    packets: list[tuple[bytes, float]] = []
    engine.on_daq = lambda data, at: packets.append((data, at))
    yield engine, demo["xcp_slave"], packets
    engine.close()
    bus.disconnect_bus()


def made_static(node) -> None:
    node.state.daq_dynamic = False
    xcp_slave._free_daq(node)


MEASURED = [
    Measured("EngineSpeed", xcp_slave.ENGINE_SPEED, 2, event=0),
    Measured("BatteryVoltage", xcp_slave.BATTERY_MV, 2, event=1),
    Measured("CoolantTemp", xcp_slave.COOLANT_C, 2, event=1),
]


def run(engine, packets):
    engine.connect()
    processor = engine.daq_processor()
    static = None if processor.dynamic else engine.daq_lists(processor)
    the_plan = daq.plan(MEASURED, processor, engine.info.max_dto, static_lists=static)
    assert not the_plan.refused
    first = engine.daq_start(the_plan, processor)
    decoder = Decoder(the_plan, processor, engine.info.big_endian, first_pids=first)
    wait_until(lambda: len(packets) > 30)
    return processor, the_plan, [s for p, _ in list(packets) if (s := decoder.decode(p))]


@pytest.mark.parametrize("dynamic", [True, False])
def test_the_slave_sends_its_measurements_on_their_events(slave, dynamic):
    engine, node, packets = slave
    if not dynamic:
        made_static(node)
    processor, _plan, samples = run(engine, packets)
    assert processor.dynamic == dynamic
    battery = [s.values["BatteryVoltage"] for s in samples if "BatteryVoltage" in s.values]
    assert battery and all(struct.unpack("<H", v)[0] == 1320 for v in battery)
    coolant = [s.values["CoolantTemp"] for s in samples if "CoolantTemp" in s.values]
    assert coolant and struct.unpack("<h", coolant[0])[0] == 90


def test_the_fast_event_comes_ten_times_as_often_as_the_slow(slave):
    engine, _node, packets = slave
    _processor, _plan, samples = run(engine, packets)
    wait_until(lambda: len(packets) > 120)
    fast = sum("EngineSpeed" in s.values for s in samples)
    slow = sum("BatteryVoltage" in s.values for s in samples)
    assert fast > 4 * slow


def test_its_timestamps_rise_in_microseconds(slave):
    engine, _node, packets = slave
    processor, _plan, samples = run(engine, packets)
    assert processor.timestamp_tick == pytest.approx(1e-6)
    times = [s.time for s in samples if "EngineSpeed" in s.values]
    assert times == sorted(times)
    assert times[-1] > times[0]


def test_stopping_stops_the_packets(slave):
    engine, _node, packets = slave
    run(engine, packets)
    engine.daq_stop()
    time.sleep(0.05)
    before = len(packets)
    time.sleep(0.15)
    assert len(packets) == before


def test_the_answers_still_come_while_lists_run(slave):
    """Packets on the answers' identifier must not stand in a command's way."""
    engine, _node, packets = slave
    run(engine, packets)
    assert struct.unpack("<H", engine.read(xcp_slave.BATTERY_MV, 2))[0] == 1320


def test_events_are_described_by_the_slave(slave):
    engine, _node, _packets = slave
    engine.connect()
    events = engine.daq_events(engine.daq_processor())
    assert [e.name for e in events] == ["10 ms", "100 ms"]
    assert [round(e.period, 3) for e in events] == [0.01, 0.1]


def test_a_static_list_tied_to_an_event_refuses_another(slave):
    engine, node, _packets = slave
    made_static(node)
    engine.connect()
    with pytest.raises(XcpError):
        # List 1 is the 100 ms event's.
        engine.command(daq.CMD_SET_DAQ_LIST_MODE, bytes([0, 1, 0, 0, 0, 1, 0]))


def test_a_dynamic_slave_refuses_an_entry_it_was_not_given(slave):
    engine, _node, _packets = slave
    engine.connect()
    engine.command(daq.CMD_FREE_DAQ)
    engine.command(daq.CMD_ALLOC_DAQ, bytes([0, 1, 0]))
    # List 1: list 0 is the slave's predefined one.
    engine.command(daq.CMD_ALLOC_ODT, bytes([0, 1, 0, 1]))
    engine.command(daq.CMD_ALLOC_ODT_ENTRY, bytes([0, 1, 0, 0, 1]))
    engine.command(daq.CMD_SET_DAQ_PTR, bytes([0, 1, 0, 0, 0]))
    engine.command(daq.CMD_WRITE_DAQ, bytes([0xFF, 2, 0]) + struct.pack("<I", 0x1000))
    with pytest.raises(XcpError):
        engine.command(daq.CMD_WRITE_DAQ, bytes([0xFF, 2, 0]) + struct.pack("<I", 0x1002))
