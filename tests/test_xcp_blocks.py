# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Block transfer: an UPLOAD answered in several packets, a DOWNLOAD or PROGRAM
sent as several, and a slave without either talked to a packet at a time."""

from __future__ import annotations

import struct
import time

import pytest
from test_xcp_slaves import FakeSlave, engine_for

from pycangui.xcp import RESOURCE_PGM

UPLOAD, DOWNLOAD, DOWNLOAD_NEXT = 0xF5, 0xF0, 0xEF
PROGRAM_START, PROGRAM, PROGRAM_NEXT = 0xD2, 0xD0, 0xCA


class BlockSlave(FakeSlave):
    """A fake slave that offers both block modes, as far as it is told to."""

    def __init__(self, granularity=1, slave_block=True, master_block=True, max_bs=8, min_st=0):
        super().__init__(granularity)
        self.slave_block, self.master_block = slave_block, master_block
        self.max_bs, self.min_st = max_bs, min_st
        self.left = 0  # elements still due in a DOWNLOAD or PROGRAM block
        self.answers = 0
        self.lose_packet: int | None = None  # which packet of the next block UPLOAD goes missing

    def answer(self, data: bytes):
        g = self.granularity
        command = data[0]
        if command == 0xFF:  # CONNECT: the block bits, and GET_COMM_MODE_INFO answered
            basic = ({1: 0, 2: 1, 4: 2}[g] << 1) | 0x80 | (0x40 if self.slave_block else 0)
            return bytes([0xFF, 0x11, basic, 8, 8, 0, 1, 1])
        if command == 0xFB:  # GET_COMM_MODE_INFO
            return bytes([0xFF, 0, int(self.master_block), 0, self.max_bs, self.min_st, 0, 0x10])
        if command == UPLOAD and self.slave_block:
            count = data[1] * g
            chunk = bytes(self.memory[self.mta : self.mta + count])
            self.mta += count
            most = (8 - g) // g * g
            packets = [
                bytes([0xFF]) + bytes(g - 1) + chunk[at : at + most] for at in range(0, count, most)
            ]
            if self.lose_packet is not None:
                del packets[self.lose_packet]
                self.lose_packet = None
            return packets
        if command == PROGRAM_START:
            return bytes([0xFF, 0, int(self.master_block), 8, self.max_bs, self.min_st, 0])
        if command in (DOWNLOAD, DOWNLOAD_NEXT, PROGRAM, PROGRAM_NEXT):
            if command in (DOWNLOAD_NEXT, PROGRAM_NEXT) and data[1] != self.left:
                self.left = 0
                return bytes([0xFE, 0x29])  # ERR_SEQUENCE
            align = -2 % g
            piece = data[2 + align : 2 + align + min(data[1] * g, (6 - align) // g * g)]
            self.memory[self.mta : self.mta + len(piece)] = piece
            self.mta += len(piece)
            self.left = data[1] - len(piece) // g
            return None if self.left else bytes([0xFF])
        return super().answer(data)


class BlockBus:
    """Hands the engine every packet of an answer, and none for a block's middle."""

    def __init__(self, slave: BlockSlave, engine) -> None:
        self.slave, self.engine = slave, engine
        self.times: list[float] = []
        self.ids: list[int] = []

    def send(self, can_id, data, extended=False, fd=False, brs=False) -> None:
        self.times.append(time.perf_counter())
        self.ids.append(can_id)
        self.slave.sent.append(bytes(data))
        answer = self.slave.answer(bytes(data))
        for packet in answer if isinstance(answer, list) else [answer] if answer else []:
            self.slave.answers += 1
            self.engine._responses.put(packet)


def connected(slave: BlockSlave):
    engine = engine_for(slave)
    engine._bus = BlockBus(slave, engine)
    engine._pgm_block = (False, 0, 0)
    engine.connect()
    return engine


def sent(slave, *commands) -> list[bytes]:
    return [frame for frame in slave.sent if frame[0] in commands]


