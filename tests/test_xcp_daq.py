# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""DAQ lists without the bus: the slave's answers read, measurements laid
out in lists and ODTs for a dynamic and a static slave, and packets read
back into values."""

import struct

import pytest

from pycangui.xcp import daq
from pycangui.xcp.daq import (
    ID_ABSOLUTE,
    ID_RELATIVE_BYTE,
    ID_RELATIVE_WORD,
    ID_RELATIVE_WORD_ALIGNED,
    Decoder,
    Measured,
    Processor,
    StaticList,
)

DYNAMIC = Processor(dynamic=True, max_daq=8)


def keys(the_plan) -> list[list[list[str]]]:
    """Each list's ODTs, as the keys in each."""
    return [[[key for key, *_ in odt.slots] for odt in d.odts] for d in the_plan.lists]


# --- the slave's answers -------------------------------------------------------------------
def test_processor_info_is_read():
    # RES, properties (dynamic, timestamps), MAX_DAQ 6, 3 events, MIN_DAQ 1,
    # key byte with a relative identification by word.
    answer = bytes([0xFF, 0x11]) + struct.pack("<HH", 6, 3) + bytes([1, ID_RELATIVE_WORD << 6])
    got = daq.parse_processor(answer, big_endian=False)
    assert got.dynamic
    assert (got.max_daq, got.max_events, got.min_daq) == (6, 3, 1)
    assert got.id_field == ID_RELATIVE_WORD
    assert got.id_size == 3


def test_processor_info_says_static():
    answer = bytes([0xFF, 0x00]) + struct.pack(">HH", 4, 2) + bytes([0, 0])
    got = daq.parse_processor(answer, big_endian=True)
    assert not got.dynamic
    assert got.max_daq == 4


def test_resolution_gives_the_timestamp_in_seconds():
    processor = daq.parse_processor(bytes([0xFF, 0x11, 8, 0, 2, 0, 0, 0]), False)
    # Granularity 1, entries up to 7 bytes, a 2-byte timestamp in 10 us
    # units, 5 of them a tick.
    answer = bytes([0xFF, 1, 7, 1, 7, 0x42]) + struct.pack("<H", 5)
    got = daq.with_resolution(processor, answer, big_endian=False)
    assert got.timestamp_size == 2
    assert got.timestamp_tick == pytest.approx(50e-6)
    assert got.max_entry_size == 7


def test_a_slave_that_does_not_timestamp_has_no_timestamp_whatever_the_resolution_says():
    processor = daq.parse_processor(bytes([0xFF, 0x01, 8, 0, 2, 0, 0, 0]), False)
    got = daq.with_resolution(processor, bytes([0xFF, 1, 7, 1, 7, 0x34, 1, 0]), False)
    assert got.timestamp_size == 0


def test_a_static_list_and_its_fixed_event_are_read():
    got = daq.parse_list_info(2, bytes([0xFF, 0x02, 3, 7]) + struct.pack("<H", 1), False)
    assert (got.number, got.max_odt, got.max_entries, got.fixed_event) == (2, 3, 7, 1)
    free = daq.parse_list_info(3, bytes([0xFF, 0x00, 3, 7, 0, 0]), False)
    assert free.fixed_event is None


def test_an_event_says_how_often_it_happens():
    # 10 cycles of a millisecond (unit 6).
    got = daq.parse_event_info(0, bytes([0xFF, 0x04, 1, 4, 10, 6, 0]), name="10ms")
    assert got.period == pytest.approx(0.010)
    assert got.shown == "10ms (10 ms)"


# --- laying them out -------------------------------------------------------------------------
def test_one_list_per_event_numbered_after_the_predefined_ones():
    processor = Processor(dynamic=True, max_daq=8, min_daq=2)
    the_plan = daq.plan(
        [Measured("a", 0x100, 4, event=1), Measured("b", 0x104, 2, event=0)], processor, 8
    )
    assert [(d.number, d.event) for d in the_plan.lists] == [(2, 0), (3, 1)]
    assert not the_plan.refused


