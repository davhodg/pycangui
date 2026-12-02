# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The engine's DAQ commands, against a fake slave: a dynamic slave's lists
made, a static slave's filled in, started together, and its packets kept out
of the answers the commands wait for."""

from __future__ import annotations

import struct

import can
from test_xcp_slaves import FakeSlave, engine_for

from pycangui.xcp import daq
from pycangui.xcp.daq import Measured
from pycangui.xcp.engine import AnswerTap


class DaqSlave(FakeSlave):
    """A fake slave with DAQ, dynamic or static, that keeps what it is told."""

    def __init__(self, dynamic=True, lists=2, timestamp=True) -> None:
        super().__init__()
        self.dynamic = dynamic
        self.max_daq = lists
        self.timestamp = timestamp
        #: list -> its ODTs, each a list of (size, extension, address).
        self.lists: dict[int, list[list[tuple[int, int, int]]]] = {}
        self.pointer = (0, 0)
        self.modes: dict[int, tuple[int, int]] = {}  # list -> (mode, event)
        self.selected: list[int] = []
        self.running = False
        self.order: list[int] = []  # the DAQ commands, as they came

    def answer(self, data: bytes) -> bytes:
        command = data[0]
        if 0xD3 <= command <= 0xE3:
            self.order.append(command)
        word = lambda at: struct.unpack_from("<H", data, at)[0]  # noqa: E731
        if command == daq.CMD_GET_DAQ_PROCESSOR_INFO:
            properties = (0x01 if self.dynamic else 0) | (0x10 if self.timestamp else 0)
            return bytes([0xFF, properties]) + struct.pack("<HH", self.max_daq, 2) + bytes([0, 0])
        if command == daq.CMD_GET_DAQ_RESOLUTION_INFO:
            # 4-byte timestamps in microseconds, one a tick.
            return bytes([0xFF, 1, 7, 1, 7, 0x34]) + struct.pack("<H", 1)
        if command == daq.CMD_GET_DAQ_LIST_INFO:
            number = word(2)
            fixed = 0x02 if number == 1 else 0
            return bytes([0xFF, fixed, 3, 7]) + struct.pack("<H", 1)
        if command == daq.CMD_GET_DAQ_EVENT_INFO:
            channel = word(2)
            name = [b"10ms", b"100ms"][channel]
            self.memory[0x800 : 0x800 + len(name)] = name
            self.mta = 0x800
            return bytes([0xFF, 0x04, 1, len(name), [10, 100][channel], 6, 0])
        if command == daq.CMD_FREE_DAQ:
            self.lists.clear()
            return bytes([0xFF])
        if command == daq.CMD_ALLOC_DAQ:
            for number in range(word(2)):
                self.lists[number] = []
            return bytes([0xFF])
        if command == daq.CMD_ALLOC_ODT:
            self.lists[word(2)] = [[] for _ in range(data[4])]
            return bytes([0xFF])
        if command == daq.CMD_ALLOC_ODT_ENTRY:
            return bytes([0xFF])
        if command == daq.CMD_CLEAR_DAQ_LIST:
            self.lists[word(2)] = [[] for _ in range(3)]
            return bytes([0xFF])
        if command == daq.CMD_SET_DAQ_PTR:
            self.pointer = (word(2), data[4])
            return bytes([0xFF])
        if command == daq.CMD_WRITE_DAQ:
            number, odt = self.pointer
            self.lists[number][odt].append((data[2], data[3], struct.unpack_from("<I", data, 4)[0]))
            return bytes([0xFF])
        if command == daq.CMD_SET_DAQ_LIST_MODE:
            self.modes[word(2)] = (data[1], word(4))
            return bytes([0xFF])
        if command == daq.CMD_START_STOP_DAQ_LIST:
            self.selected.append(word(2))
            return bytes([0xFF, 0x10 * (len(self.selected))])  # FIRST_PID
        if command == daq.CMD_START_STOP_SYNCH:
            self.running = data[1] == daq.SYNCH_START_SELECTED
            return bytes([0xFF])
        return super().answer(data)


def started(slave: DaqSlave, measured: list[Measured]):
    engine = engine_for(slave)
    engine.connect()
    processor = engine.daq_processor()
    static = None if processor.dynamic else engine.daq_lists(processor)
    the_plan = daq.plan(measured, processor, 8, static_lists=static)
    return engine, processor, the_plan, engine.daq_start(the_plan, processor)


def test_the_processor_and_its_timestamps_are_asked_for():
    engine = engine_for(DaqSlave())
    engine.connect()
    processor = engine.daq_processor()
    assert processor.dynamic
    assert processor.timestamp_size == 4
    assert processor.timestamp_tick == 1e-6


def test_a_dynamic_slaves_lists_are_made_in_the_order_the_standard_says():
    slave = DaqSlave()
    measured = [Measured("a", 0x100, 4, 0), Measured("b", 0x200, 4, 0), Measured("c", 0x300, 2, 1)]
    started(slave, measured)
    order = slave.order
    assert order.index(daq.CMD_FREE_DAQ) < order.index(daq.CMD_ALLOC_DAQ), "freed first"
    allocs = [
        c for c in order if c in (daq.CMD_ALLOC_DAQ, daq.CMD_ALLOC_ODT, daq.CMD_ALLOC_ODT_ENTRY)
    ]
    last_odt = max(i for i, c in enumerate(allocs) if c == daq.CMD_ALLOC_ODT)
    first_entry = min(i for i, c in enumerate(allocs) if c == daq.CMD_ALLOC_ODT_ENTRY)
    assert allocs[0] == daq.CMD_ALLOC_DAQ
    assert last_odt < first_entry, "every ALLOC_ODT before any ALLOC_ODT_ENTRY"


def test_the_entries_written_are_the_measurements_addresses():
    slave = DaqSlave()
    started(slave, [Measured("a", 0x100, 2, 0), Measured("b", 0x200, 1, 0)])
    assert slave.lists[0] == [[(2, 0, 0x100), (1, 0, 0x200)]]


def test_each_list_is_set_to_its_event_with_timestamps_and_all_start_together():
    slave = DaqSlave()
    _engine, _processor, _plan, first = started(
        slave, [Measured("a", 0x100, 2, 0), Measured("b", 0x200, 2, 1)]
    )
    assert slave.modes == {0: (daq.MODE_TIMESTAMP, 0), 1: (daq.MODE_TIMESTAMP, 1)}
    assert slave.selected == [0, 1]
    assert slave.running
    assert first == {0: 0x10, 1: 0x20}, "each list's first PID, for the decoder"


def test_a_static_slaves_lists_are_cleared_and_filled_not_made():
    slave = DaqSlave(dynamic=False, lists=2)
    started(slave, [Measured("a", 0x100, 2, 1), Measured("b", 0x200, 2, 0)])
    assert daq.CMD_FREE_DAQ not in slave.order
    assert daq.CMD_ALLOC_DAQ not in slave.order
    assert daq.CMD_CLEAR_DAQ_LIST in slave.order
    # List 1 is fixed to event 1; event 0 takes the free list 0.
    assert slave.modes[1][1] == 1
    assert slave.modes[0][1] == 0


def test_stopping_stops_every_list():
    slave = DaqSlave()
    engine, *_ = started(slave, [Measured("a", 0x100, 2, 0)])
    engine.daq_stop()
    assert not slave.running


def test_events_are_read_with_their_names_and_periods():
    engine = engine_for(DaqSlave())
    engine.connect()
    events = engine.daq_events(engine.daq_processor())
    assert [(e.name, round(e.period, 3)) for e in events] == [("10ms", 0.01), ("100ms", 0.1)]


def test_a_slave_without_event_info_has_no_events_to_say():
    class Quiet(DaqSlave):
        def answer(self, data):
            if data[0] == daq.CMD_GET_DAQ_EVENT_INFO:
                return bytes([0xFE, 0x20])  # ERR_CMD_UNKNOWN
            return super().answer(data)

    engine = engine_for(Quiet())
    engine.connect()
    assert engine.daq_events(engine.daq_processor()) == []


# --- the packets ------------------------------------------------------------------------------
class TapBus:
    """Just enough of the bus for a tap: listeners, and a clock."""

    def __init__(self) -> None:
        self.listeners = []
        self.connected = self.disconnected = _Signal()

    def add_listener(self, listener) -> None:
        self.listeners.append(listener)

    def remove_listener(self, listener) -> None:
        if listener in self.listeners:
            self.listeners.remove(listener)

    def now(self) -> float:
        return 12.5


class _Signal:
    def connect(self, _slot):
        return None


def test_daq_packets_go_to_on_daq_and_never_among_the_answers(monkeypatch):
    monkeypatch.setattr("pycangui.xcp.engine.QObject.disconnect", lambda *_a: None)
    engine = engine_for(DaqSlave())
    got = []
    engine.on_daq = lambda data, at: got.append((data, at))
    tap = AnswerTap(TapBus(), engine)

    def frame(data: bytes) -> can.Message:
        return can.Message(arbitration_id=0x7A1, data=data, is_extended_id=False, is_rx=True)

    tap.on_message_received(frame(bytes([0x10, 1, 2, 3])))
    tap.on_message_received(frame(bytes([0xFF, 0])))
    assert got == [(bytes([0x10, 1, 2, 3]), 12.5)]
    assert engine._responses.get_nowait() == bytes([0xFF, 0]), "only the answer is queued"
    assert engine._responses.empty()
    tap.close()


def test_with_nobody_listening_daq_packets_are_dropped_not_queued(monkeypatch):
    monkeypatch.setattr("pycangui.xcp.engine.QObject.disconnect", lambda *_a: None)
    engine = engine_for(DaqSlave())
    engine.on_daq = None
    tap = AnswerTap(TapBus(), engine)
    tap.on_message_received(
        can.Message(arbitration_id=0x7A1, data=bytes([0x00, 9]), is_extended_id=False, is_rx=True)
    )
    assert engine._responses.empty()
    tap.close()
