# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Slaves that are not the demo's: long seeds, word-addressed memory, padded
frames, GET_STATUS and the A2L's EPK."""

from __future__ import annotations

import queue
import struct
import zlib
from types import SimpleNamespace

import can
import pytest

from pycangui.xcp import RESOURCE_CAL, RESOURCE_PGM, daq
from pycangui.xcp.a2l import A2l
from pycangui.xcp.engine import DEFAULT_TIMEOUTS, AnswerTap, NativeCanEngine, XcpError

SEED = bytes(range(0x10, 0x1A))  # ten bytes: more than one frame holds
KEY = bytes(b ^ 0xFF for b in SEED)


class FakeSlave:
    """An XCP slave behind a fake bus: answers what the engine sends."""

    def __init__(self, granularity: int = 1) -> None:
        self.granularity = granularity
        self.memory = bytearray(0x1000)
        self.mta = 0
        self.locked = RESOURCE_CAL | RESOURCE_PGM
        self.sent: list[bytes] = []
        #: Each frame's identifier, and whether it went as CAN FD and switched rate.
        self.frames: list[tuple[int, bool, bool]] = []
        self._seed_at = 0
        self._key = bytearray()
        self._asked = 0
        #: Commands whose next answer goes missing, and those answered busy once.
        self.lose: list[int] = []
        self.busy: list[int] = []
        #: The error a busy command is answered with.
        self.busy_code = 0x10
        #: Packets sent just before a command's answer, by the command.
        self.before: dict[int, list[bytes]] = {}
        #: GET_STATUS's session status byte.
        self.session = 0
        #: Commands answered ERR_CMD_UNKNOWN, as a slave without them would.
        self.unknown: set[int] = set()
        #: What GET_DAQ_ID answers each list is sent on, or None without it.
        self.daq_id: int | None = None

    def undo(self) -> None:
        """Put back what the last command did, for a slave that said it was busy."""
        self.memory[:] = self._before
        self.mta = self._mta_before

    def answer(self, data: bytes) -> bytes:
        g = self.granularity
        command = data[0]
        self._before, self._mta_before = bytearray(self.memory), self.mta
        if command in self.unknown:
            return bytes([0xFE, 0x20])
        if command == 0xF2 and data[1] == 0xFE and self.daq_id is not None:  # GET_DAQ_ID
            return bytes([0xFF, 1, 0, 0]) + struct.pack("<I", self.daq_id)
        if command == 0xFC:  # SYNCH: answered with ERR_CMD_SYNCH, which means it worked
            return bytes([0xFE, 0x00])
        if command == 0xFA:  # GET_ID: the A2L's name, uploaded from the MTA
            self.mta = 0xF00
            self.memory[0xF00:0xF07] = b"fake.a2"
            self.memory[0xF07] = ord("l")
            return bytes([0xFF, 0, 0, 0]) + struct.pack("<I", 8)
        if command == 0xFF:  # CONNECT
            basic = {1: 0, 2: 1, 4: 2}[g] << 1
            return bytes([0xFF, RESOURCE_CAL | RESOURCE_PGM, basic, 8, 8, 0, 1, 1])
        if command == 0xFD:  # GET_STATUS
            return bytes([0xFF, self.session, self.locked, 0, 0x34, 0x12])
        if command == 0xF9:  # SET_REQUEST: storing never finishes
            self.session |= data[1] & 0x01
            return bytes([0xFF])
        if command == 0xF8:  # GET_SEED
            if data[1] == 0:
                self._seed_at, self._asked = 0, data[2]
            left = len(SEED) - self._seed_at
            piece = SEED[self._seed_at : self._seed_at + 6]
            self._seed_at += len(piece)
            return bytes([0xFF, left, *piece])
        if command == 0xF7:  # UNLOCK
            left = data[1]
            piece = data[2 : 2 + min(left, 6)]
            self._key += piece
            if left > len(piece):
                return bytes([0xFF, self.locked])
            if bytes(self._key) == KEY:
                self.locked &= ~self._asked
            self._key = bytearray()
            return bytes([0xFF, self.locked])
        if command == 0xF6:  # SET_MTA
            self.mta = struct.unpack("<I", data[4:8])[0]
            return bytes([0xFF])
        if command in (0xF4, 0xF5):  # SHORT_UPLOAD, UPLOAD
            if command == 0xF4:
                self.mta = struct.unpack("<I", data[4:8])[0]
            count = data[1] * g
            chunk = bytes(self.memory[self.mta : self.mta + count])
            self.mta += count
            return bytes([0xFF]) + bytes(g - 1) + chunk
        if command == 0xF0:  # DOWNLOAD
            count = data[1] * g
            at = 2 + (-2 % g)
            self.memory[self.mta : self.mta + count] = data[at : at + count]
            self.mta += count
            return bytes([0xFF])
        if command == 0xF3:  # BUILD_CHECKSUM
            count = struct.unpack("<I", data[4:8])[0] * g
            crc = zlib.crc32(bytes(self.memory[self.mta : self.mta + count]))
            return bytes([0xFF, 0x09, 0, 0]) + struct.pack("<I", crc)
        if 0xD3 <= command <= 0xE3:  # the DAQ commands: taken, first PID 0
            return bytes([0xFF, 0])
        return bytes([0xFE, 0x20])