def test_one_event_at_two_prescalers_is_two_lists():
    measured = [
        Measured("a", 0x100, 2, event=0),
        Measured("b", 0x102, 2, event=0, prescaler=5),
        Measured("c", 0x104, 2, event=0, prescaler=5),
    ]
    the_plan = daq.plan(measured, DYNAMIC, 8)
    assert [(d.event, d.prescaler) for d in the_plan.lists] == [(0, 1), (0, 5)]
    assert keys(the_plan) == [[["a"]], [["b", "c"]]]


def test_measurements_fill_an_odt_before_the_next_is_started():
    # Seven bytes after the one-byte PID.
    measured = [Measured(k, 0x100 + i * 4, 4 if k != "c" else 2, 0) for i, k in enumerate("abc")]
    the_plan = daq.plan(measured, DYNAMIC, 8)
    assert keys(the_plan) == [[["a", "c"], ["b"]]], "c fits beside a; b does not"


def test_offsets_say_where_each_value_is_in_the_packet():
    the_plan = daq.plan([Measured("a", 0x100, 2, 0), Measured("b", 0x200, 4, 0)], DYNAMIC, 8)
    assert the_plan.lists[0].odts[0].slots == [("a", 0, 2), ("b", 2, 4)]


def test_the_timestamp_takes_room_in_the_first_odt_only():
    processor = Processor(dynamic=True, max_daq=8, timestamp_size=4, timestamp_tick=1e-6)
    measured = [Measured(k, 0x100, 3, 0) for k in "abcd"]
    the_plan = daq.plan(measured, processor, 8)
    # 8 - 1 - 4 = 3 in the first; 7 in the rest.
    assert keys(the_plan) == [[["a"], ["b", "c"], ["d"]]]


def test_a_value_is_never_split_across_odts():
    """The ECU fills each ODT as it sends it, so halves in two ODTs could be
    from two different samples."""
    the_plan = daq.plan([Measured("a", 0x100, 4, 0), Measured("b", 0x200, 4, 0)], DYNAMIC, 8)
    for odt in the_plan.lists[0].odts:
        assert odt.used <= 7


def test_one_larger_than_an_entry_takes_several_entries_in_one_odt():
    processor = Processor(dynamic=True, max_daq=8, max_entry_size=2)
    the_plan = daq.plan([Measured("a", 0x100, 4, 0)], processor, 8)
    odt = the_plan.lists[0].odts[0]
    assert [(e.address, e.size) for e in odt.entries] == [(0x100, 2), (0x102, 2)]
    assert odt.slots == [("a", 0, 4)]


def test_one_larger_than_a_packet_is_refused_and_says_why():
    the_plan = daq.plan([Measured("big", 0x100, 8, 0)], DYNAMIC, 8)
    assert not the_plan.lists
    assert [key for key, _why in the_plan.refused] == ["big"]


def test_a_size_off_the_granularity_is_refused():
    processor = Processor(dynamic=True, max_daq=8, entry_granularity=2)
    the_plan = daq.plan([Measured("odd", 0x100, 3, 0)], processor, 8)
    assert [key for key, _why in the_plan.refused] == ["odd"]


def test_a_dynamic_slave_out_of_lists_refuses_the_rest():
    processor = Processor(dynamic=True, max_daq=1)
    the_plan = daq.plan([Measured("a", 0, 1, 0), Measured("b", 0, 1, 1)], processor, 8)
    assert len(the_plan.lists) == 1
    assert [key for key, _why in the_plan.refused] == ["b"]


