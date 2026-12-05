# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A slave's predefined DAQ lists: what is in them read from the A2L's
PREDEFINED block, a measurement one carries measured with it, and the list
started as it is, neither made nor written."""

from __future__ import annotations

import pytest
from test_xcp_daq_manager import samples, stack, wait_until  # noqa: F401  (stack is a fixture)
from test_xcp_slaves import FakeSlave, engine_for

from pycangui import resources
from pycangui.nodes import xcp_slave
from pycangui.xcp import daq
from pycangui.xcp.a2l import A2l

# List 0 predefined: one ODT of a word at 0x100 and a word at 0x102, then a
# bit of 0x104, which carries no measurement but takes its byte.
OWN = daq.StaticList(
    0,
    1,
    3,
    predefined=True,
    odts=((daq.Entry(0x100, 2), daq.Entry(0x102, 2), daq.Entry(0x104, 1, bit_offset=3)),),
)
DYNAMIC = daq.Processor(dynamic=True, max_daq=4, min_daq=1)


def planned(measured, processor=DYNAMIC, **kwargs):
    return daq.plan(measured, processor, 8, predefined=[OWN], **kwargs)


def test_a_measurement_a_predefined_list_carries_is_measured_with_it():
    the_plan = planned([daq.Measured("b", 0x102, 2, 0)])
    (own,) = the_plan.lists
    assert own.predefined and own.number == 0 and own.event == 0
    assert own.odts[0].slots == [("b", 2, 2)], "after the first word"
    assert own.odts[0].used == 5, "the whole packet, the bit's byte too"


def test_part_of_an_entry_is_read_out_of_it():
    (own,) = planned([daq.Measured("high", 0x101, 1, 0)]).lists
    assert own.odts[0].slots == [("high", 1, 1)]


def test_what_it_does_not_carry_goes_in_lists_of_the_masters():
    the_plan = planned([daq.Measured("a", 0x100, 2, 0), daq.Measured("x", 0x200, 2, 0)])
    own, made = the_plan.lists
    assert own.predefined and [k for k, *_ in own.odts[0].slots] == ["a"]
    assert not made.predefined and made.number == 1, "numbered after the predefined"


def test_a_list_goes_on_the_event_of_the_first_it_carries():
    the_plan = planned([daq.Measured("a", 0x100, 2, 0), daq.Measured("b", 0x102, 2, 1)])
    own, made = the_plan.lists
    assert own.event == 0 and [k for k, *_ in own.odts[0].slots] == ["a"]
    assert made.event == 1 and made.odts[0].slots[0][0] == "b"


def test_a_bit_entry_carries_no_measurement():
    the_plan = planned([daq.Measured("bits", 0x104, 1, 0)])
    assert not any(each.predefined for each in the_plan.lists)


def test_a_list_tied_to_an_event_carries_only_measurements_on_it():
    tied = daq.StaticList(0, 1, 2, fixed_event=1, predefined=True, odts=OWN.odts)
    the_plan = daq.plan([daq.Measured("a", 0x100, 2, 0)], DYNAMIC, 8, predefined=[tied])
    assert not any(each.predefined for each in the_plan.lists)


def test_a_list_the_slave_does_not_call_predefined_is_not_used():
    the_plan = planned([daq.Measured("a", 0x100, 2, 0)], daq.Processor(True, 4, min_daq=0))
    assert not any(each.predefined for each in the_plan.lists)
    static = daq.Processor(dynamic=False, max_daq=2)
    said = [daq.StaticList(0, 1, 3, predefined=True), daq.StaticList(1, 2, 7)]
    the_plan = planned([daq.Measured("a", 0x100, 2, 0)], static, static_lists=said)
    assert the_plan.lists[0].predefined, "a static list GET_DAQ_LIST_INFO says is predefined"


def test_entry_sizes_are_in_the_slaves_elements():
    words = daq.Processor(dynamic=True, max_daq=4, min_daq=1, granularity=2, entry_granularity=2)
    own = daq.StaticList(
        0, 1, 2, predefined=True, odts=((daq.Entry(0x100, 1), daq.Entry(0x102, 1)),)
    )
    the_plan = daq.plan([daq.Measured("b", 0x102, 2, 0)], words, 8, predefined=[own])
    assert the_plan.lists[0].odts[0].slots == [("b", 2, 2)]


def test_a_predefined_list_counts_against_its_events_limit():
    events = [daq.Event(0, "10 ms", 0.01, max_lists=1)]
    the_plan = planned(
        [daq.Measured("a", 0x100, 2, 0), daq.Measured("x", 0x200, 2, 0)], events=events
    )
    assert [each.number for each in the_plan.lists] == [0]
    assert [key for key, _why in the_plan.refused] == ["x"]


# --- the A2L ----------------------------------------------------------------------------------
def test_the_a2l_says_what_is_in_a_predefined_list():
    (own,) = A2l.load(str(resources.path("demo.a2l"))).daq_lists
    assert own.predefined and own.number == 0
    assert own.odts == ((daq.Entry(0x1000, 2), daq.Entry(0x1002, 2)),)


def test_odts_and_entries_are_taken_in_their_numbers_order():
    text = """
    /begin PROJECT p ""
    /begin MODULE m ""
    /begin IF_DATA XCP
      /begin DAQ STATIC 1 1 1 OPTIMISATION_TYPE_DEFAULT ADDRESS_EXTENSION_FREE
          IDENTIFICATION_FIELD_TYPE_ABSOLUTE GRANULARITY_ODT_ENTRY_SIZE_DAQ_BYTE 7
          NO_OVERLOAD_INDICATION
          /begin DAQ_LIST 0 DAQ_LIST_TYPE DAQ MAX_ODT 2 MAX_ODT_ENTRIES 2
              /begin PREDEFINED
                  /begin ODT 1
                      ODT_ENTRY 0 0x300 1 4 0xFF
                  /end ODT
                  /begin ODT 0
                      ODT_ENTRY 1 0x202 0 1 2
                      ODT_ENTRY 0 0x200 0 2 0xFF
                  /end ODT
              /end PREDEFINED
          /end DAQ_LIST
      /end DAQ
    /end IF_DATA
    /end MODULE
    /end PROJECT
    """
    (own,) = A2l.parse(text).daq_lists
    assert own.odts == (
        (daq.Entry(0x200, 2), daq.Entry(0x202, 1, bit_offset=2)),
        (daq.Entry(0x300, 4, extension=1),),
    )


# --- the engine -------------------------------------------------------------------------------
def test_a_predefined_list_is_started_but_neither_made_nor_written():
    slave = FakeSlave()
    engine = engine_for(slave)
    engine.connect()
    the_plan = planned([daq.Measured("a", 0x100, 2, 0), daq.Measured("x", 0x200, 2, 0)])
    slave.sent.clear()
    engine.daq_start(the_plan, DYNAMIC)
    to_list_0 = {f[0] for f in slave.sent if f[0] != daq.CMD_ALLOC_DAQ and f[2:4] == bytes(2)}
    changing = {
        daq.CMD_ALLOC_ODT,
        daq.CMD_ALLOC_ODT_ENTRY,
        daq.CMD_CLEAR_DAQ_LIST,
        daq.CMD_SET_DAQ_PTR,
    }
    assert not to_list_0 & changing
    assert {daq.CMD_SET_DAQ_LIST_MODE, daq.CMD_START_STOP_DAQ_LIST} <= to_list_0
    alloc = next(f for f in slave.sent if f[0] == daq.CMD_ALLOC_DAQ)
    assert alloc[2] == 1, "one list made: the master's"


# --- against the demo slave -------------------------------------------------------------------
def test_the_demos_predefined_list_sends_what_is_ticked(stack):  # noqa: F811
    manager, hub, _bus, node, _ctx = stack
    manager.set_rate("BatteryVoltage", 0)
    manager.set_polled("EngineSpeed", True)
    manager.set_polled("BatteryVoltage", True)
    wait_until(lambda: node.state.daq[0]["running"])
    wait_until(lambda: samples(hub, "EngineSpeed") > 5 and samples(hub, "BatteryVoltage") > 5)
    assert all(not d["running"] for n, d in node.state.daq.items() if n), "no list of its own"
    assert manager.measured_by_daq("BatteryVoltage")


def test_the_demos_predefined_list_is_left_as_it_is(stack):  # noqa: F811
    manager, _hub, _bus, node, _ctx = stack
    manager.set_polled("EngineSpeed", True)
    wait_until(lambda: node.state.daq[0]["running"])
    assert node.state.daq[0]["odts"] == [list(e) for e in xcp_slave.PREDEFINED_ODTS]


@pytest.mark.parametrize("command", [daq.CMD_CLEAR_DAQ_LIST, daq.CMD_SET_DAQ_PTR])
def test_the_demo_will_not_have_its_predefined_list_changed(stack, command):  # noqa: F811
    from pycangui.xcp.engine import XcpError

    manager, *_ = stack
    with pytest.raises(XcpError):
        manager.engine.command(command, bytes([0, 0, 0, 0, 0]))