class FakeBus:
    def __init__(self, slave: FakeSlave, engine: NativeCanEngine) -> None:
        self.slave = slave
        self.engine = engine

    def send(self, can_id, data, extended=False, fd=False, brs=False) -> None:
        self.slave.sent.append(bytes(data))
        self.slave.frames.append((can_id, fd, brs))
        answer = self.slave.answer(bytes(data))
        for packet in self.slave.before.pop(data[0], []):
            self.deliver(packet)
        if data[0] in self.slave.lose:
            self.slave.lose.remove(data[0])  # done, and its answer lost on the way
            return
        if data[0] in self.slave.busy:
            self.slave.busy.remove(data[0])
            self.deliver(bytes([0xFE, self.slave.busy_code]))  # and nothing done
            self.slave.undo()
            return
        self.deliver(answer)

    def deliver(self, data: bytes, can_id: int | None = None) -> None:
        """A packet from the slave, as the bus reader hands it over: on the
        response's identifier, or on ``can_id``."""
        engine = self.engine
        tap = SimpleNamespace(_engine=engine, _bus=SimpleNamespace(now=lambda: 0.0))
        message = can.Message(
            arbitration_id=engine.res_id if can_id is None else can_id,
            data=data,
            is_extended_id=engine.extended,
            is_rx=True,
        )
        AnswerTap.on_message_received(tap, message)


def engine_for(slave: FakeSlave) -> NativeCanEngine:
    engine = NativeCanEngine.__new__(NativeCanEngine)
    engine._responses = queue.Queue()
    engine._bus = FakeBus(slave, engine)
    engine.cmd_id, engine.res_id, engine.extended = 0x7A0, 0x7A1, False
    engine.info = None
    engine._max_cto_pgm = 8
    engine.timeouts = {**DEFAULT_TIMEOUTS, "T1": 0.05, "T7": 0.01}
    engine.said = []
    engine.on_recover = engine.said.append
    engine.on_daq = None
    engine._events_said = {}
    return engine


def test_a_seed_and_key_longer_than_a_frame_go_in_pieces():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    assert engine.get_seed(RESOURCE_CAL) == SEED
    engine.unlock(KEY)
    unlocks = [frame for frame in slave.sent if frame[0] == 0xF7]
    assert len(unlocks) == 2, "ten bytes do not fit one frame"
    assert [frame[1] for frame in unlocks] == [10, 4], "each says how much is left"
    assert not slave.locked & RESOURCE_CAL
    assert engine.info.protection == RESOURCE_PGM, "what UNLOCK says is still locked"


def test_get_status_says_what_is_locked_on_connecting():
    slave = FakeSlave()
    slave.locked = RESOURCE_PGM
    info = engine_for(slave).connect()
    assert info.protection == RESOURCE_PGM