def test_absolute_identification_has_room_for_252_odts_in_all():
    measured = [Measured(f"m{i}", i * 8, 7, i // 200) for i in range(300)]
    the_plan = daq.plan(measured, Processor(dynamic=True, max_daq=8), 8)
    assert the_plan.odt_count() <= 252
    assert {key for key, _ in the_plan.refused} == {f"m{i}" for i in range(200, 300)}


# --- a static slave ---------------------------------------------------------------------------
STATIC = Processor(dynamic=False, max_daq=3)


def test_a_static_slave_uses_its_own_lists_and_leaves_the_predefined_alone():
    lists = [
        StaticList(0, 4, 7, predefined=True),
        StaticList(1, 4, 7),
        StaticList(2, 4, 7),
    ]
    the_plan = daq.plan([Measured("a", 0, 2, 5)], STATIC, 8, static_lists=lists)
    assert [(d.number, d.event) for d in the_plan.lists] == [(1, 5)]


def test_an_event_takes_the_list_tied_to_it_and_leaves_the_free_one_for_another():
    lists = [StaticList(0, 4, 7), StaticList(1, 4, 7, fixed_event=1)]
    the_plan = daq.plan(
        [Measured("a", 0, 2, 0), Measured("b", 0, 2, 1)], STATIC, 8, static_lists=lists
    )
    assert sorted((d.number, d.event) for d in the_plan.lists) == [(0, 0), (1, 1)]


def test_an_event_with_no_list_free_is_refused():
    lists = [StaticList(0, 4, 7, fixed_event=1)]
    the_plan = daq.plan([Measured("a", 0, 2, 0)], STATIC, 8, static_lists=lists)
    assert not the_plan.lists
    assert [key for key, _why in the_plan.refused] == ["a"]


def test_a_static_lists_size_is_kept_to():
    lists = [StaticList(0, max_odt=1, max_entries=2)]
    measured = [Measured(k, 0, 1, 0) for k in "abc"]
    the_plan = daq.plan(measured, STATIC, 8, static_lists=lists)
    assert keys(the_plan) == [[["a", "b"]]], "two entries in an ODT, and one ODT"
    assert [key for key, _why in the_plan.refused] == ["c"]


# --- reading packets back ----------------------------------------------------------------------
def test_an_absolute_pid_is_read_from_the_lists_first_pid():
    the_plan = daq.plan([Measured("a", 0, 2, 0), Measured("b", 0, 4, 1)], DYNAMIC, 8)
    decoder = Decoder(the_plan, DYNAMIC, False, first_pids={0: 0x10, 1: 0x20})
    got = decoder.decode(bytes([0x20]) + struct.pack("<I", 1234))
    assert got.daq == 1
    assert got.values == {"b": struct.pack("<I", 1234)}


@pytest.mark.parametrize(
    "field, header",
    [
        (ID_RELATIVE_BYTE, bytes([0, 3])),
        (ID_RELATIVE_WORD, bytes([0, 3, 0])),
        (ID_RELATIVE_WORD_ALIGNED, bytes([0, 0xAA, 3, 0])),
    ],
)
def test_a_relative_identification_names_the_list(field, header):
    processor = Processor(dynamic=True, max_daq=8, min_daq=3, id_field=field)
    the_plan = daq.plan([Measured("a", 0, 2, 0)], processor, 8)
    decoder = Decoder(the_plan, processor, False)
    got = decoder.decode(header + b"\x34\x12")
    assert got.values == {"a": b"\x34\x12"}


def test_the_timestamp_is_in_seconds_and_the_lists_later_odts_share_it():
    processor = Processor(dynamic=True, max_daq=8, timestamp_size=2, timestamp_tick=1e-3)
    measured = [Measured("a", 0, 4, 0), Measured("b", 0, 4, 0)]
    the_plan = daq.plan(measured, processor, 8)
    decoder = Decoder(the_plan, processor, False, first_pids={0: 0})
    first = decoder.decode(bytes([0]) + struct.pack("<H", 1500) + b"\x01\x00\x00\x00")
    second = decoder.decode(bytes([1]) + b"\x02\x00\x00\x00")
    assert first.time == pytest.approx(1.5)
    assert second.time == pytest.approx(1.5)


def test_time_goes_on_rising_when_the_counter_starts_again():
    processor = Processor(dynamic=True, max_daq=8, timestamp_size=1, timestamp_tick=1e-3)
    the_plan = daq.plan([Measured("a", 0, 1, 0)], processor, 8)
    decoder = Decoder(the_plan, processor, False, first_pids={0: 0})
    before = decoder.decode(bytes([0, 250, 1]))
    after = decoder.decode(bytes([0, 4, 1]))
    assert after.time == pytest.approx(0.260)
    assert after.time > before.time


def test_a_packet_cut_short_gives_nothing_rather_than_a_wrong_value():
    the_plan = daq.plan([Measured("a", 0, 4, 0)], DYNAMIC, 8)
    decoder = Decoder(the_plan, DYNAMIC, False, first_pids={0: 0})
    assert decoder.decode(bytes([0, 1, 2])) is None


def test_a_packet_of_another_plan_or_the_command_layer_is_not_read():
    the_plan = daq.plan([Measured("a", 0, 1, 0)], DYNAMIC, 8)
    decoder = Decoder(the_plan, DYNAMIC, False, first_pids={0: 0})
    assert decoder.decode(bytes([7, 1])) is None
    assert decoder.decode(bytes([0xFF, 0])) is None, "a command's answer"


def test_an_absolute_plan_needs_the_first_pids():
    the_plan = daq.plan([Measured("a", 0, 1, 0)], DYNAMIC, 8)
    with pytest.raises(daq.DaqError):
        Decoder(the_plan, DYNAMIC, False)


def test_absolute_is_the_default_identification():
    assert DYNAMIC.id_field == ID_ABSOLUTE


# --- overload in the PID's top bit --------------------------------------------------------------
def test_the_processor_says_whether_it_flags_overload_in_the_pid():
    answer = bytes([0xFF, daq.PROPERTY_DYNAMIC | daq.PROPERTY_OVERLOAD_MSB, 8, 0, 0, 0, 0, 0])
    assert daq.parse_processor(answer, False).overload_msb
    assert not daq.parse_processor(bytes([0xFF, 1, 8, 0, 0, 0, 0, 0]), False).overload_msb


def test_a_packet_flagged_after_a_lost_cycle_is_still_read():
    processor = Processor(dynamic=True, max_daq=8, overload_msb=True)
    the_plan = daq.plan([Measured("a", 0, 2, 0)], processor, 8)
    decoder = Decoder(the_plan, processor, False, first_pids={0: 5})
    got = decoder.decode(bytes([0x85]) + b"\x34\x12")
    assert got is not None and got.values == {"a": b"\x34\x12"}
    assert decoder.overloads == 1
    assert decoder.decode(bytes([0x05]) + b"\x35\x12").values == {"a": b"\x35\x12"}
    assert decoder.overloads == 1


def test_a_relative_packet_flagged_after_a_lost_cycle_is_still_read():
    processor = Processor(
        dynamic=True, max_daq=8, min_daq=3, id_field=ID_RELATIVE_BYTE, overload_msb=True
    )
    the_plan = daq.plan([Measured("a", 0, 2, 0)], processor, 8)
    decoder = Decoder(the_plan, processor, False)
    assert decoder.decode(bytes([0x80, 3]) + b"\x34\x12").values == {"a": b"\x34\x12"}


def test_without_overload_in_the_pid_its_top_bit_is_not_stripped():
    the_plan = daq.plan([Measured("a", 0, 1, 0)], DYNAMIC, 8)
    decoder = Decoder(the_plan, DYNAMIC, False, first_pids={0: 0})
    assert decoder.decode(bytes([0x80, 1])) is None


def test_overload_in_the_pid_leaves_room_for_fewer_odts():
    processor = Processor(dynamic=True, max_daq=8, overload_msb=True)
    measured = [Measured(f"m{i}", i * 8, 7, 0) for i in range(200)]
    the_plan = daq.plan(measured, processor, 8)
    assert the_plan.odt_count() == daq.OVERLOAD_ODTS
    assert len(the_plan.refused) == 200 - daq.OVERLOAD_ODTS


# --- word-addressed slaves ----------------------------------------------------------------------
def test_a_word_slaves_largest_entry_is_in_words():
    processor = Processor(dynamic=True, max_daq=8, max_entry_size=2, granularity=2)
    the_plan = daq.plan([Measured("a", 0x100, 6, 0)], processor, 8)
    odt = the_plan.lists[0].odts[0]
    assert [(e.address, e.size) for e in odt.entries] == [(0x100, 4), (0x104, 2)]


def test_a_word_slave_refuses_a_size_that_is_not_whole_words():
    processor = Processor(dynamic=True, max_daq=8, granularity=2)
    the_plan = daq.plan([Measured("odd", 0x100, 1, 0)], processor, 8)
    assert [key for key, _why in the_plan.refused] == ["odd"]


# --- event channels ----------------------------------------------------------------------------
def test_an_events_time_unit_is_its_low_four_bits():
    # 10 of unit 6 (a millisecond), with the high four bits not the unit's.
    answer = bytes([0xFF, 0x04, 1, 0, 10, 0xF6, 0])
    assert daq.parse_event_info(0, answer).period == pytest.approx(0.010)


# --- address extensions, alignment, list direction, event limits ----------------------------------
def test_the_key_byte_says_how_extensions_may_mix():
    answer = bytes([0xFF, 1, 8, 0, 0, 0, 0, daq.EXTENSION_DAQ << 4])
    assert daq.parse_processor(answer, False).address_extension == daq.EXTENSION_DAQ


def test_an_odt_of_one_extension_takes_no_entry_of_another():
    processor = Processor(dynamic=True, max_daq=8, address_extension=daq.EXTENSION_ODT)
    measured = [Measured("a", 0, 2, 0, extension=0), Measured("b", 0, 2, 0, extension=1)]
    the_plan = daq.plan(measured, processor, 8)
    assert keys(the_plan) == [[["a"], ["b"]]]


def test_a_list_of_one_extension_has_a_list_for_each():
    processor = Processor(dynamic=True, max_daq=8, address_extension=daq.EXTENSION_DAQ)
    measured = [Measured("a", 0, 2, 0, extension=0), Measured("b", 0, 2, 0, extension=1)]
    the_plan = daq.plan(measured, processor, 8)
    assert keys(the_plan) == [[["a"]], [["b"]]]
    assert {d.event for d in the_plan.lists} == {0}


def test_extensions_mix_freely_where_the_slave_allows():
    measured = [Measured("a", 0, 2, 0, extension=0), Measured("b", 0, 2, 0, extension=1)]
    assert keys(daq.plan(measured, DYNAMIC, 8)) == [[["a", "b"]]]


def test_an_entry_off_the_granularity_is_refused():
    processor = Processor(dynamic=True, max_daq=8, entry_granularity=2)
    the_plan = daq.plan([Measured("odd", 0x101, 2, 0), Measured("even", 0x102, 2, 0)], processor, 8)
    assert [key for key, _why in the_plan.refused] == ["odd"]
    assert keys(the_plan) == [[["even"]]]


def test_a_stimulation_list_is_not_used_for_daq():
    stim = bytes([0xFF, daq.LIST_STIM, 4, 4, 0, 0])
    assert not daq.parse_list_info(0, stim, False).daq
    assert daq.parse_list_info(0, bytes([0xFF, daq.LIST_DAQ, 4, 4, 0, 0]), False).daq
    lists = [StaticList(0, 4, 4, daq=False), StaticList(1, 4, 4)]
    the_plan = daq.plan([Measured("a", 0, 2, 0)], STATIC, 8, static_lists=lists)
    assert [d.number for d in the_plan.lists] == [1]


def test_an_event_takes_no_more_lists_than_it_says():
    events = [daq.Event(0, max_lists=1), daq.Event(1, max_lists=0)]
    measured = [
        Measured("every", 0, 2, 0),
        Measured("fifth", 0, 2, 0, prescaler=5),
        Measured("never", 0, 2, 1),
    ]
    the_plan = daq.plan(measured, DYNAMIC, 8, events=events)
    assert keys(the_plan) == [[["every"]]]
    assert {key for key, _why in the_plan.refused} == {"fifth", "never"}


def test_an_event_without_a_limit_takes_any_number():
    events = [daq.Event(0)]
    measured = [Measured("every", 0, 2, 0), Measured("fifth", 0, 2, 0, prescaler=5)]
    assert len(daq.plan(measured, DYNAMIC, 8, events=events).lists) == 2


def test_an_events_limit_is_read():
    answer = bytes([0xFF, 0x04, 2, 0, 10, 6, 0])
    assert daq.parse_event_info(0, answer).max_lists == 2
