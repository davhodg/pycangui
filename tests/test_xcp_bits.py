# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""XCP's optional writes and an event: MODIFY_BITS for a value with a bit
mask, SHORT_DOWNLOAD where a command has room for data, and EV_DAQ_OVERLOAD;
and the demo slave's actions."""

from __future__ import annotations

import struct
from dataclasses import replace

import pytest
from test_a2l import calibrating  # noqa: F401  (a fixture)
from test_xcp_daq_manager import stack, wait_until  # noqa: F401  (a fixture)
from test_xcp_slaves import FakeSlave, engine_for

from pycangui.nodes import xcp_slave
from pycangui.xcp import CMD_MODIFY_BITS, CMD_SET_MTA, CMD_SHORT_DOWNLOAD
from pycangui.xcp.engine import UnsupportedError

AT = xcp_slave.SEGMENT_START + 0x40


def unlocked(manager, node):
    node.state.unlocked |= xcp_slave.RESOURCE_CAL
    return manager.engine


# --- MODIFY_BITS, against the demo slave ------------------------------------------------------
def test_only_the_masked_bits_change(stack):  # noqa: F811
    manager, _hub, _bus, node, _ctx = stack
    engine = unlocked(manager, node)
    node.state.memory[AT : AT + 4] = bytes([0xFF, 0xFF, 0x00, 0xAA])
    engine.modify_bits(AT, 2, 0x0F0, 0x050, big_endian=False)
    assert node.state.memory[AT : AT + 4] == bytes([0x5F, 0xFF, 0x00, 0xAA])
    engine.modify_bits(AT + 2, 1, 0x81, 0x81, big_endian=False)
    assert node.state.memory[AT : AT + 4] == bytes([0x5F, 0xFF, 0x81, 0xAA])


def test_a_slave_without_it_is_written_as_before(stack, monkeypatch):  # noqa: F811
    manager, _hub, _bus, node, _ctx = stack
    engine = unlocked(manager, node)
    # The node runs its own copy of the module: patched where it looks.
    where = node._functions["on_frame"].__globals__
    refused = bytes([xcp_slave.ERROR, xcp_slave.ERR_CMD_UNKNOWN])
    monkeypatch.setitem(where, "_write_at_once", lambda *_a: refused)
    with pytest.raises(UnsupportedError):
        engine.modify_bits(AT, 1, 0x01, 0x01, big_endian=False)
    assert not engine._modifies, "not asked again this session"


# --- MODIFY_BITS, what is sent ----------------------------------------------------------------
def connected(slave=None):
    slave = slave or FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    slave.sent.clear()
    return slave, engine


def test_the_masks_are_moved_down_to_the_lowest_bit():
    slave, engine = connected()
    slave.unknown.discard(CMD_MODIFY_BITS)
    with pytest.raises(UnsupportedError):  # the fake slave has no MODIFY_BITS
        engine.modify_bits(0x100, 2, 0x0F00, 0x0500, big_endian=False)
    sent = next(f for f in slave.sent if f[0] == CMD_MODIFY_BITS)
    assert sent[1] == 8
    assert struct.unpack_from("<HH", sent, 2) == (0xFFF0, 0x0005)


def test_on_a_big_endian_slave_a_short_value_is_the_top_of_the_dword():
    slave, engine = connected()
    engine.info = replace(engine.info, big_endian=True)
    with pytest.raises(UnsupportedError):
        engine.modify_bits(0x100, 1, 0x80, 0x80, big_endian=True)
    sent = next(f for f in slave.sent if f[0] == CMD_MODIFY_BITS)
    assert sent[1] == 31
    assert struct.unpack_from(">HH", sent, 2) == (0xFFFE, 0x0001)


