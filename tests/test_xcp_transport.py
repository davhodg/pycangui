# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""XCP on CAN beyond the classic frame: CAN FD lengths, GET_SLAVE_ID on the
broadcast identifier, GET_VERSION, GET_ID's compressed answer and a checksum
over more than the slave sums at once."""

from __future__ import annotations

import struct

import pytest
from test_xcp_slaves import FakeSlave, engine_for

from pycangui.xcp import ERR_OUT_OF_RANGE
from pycangui.xcp.a2l import A2l
from pycangui.xcp.engine import FD_LENGTHS, FoundSlave, XcpError


class TransportSlave(FakeSlave):
    def __init__(self) -> None:
        super().__init__()
        #: GET_VERSION's answer, or None for a slave without it.
        self.version: bytes | None = bytes([1, 5, 1, 5])
        #: The most BUILD_CHECKSUM sums at once, or None for no limit.
        self.max_block: int | None = None
        #: GET_ID's mode byte.
        self.id_mode = 0
        #: CONNECT's MAX_CTO: more than eight on CAN FD.
        self.max_cto = 8

    def answer(self, data: bytes) -> bytes:
        if data[0] == 0xFF:  # CONNECT
            return bytes([0xFF, 0x05, 0, self.max_cto, 8, 0, 1, 1])
        if data[0] == 0xC0 and data[1] == 0x00:  # GET_VERSION
            if self.version is None:
                return bytes([0xFE, 0x20])
            return bytes([0xFF, 0]) + self.version
        if data[0] == 0xF3 and self.max_block is not None:  # BUILD_CHECKSUM
            if struct.unpack("<I", data[4:8])[0] > self.max_block:
                return bytes([0xFE, ERR_OUT_OF_RANGE, 1, 0]) + struct.pack("<I", self.max_block)
        if data[0] == 0xFA and self.id_mode:  # GET_ID
            return bytes([0xFF, self.id_mode, 0, 0]) + struct.pack("<I", 8)
        return super().answer(data)


def connected(slave: FakeSlave | None = None):
    slave = slave or TransportSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.sent.clear()
    slave.frames.clear()
    return slave, engine


# --- CAN FD -----------------------------------------------------------------------------------
def test_on_can_fd_every_frame_goes_as_fd_at_a_length_fd_has():
    slave = TransportSlave()
    slave.max_cto = 64
    engine = engine_for(slave)
    engine.fd, engine.max_dlc, engine.brs = True, 64, True
    engine.connect()
    engine.write(0x100, bytes(range(9)))
    assert bytes(slave.memory[0x100:0x109]) == bytes(range(9)), "in one DOWNLOAD"
    assert len([frame for frame in slave.sent if frame[0] == 0xF0]) == 1
    assert slave.frames and all(fd and brs for _, fd, brs in slave.frames)
    assert all(len(frame) in FD_LENGTHS for frame in slave.sent)
    assert any(len(frame) == 12 for frame in slave.sent), "eleven bytes go as twelve"


def test_on_can_fd_padding_fills_to_the_slaves_max_dlc():
    slave = TransportSlave()
    engine = engine_for(slave)
    engine.fd, engine.max_dlc, engine.pad = True, 32, True
    engine.connect()
    engine.read(0x100, 2)
    assert slave.sent and all(len(frame) == 32 for frame in slave.sent)


def test_the_a2l_says_can_fd_and_how_the_slave_is_found():
    a2l = A2l.parse(
        '/begin PROJECT p ""\n/begin MODULE m ""\n/begin IF_DATA XCP\n'
        "  /begin XCP_ON_CAN 0x0105\n"
        "    CAN_ID_BROADCAST 0x100\n    CAN_ID_MASTER 0x7A0\n    CAN_ID_MASTER_INCREMENTAL\n"
        "    CAN_ID_SLAVE 0x7A1\n"
        "    /begin CAN_FD MAX_DLC 48 CAN_FD_DATA_TRANSFER_BAUDRATE 2000000 MAX_DLC_REQUIRED\n"
        "    /end CAN_FD\n"
        "  /end XCP_ON_CAN\n/end IF_DATA\n/end MODULE\n/end PROJECT"
    )
    ids = a2l.xcp_on_can
    assert ids.fd and ids.max_dlc == 48 and ids.data_bitrate == 2000000 and ids.padded
    assert ids.broadcast_id == 0x100 and ids.incremental


def test_bit_30_of_an_identifier_says_can_fd_without_a_can_fd_block():
    a2l = A2l.parse(
        '/begin PROJECT p ""\n/begin MODULE m ""\n/begin IF_DATA XCP\n'
        "  /begin XCP_ON_CAN 0x0105\n    CAN_ID_MASTER 0x400007A0\n    CAN_ID_SLAVE 0x400007A1\n"
        "  /end XCP_ON_CAN\n/end IF_DATA\n/end MODULE\n/end PROJECT"
    )
    ids = a2l.xcp_on_can
    assert ids.fd and ids.max_dlc == 64 and not ids.incremental and ids.broadcast_id is None


# --- GET_SLAVE_ID ------------------------------------------------------------------------------
def test_get_slave_id_goes_on_the_broadcast_identifier_and_takes_every_answer(monkeypatch):
    slave, engine = connected()
    monkeypatch.setattr("pycangui.xcp.engine.SLAVE_WAIT", 0.0)
    answers = [(0x7A1, 0x7A0), (0x6B1, 0x6B0), (0x7A1, 0x7A0)]

    def answer(can_id, data, extended=False, fd=False, brs=False):
        slave.frames.append((can_id, fd, brs))
        slave.sent.append(bytes(data))
        engine._bus.deliver(b"\xff", can_id=0x123)  # no answer to it
        for response, command in answers:
            engine._bus.deliver(b"\xffXCP" + struct.pack("<I", command), can_id=response)

    monkeypatch.setattr(engine._bus, "send", answer)
    found = engine.find_slaves(0x100, False)
    assert slave.frames[0][0] == 0x100 and slave.sent[0][:5] == b"\xf2\xffXCP"
    assert found == [FoundSlave(0x7A0, 0x7A1, False), FoundSlave(0x6B0, 0x6B1, False)]
    assert engine._found is None, "answers after it are not taken"


# --- GET_VERSION, GET_ID ----------------------------------------------------------------------
def test_get_version_gives_the_protocol_and_transport_versions():
    _, engine = connected()
    assert engine.get_version() == (1, 5, 1, 5)


def test_a_slave_without_get_version_gives_none():
    slave = TransportSlave()
    slave.version = None
    _, engine = connected(slave)
    assert engine.get_version() is None


def test_a_compressed_get_id_is_not_read():
    slave = TransportSlave()
    slave.id_mode = 0x02
    _, engine = connected(slave)
    assert engine.get_id() == ""
    assert not [frame for frame in slave.sent if frame[0] == 0xF5], "nothing uploaded"


# --- BUILD_CHECKSUM ---------------------------------------------------------------------------
def test_a_checksum_over_too_much_says_the_most_the_slave_sums():
    slave = TransportSlave()
    slave.max_block = 0x40
    _, engine = connected(slave)
    with pytest.raises(XcpError) as caught:
        engine.checksum(0x100, 0x100)
    assert caught.value.code == ERR_OUT_OF_RANGE and caught.value.max_block == 0x40
    assert engine.checksum(0x100, 0x40)[1] is not None