@pytest.mark.parametrize("granularity", [1, 2, 4])
def test_word_and_dword_addressed_slaves_are_read_and_written(granularity):
    slave = FakeSlave(granularity)
    engine = engine_for(slave)
    assert engine.connect().granularity == granularity
    data = bytes(range(1, 25))
    engine.write(0x100, data)
    assert bytes(slave.memory[0x100 : 0x100 + 24]) == data
    assert engine.read(0x100, 24) == data
    assert engine.read(0x104, 4) == data[4:8], "a short read, in one answer"
    for frame in slave.sent:
        if frame[0] == 0xF0:
            assert len(frame) <= 8
    _kind, value, _width = engine.checksum(0x100, 24)
    assert value == zlib.crc32(data)


def test_a_write_that_is_not_whole_elements_is_refused():
    engine = engine_for(FakeSlave(2))
    engine.connect()
    with pytest.raises(ValueError):
        engine.write(0x100, b"\x01")


def test_max_dlc_required_pads_every_command_to_eight_bytes():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    assert len(slave.sent[0]) == 2, "short without it"
    engine.pad = True
    slave.sent.clear()
    engine.connect()
    engine.read(0x100, 2)
    assert slave.sent and all(len(frame) == 8 for frame in slave.sent)


A2L_WITH_EPK = """
/begin PROJECT p ""
/begin MODULE m ""
/begin MOD_PAR "x"
    EPK "build 42"
    ADDR_EPK 0x0F00
/end MOD_PAR
/begin IF_DATA XCP
    /begin XCP_ON_CAN 0x0100
        CAN_ID_MASTER 0x7A0
        CAN_ID_SLAVE 0x7A1
        MAX_DLC_REQUIRED
    /end XCP_ON_CAN
/end IF_DATA
/end MODULE
/end PROJECT
"""


def test_the_a2l_gives_its_epk_and_whether_frames_are_padded():
    a2l = A2l.parse(A2L_WITH_EPK)
    assert (a2l.epk, a2l.epk_address) == ("build 42", 0x0F00)
    assert a2l.xcp_on_can.padded


def test_the_epk_is_compared_on_connecting(app, tmp_path, monkeypatch):
    from pycangui.core.context import Context
    from pycangui.xcp.manager import XcpManager

    warned = []
    ctx = Context(log=print)
    monkeypatch.setattr(ctx, "warn", warned.append)
    slave = FakeSlave()
    slave.memory[0x0F00:0x0F08] = b"build 42"
    path = tmp_path / "epk.a2l"
    path.write_text(A2L_WITH_EPK, encoding="utf-8")

    manager = XcpManager.__new__(XcpManager)
    manager._ctx = ctx
    manager.a2l = A2l.load(str(path))
    manager.engine = engine_for(slave)
    manager.engine.connect()
    manager._apply_padding()
    assert manager.engine.pad, "MAX_DLC_REQUIRED"
    assert manager._check_epk() and warned == []

    slave.memory[0x0F00:0x0F08] = b"build 41"
    manager._check_epk()
    assert len(warned) == 1, "a different build is warned about"


# --- recovering ------------------------------------------------------------------------------
def test_a_lost_answer_is_followed_by_synch_and_the_command_again():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.memory[0x100:0x104] = b"abcd"
    slave.lose.append(0xF4)  # SHORT_UPLOAD
    assert engine.read(0x100, 4) == b"abcd"
    assert [frame[0] for frame in slave.sent[-3:]] == [0xF4, 0xFC, 0xF4], "again, after SYNCH"
    assert len(engine.said) == 1, "and the log says so"


def test_an_upload_whose_answer_is_lost_does_not_skip_bytes():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.memory[0x100:0x120] = bytes(range(32))
    slave.lose.append(0xF5)  # the first UPLOAD's answer: the slave has moved its MTA on
    assert engine.read(0x100, 32) == bytes(range(32))
    sent = [frame[0] for frame in slave.sent]
    assert sent[sent.index(0xFC) + 1] == 0xF6, "the MTA put back before the UPLOAD again"