@pytest.mark.parametrize("granularity", [1, 2, 4])
def test_a_block_upload_asks_for_255_elements_and_takes_every_packet(granularity):
    slave = BlockSlave(granularity)
    data = bytes(i * 7 % 251 for i in range(1200))
    slave.memory[0x100 : 0x100 + len(data)] = data
    engine = connected(slave)
    assert engine.info.slave_block
    assert engine.read(0x100, len(data)) == data
    uploads = sent(slave, UPLOAD)
    elements = -(-len(data) // granularity)
    assert len(uploads) == -(-elements // 255), "255 elements an UPLOAD"
    assert sum(frame[1] for frame in uploads) == elements


def test_a_slave_without_block_mode_is_uploaded_a_packet_at_a_time():
    slave = BlockSlave(slave_block=False, master_block=False)
    slave.memory[0x100:0x200] = bytes(range(256))
    engine = connected(slave)
    assert engine.read(0x100, 256) == bytes(range(256))
    assert len(sent(slave, UPLOAD)) == -(-256 // 7)
    engine.write(0x300, bytes(range(30)))
    assert not sent(slave, DOWNLOAD_NEXT) and len(sent(slave, DOWNLOAD)) == 5


@pytest.mark.parametrize("granularity", [1, 2, 4])
def test_a_block_download_goes_as_download_next_with_one_answer_a_block(granularity):
    slave = BlockSlave(granularity, max_bs=8)
    engine = connected(slave)
    assert engine.info.master_block and engine.info.max_bs == 8
    data = bytes(i * 13 % 256 for i in range(240))
    engine.write(0x400, data)
    assert bytes(slave.memory[0x400 : 0x400 + len(data)]) == data
    firsts, nexts = sent(slave, DOWNLOAD), sent(slave, DOWNLOAD_NEXT)
    assert nexts, "the rest of each block as DOWNLOAD_NEXT"
    # Each packet says how many elements are still to come, counting down.
    blocks = [frame for frame in slave.sent if frame[0] in (DOWNLOAD, DOWNLOAD_NEXT)]
    counts = [frame[1] for frame in blocks]
    for earlier, later, frame in zip(counts, counts[1:], blocks[1:], strict=False):
        if frame[0] == DOWNLOAD_NEXT:
            assert later < earlier
    others = [frame for frame in slave.sent if frame[0] not in (DOWNLOAD, DOWNLOAD_NEXT)]
    assert slave.answers - len(others) == len(firsts), "one answer a block"


def test_a_block_holds_no_more_packets_than_the_slave_takes():
    slave = BlockSlave(max_bs=3)
    engine = connected(slave)
    engine.write(0x400, bytes(100))
    blocks = []
    for frame in slave.sent:
        if frame[0] == DOWNLOAD:
            blocks.append(1)
        elif frame[0] == DOWNLOAD_NEXT:
            blocks[-1] += 1
    assert blocks and max(blocks) <= 3


def test_the_packets_of_a_block_are_min_st_apart():
    slave = BlockSlave(max_bs=6, min_st=20)  # 2 ms
    engine = connected(slave)
    start = len(engine._bus.times)
    engine.write(0x400, bytes(36))  # one block of six packets
    times = engine._bus.times[start + 1 :]  # after the SET_MTA
    assert len(times) == 6
    assert times[-1] - times[0] >= 5 * 0.002 * 0.9


def test_a_packet_lost_from_a_block_upload_is_asked_for_again():
    slave = BlockSlave()
    data = bytes(range(200))
    slave.memory[0x100:0x1C8] = data
    engine = connected(slave)
    slave.lose_packet = 3
    assert engine.read(0x100, 200) == data
    assert engine.said, "said that it was sent again"


def test_a_slave_that_does_not_answer_comm_mode_info_gets_packets_one_at_a_time():
    slave = BlockSlave()
    real = slave.answer
    slave.answer = lambda data: bytes([0xFE, 0x20]) if data[0] == 0xFB else real(data)
    engine = connected(slave)
    assert not engine.info.master_block
    engine.write(0x400, bytes(20))
    assert not sent(slave, DOWNLOAD_NEXT)


def test_programming_uses_the_block_mode_program_start_gives():
    slave = BlockSlave(max_bs=4)
    slave.locked &= ~RESOURCE_PGM
    engine = connected(slave)
    engine.program_start()
    image = bytes(range(100))
    engine.program(0x800, image)
    assert bytes(slave.memory[0x800:0x864]) == image
    assert sent(slave, PROGRAM_NEXT)
    assert struct.unpack("<B", sent(slave, PROGRAM)[0][1:2])[0] == 24, "a block of four packets"


def test_a_slave_that_wants_rising_identifiers_has_each_packet_of_a_block_one_on():
    slave = BlockSlave(max_bs=8)
    engine = connected(slave)
    engine.incremental = True
    engine._bus.ids.clear()
    slave.sent.clear()
    engine.write(0x400, bytes(range(20)))
    assert bytes(slave.memory[0x400:0x414]) == bytes(range(20))
    first = slave.sent.index(next(f for f in slave.sent if f[0] == DOWNLOAD))
    pairs = zip(slave.sent[first:], engine._bus.ids[first:], strict=True)
    block = [can_id for frame, can_id in pairs if frame[0] in (DOWNLOAD, DOWNLOAD_NEXT)]
    assert block == [0x7A0 + n for n in range(len(block))] and len(block) > 1