@pytest.mark.parametrize(
    ("size", "mask", "big_endian"),
    [(4, 0x80000001, False), (8, 1, False), (2, 1, True)],
    ids=["bits too far apart", "more than a dword", "another byte order"],
)
def test_what_it_cannot_do_is_not_sent(size, mask, big_endian):
    slave, engine = connected()
    with pytest.raises(UnsupportedError):
        engine.modify_bits(0x100, size, mask, 0, big_endian=big_endian)
    assert not slave.sent


def test_the_manager_writes_a_masked_value_with_it(calibrating):  # noqa: F811
    manager, memory, _said, _values, settle = calibrating
    calls = []
    memory.modify_bits = lambda *a, **_k: calls.append(a)
    memory.bytes[0x200A:0x200C] = bytes([0xFF, 0xFF])
    manager.write("Mode", "Run")
    settle(1)
    assert len(calls) == 1 and memory.writes == [], "in one step, nothing read and written"
    address, size, mask, bits, _order = calls[0]
    assert address == 0x200A and size == 2 and bits & ~mask == 0


def test_the_manager_falls_back_where_the_slave_cannot(calibrating):  # noqa: F811
    manager, memory, _said, _values, settle = calibrating

    def refuse(*_a, **_k):
        raise UnsupportedError("no")

    memory.modify_bits = refuse
    memory.bytes[0x200A:0x200C] = bytes([0xFF, 0xFF])
    manager.write("Mode", "Run")
    settle(1)
    assert memory.writes == [(0x200A, bytes([0xFD, 0xFF]))]


# --- SHORT_DOWNLOAD ---------------------------------------------------------------------------
class ShortSlave(FakeSlave):
    def answer(self, data: bytes) -> bytes:
        if data[0] == CMD_SHORT_DOWNLOAD:
            at = struct.unpack_from("<I", data, 4)[0]
            self.memory[at : at + data[1]] = data[8 : 8 + data[1]]
            return bytes([0xFF])
        return super().answer(data)


def test_a_write_that_fits_goes_in_one_command():
    slave, engine = connected(ShortSlave())
    engine.info = replace(engine.info, max_cto=64)
    engine.write(0x120, b"\x01\x02\x03")
    assert [f[0] for f in slave.sent] == [CMD_SHORT_DOWNLOAD]
    assert slave.memory[0x120:0x123] == b"\x01\x02\x03"


def test_on_classic_can_there_is_no_room_for_it():
    slave, engine = connected(ShortSlave())
    engine.write(0x120, b"\x01")
    assert CMD_SHORT_DOWNLOAD not in [f[0] for f in slave.sent]
    assert slave.memory[0x120] == 1


def test_a_slave_without_it_is_written_with_download_from_then_on():
    slave, engine = connected()
    engine.info = replace(engine.info, max_cto=64)
    engine.write(0x120, b"\x07")
    engine.write(0x121, b"\x08")
    commands = [f[0] for f in slave.sent]
    assert commands.count(CMD_SHORT_DOWNLOAD) == 1 and commands.count(CMD_SET_MTA) == 2
    assert slave.memory[0x120:0x122] == b"\x07\x08"


def test_the_demo_takes_it(stack):  # noqa: F811
    manager, _hub, _bus, node, _ctx = stack
    engine = unlocked(manager, node)
    head = bytes([0, 0, 0]) + struct.pack("<I", AT)
    engine.command(CMD_SHORT_DOWNLOAD, head)
    assert node.state.mta == AT


# --- EV_DAQ_OVERLOAD, and the demo's actions --------------------------------------------------
def test_a_lost_cycle_said_with_an_event_is_counted(stack):  # noqa: F811
    manager, _hub, _bus, node, _ctx = stack
    assert "Lose a DAQ cycle" in node.actions
    node.act("Lose a DAQ cycle")
    node.act("Lose a DAQ cycle")
    wait_until(lambda: manager._lost_cycles() == 2)


def test_the_demo_can_be_switched_off_and_on(stack):  # noqa: F811
    _manager, _hub, _bus, node, _ctx = stack
    node.act("Power cycle")
    wait_until(lambda: not node.state.connected)