def test_a_write_whose_answer_is_lost_is_written_once_where_it_belongs():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.lose.append(0xF0)  # DOWNLOAD
    engine.write(0x200, bytes(range(1, 15)))
    assert bytes(slave.memory[0x200:0x20E]) == bytes(range(1, 15))
    assert slave.memory[0x20E] == 0, "nothing written beyond it"


def test_a_slave_with_no_answer_at_all_is_given_up_on():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.lose.extend([0xF4] * 3)
    with pytest.raises(TimeoutError):
        engine.read(0x100, 4)
    assert len(engine.said) == 2, "sent again twice, as the standard says, and then given up"


def test_a_busy_slave_is_asked_again():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.busy.append(0xF0)
    engine.write(0x300, b"xy")
    assert bytes(slave.memory[0x300:0x302]) == b"xy"


def test_a_slave_that_cannot_reach_it_just_now_is_asked_again():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.busy.append(0xF0)
    slave.busy_code = 0x33  # ERR_RESOURCE_TEMPORARY_NOT_ACCESSIBLE
    engine.write(0x300, b"xy")
    assert bytes(slave.memory[0x300:0x302]) == b"xy"


def test_an_event_in_the_middle_of_a_command_is_not_its_answer():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.memory[0x100:0x104] = b"abcd"
    slave.before[0xF4] = [bytes([0xFD, 0x06]), bytes([0xFC, 0x01]) + b"hi\x00"]
    assert engine.read(0x100, 4) == b"abcd"
    assert len(engine.said) == 2, "the event and the text are both reported"


def test_an_event_said_over_and_over_is_reported_once_a_second():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.before[0xF4] = [bytes([0xFD, 0x06])] * 5  # EV_DAQ_OVERLOAD, each cycle
    engine.read(0x100, 4)
    assert len(engine.said) == 1


def test_an_event_between_commands_is_not_taken_for_the_next_answer():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    engine._bus.deliver(bytes([0xFD, 0x07]))  # EV_SESSION_TERMINATED, unasked
    assert engine._responses.empty()


def test_a_pending_event_still_reaches_the_command_it_is_about():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.memory[0x100:0x104] = b"abcd"
    slave.before[0xF4] = [bytes([0xFD, 0x05])]  # EV_CMD_PENDING
    assert engine.read(0x100, 4) == b"abcd"
    assert not engine.said


@pytest.mark.parametrize("granularity", [1, 2, 4])
def test_write_daq_counts_an_entrys_size_in_elements(granularity):
    slave = FakeSlave(granularity)
    engine = engine_for(slave)
    engine.connect()
    processor = daq.Processor(dynamic=True, max_daq=4, granularity=granularity)
    the_plan = daq.plan([daq.Measured("a", 0x100, 4, 0)], processor, 8)
    engine.daq_start(the_plan, processor)
    writes = [frame for frame in slave.sent if frame[0] == daq.CMD_WRITE_DAQ]
    assert [frame[2] for frame in writes] == [4 // granularity]


def test_get_status_is_read_whole():
    slave = FakeSlave()
    slave.session = 0x12
    engine = engine_for(slave)
    engine.connect()
    assert engine.info.session == 0x12
    session = engine.session()
    assert (session.flags, session.protection, session.config_id) == (0x12, slave.locked, 0x1234)


def test_a_store_the_slave_never_finishes_is_given_up_on():
    engine = engine_for(FakeSlave())
    engine.connect()
    with pytest.raises(TimeoutError):
        engine.store_calibration(wait=0.1)


def test_the_seed_is_not_sent_again_but_starts_over():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.lose.append(0xF8)
    with pytest.raises(TimeoutError):
        engine.get_seed(RESOURCE_CAL)


# --- GET_ID and PROTOCOL_LAYER ------------------------------------------------------------------
def test_get_id_uploads_the_a2ls_name():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    assert engine.get_id() == "fake.a2l"


def test_the_a2l_gives_the_timeouts():
    a2l = A2l.parse(
        """
        /begin MODULE m ""
        /begin IF_DATA XCP
          /begin PROTOCOL_LAYER 0x0104 25 2000 3000 4000 5000 60 7 8 8
            BYTE_ORDER_MSB_LAST ADDRESS_GRANULARITY_BYTE
          /end PROTOCOL_LAYER
        /end IF_DATA
        /end MODULE
        """
    )
    assert a2l.timeouts["T1"] == pytest.approx(0.025)
    assert a2l.timeouts["T4"] == pytest.approx(4.0) and a2l.timeouts["T7"] == pytest.approx(0.007)


# --- DAQ from the A2L, and on identifiers of its own ---------------------------------------------
A2L_PROCESSOR = daq.Processor(
    dynamic=True, max_daq=4, max_events=2, timestamp_size=2, timestamp_tick=1e-5
)


def test_a_slave_without_daq_processor_info_has_the_a2ls():
    slave = FakeSlave()
    slave.unknown = {daq.CMD_GET_DAQ_PROCESSOR_INFO}
    engine = engine_for(slave)
    engine.connect()
    with pytest.raises(XcpError):
        engine.daq_processor()
    engine.known_processor = A2L_PROCESSOR
    processor = engine.daq_processor()
    assert (processor.max_daq, processor.timestamp_size) == (4, 2)


def test_a_slave_without_resolution_info_has_the_a2ls_timestamps():
    slave = FakeSlave()
    slave.unknown = {daq.CMD_GET_DAQ_RESOLUTION_INFO}
    # DAQ_PROPERTIES: dynamic, timestamps; MAX_DAQ 3, MAX_EVENT 1, MIN_DAQ 0, DAQ_KEY_BYTE 0
    answers = {daq.CMD_GET_DAQ_PROCESSOR_INFO: bytes([0xFF, 0x11, 3, 0, 1, 0, 0, 0])}
    real = slave.answer
    slave.answer = lambda data: answers.get(data[0]) or real(data)
    engine = engine_for(slave)
    engine.connect()
    engine.known_processor = A2L_PROCESSOR
    processor = engine.daq_processor()
    assert processor.max_daq == 3, "the slave's own word, where it gives one"
    assert processor.timestamp_size == 2
    assert processor.timestamp_tick == pytest.approx(1e-5)


def test_a_slave_without_daq_list_info_has_the_a2ls_lists():
    slave = FakeSlave()
    slave.unknown = {daq.CMD_GET_DAQ_LIST_INFO}
    engine = engine_for(slave)
    engine.connect()
    lists = (daq.StaticList(0, 2, 4, predefined=True), daq.StaticList(1, 5, 7, fixed_event=1))
    engine.known_lists = lists
    assert engine.daq_lists(daq.Processor(dynamic=False, max_daq=2)) == list(lists)


def started(engine) -> None:
    processor = daq.Processor(dynamic=True, max_daq=4)
    the_plan = daq.plan([daq.Measured("a", 0x100, 2, 0)], processor, 8)
    engine.daq_start(the_plan, processor)


def test_packets_on_the_identifier_get_daq_id_names_are_dtos():
    slave = FakeSlave()
    slave.daq_id = 0x7C0
    engine = engine_for(slave)
    engine.connect()
    started(engine)
    assert (0x7C0, False) in engine.daq_ids
    got = []
    engine.on_daq = lambda data, at: got.append(data)
    engine._bus.deliver(bytes([0, 1, 2]), can_id=0x7C0)
    engine._bus.deliver(bytes([0, 1, 2]), can_id=0x7C2)
    assert got == [bytes([0, 1, 2])], "on the list's identifier, and on no other"


def test_a_slave_without_get_daq_id_is_asked_once_and_the_a2ls_ids_heard():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.known_daq_ids = ((0x7C1, False),)
    engine.connect()
    started(engine)
    started(engine)
    asked = [frame for frame in slave.sent if frame[0] == 0xF2]
    assert len(asked) == 1
    assert engine.daq_ids == {(0x7C1, False)}
