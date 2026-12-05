# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""XCP DAQ lists, worked out and read without the bus.

Polling asks for a measurement every time it wants one. A DAQ list is the
other way round: the master says once which addresses it wants on which of
the ECU's events, and from then on the ECU sends them itself, each time the
event happens, with its own timestamp. A value that changes every millisecond
is then seen every millisecond, and at the moment the ECU had it.

A list is made of ODTs, each one packet's worth of entries: an address, an
address extension and a size. A packet (a DTO) starts with an identification
field saying which ODT it is, then, in the first ODT of a list where the ECU
timestamps, the timestamp, then the entries' bytes one after another.

Two kinds of slave, which differ only in how the lists come to be:

- **dynamic**: the master makes them -- FREE_DAQ, ALLOC_DAQ, ALLOC_ODT,
  ALLOC_ODT_ENTRY -- as many and as large as it needs;
- **static**: the ECU has a fixed set, each with its own most ODTs and most
  entries in one, and sometimes an event it is fixed to. The master clears
  the ones it uses and fills their entries in.

Either way the entries are then written the same way (SET_DAQ_PTR,
WRITE_DAQ), and read back the same way. This module is that part: what goes
in which list and ODT, from the slave's answers, and what a packet says. The
engine sends the commands and the manager decides what is measured.

A measurement is never split across ODTs. The ECU fills each ODT at the
moment it sends it, so the halves of a value split in two could come from
two different samples -- a wrong number that looks right. One larger than a
single entry may take several entries in the same ODT, which is sent whole.
"""

from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass, field, replace

# Commands, from the ASAM XCP standard.
CMD_CLEAR_DAQ_LIST = 0xE3
CMD_SET_DAQ_PTR = 0xE2
CMD_WRITE_DAQ = 0xE1
CMD_SET_DAQ_LIST_MODE = 0xE0
CMD_START_STOP_DAQ_LIST = 0xDE
CMD_START_STOP_SYNCH = 0xDD
CMD_GET_DAQ_CLOCK = 0xDC
CMD_GET_DAQ_PROCESSOR_INFO = 0xDA
CMD_GET_DAQ_RESOLUTION_INFO = 0xD9
CMD_GET_DAQ_LIST_INFO = 0xD8
CMD_GET_DAQ_EVENT_INFO = 0xD7
CMD_FREE_DAQ = 0xD6
CMD_ALLOC_DAQ = 0xD5
CMD_ALLOC_ODT = 0xD4
CMD_ALLOC_ODT_ENTRY = 0xD3

#: The highest PID a DTO can have: from 0xFC up are the command layer's
#: SERV, EV, ERR and RES.
LAST_DTO_PID = 0xFB

#: GET_DAQ_PROCESSOR_INFO's DAQ_PROPERTIES.
PROPERTY_DYNAMIC = 0x01
PROPERTY_PRESCALER = 0x02
#: The slave can store DAQ lists and start them itself at power-up.
PROPERTY_RESUME = 0x04
PROPERTY_TIMESTAMP = 0x10
PROPERTY_PID_OFF = 0x20
#: The slave says it lost a cycle by setting the top bit of the next packet's
#: PID; the ODT numbers are then below OVERLOAD_ODTS, so that bit is free.
PROPERTY_OVERLOAD_MSB = 0x40
OVERLOAD_BIT = 0x80
OVERLOAD_ODTS = 0x7C

#: The identification field, DAQ_KEY_BYTE bits 6 and 7: which ODT a packet
#: is, and in the last three which list too.
ID_ABSOLUTE = 0  # one byte: the ODT's number among every list's
ID_RELATIVE_BYTE = 1  # the ODT in its list, then the list in a byte
ID_RELATIVE_WORD = 2  # the ODT, then the list in a word
ID_RELATIVE_WORD_ALIGNED = 3  # the ODT, a fill byte, then the list in a word
ID_SIZES = {ID_ABSOLUTE: 1, ID_RELATIVE_BYTE: 2, ID_RELATIVE_WORD: 3, ID_RELATIVE_WORD_ALIGNED: 4}

#: SET_DAQ_LIST_MODE's mode bits.
MODE_TIMESTAMP = 0x10

#: START_STOP_DAQ_LIST's and START_STOP_SYNCH's modes.
STOP = 0
START = 1
SELECT = 2
SYNCH_STOP_ALL = 0
SYNCH_START_SELECTED = 1
SYNCH_STOP_SELECTED = 2

#: GET_DAQ_LIST_INFO's properties: and which way a list may go, DAQ (slave to
#: master) or STIM.
LIST_PREDEFINED = 0x01
LIST_EVENT_FIXED = 0x02
LIST_DAQ = 0x04
LIST_STIM = 0x08

#: DAQ_KEY_BYTE bits 4 and 5: whether every entry of an ODT, or of a list,
#: must have the same address extension.
EXTENSION_FREE = 0
EXTENSION_ODT = 1
EXTENSION_DAQ = 3

#: GET_DAQ_EVENT_INFO's MAX_DAQ_LIST for an event that takes any number of lists.
ANY_LISTS = 0xFF
#: An ODT entry's BIT_OFFSET when it is whole elements, not one bit of them.
WHOLE = 0xFF

#: GET_DAQ_RESOLUTION_INFO's TIMESTAMP_MODE bits 4 to 7: one tick's unit, in seconds.
TIMESTAMP_UNITS = {
    0: 1e-9,
    1: 1e-8,
    2: 1e-7,
    3: 1e-6,
    4: 1e-5,
    5: 1e-4,
    6: 1e-3,
    7: 1e-2,
    8: 1e-1,
    9: 1.0,
    10: 1e-12,
    11: 1e-11,
    12: 1e-10,
}
#: GET_DAQ_EVENT_INFO's TIME_UNIT: the same scale, 0 for a nanosecond.
EVENT_TIME_UNITS = TIMESTAMP_UNITS


class DaqError(Exception):
    """What was asked for cannot be measured this way, and why."""


def _word(big_endian: bool) -> str:
    return ">H" if big_endian else "<H"


@dataclass(frozen=True)
class Processor:
    """What GET_DAQ_PROCESSOR_INFO and GET_DAQ_RESOLUTION_INFO say."""

    dynamic: bool
    #: Every list the slave has, or may have: predefined ones included.
    max_daq: int
    #: How many of the first lists are predefined, and not the master's.
    min_daq: int = 0
    max_events: int = 0
    id_field: int = ID_ABSOLUTE
    prescaler: bool = False
    #: Timestamp bytes in a list's first ODT: 0, 1, 2 or 4.
    timestamp_size: int = 0
    #: One timestamp count, in seconds: the unit times TIMESTAMP_TICKS.
    timestamp_tick: float = 0.0
    #: The slave always timestamps, and SET_DAQ_LIST_MODE cannot turn it off.
    timestamp_fixed: bool = False
    #: The largest one entry may be, in elements, and the size in bytes every
    #: entry is a multiple of.
    max_entry_size: int = 255
    entry_granularity: int = 1
    #: The slave flags a lost cycle in the top bit of the next packet's PID.
    overload_msb: bool = False
    #: Bytes in one of the slave's elements (CONNECT's address granularity):
    #: WRITE_DAQ counts an entry's size in them.
    granularity: int = 1
    #: EXTENSION_FREE, or every entry of an ODT (EXTENSION_ODT) or of a list
    #: (EXTENSION_DAQ) with the same address extension.
    address_extension: int = EXTENSION_FREE
    #: The slave can start DAQ lists stored in it at power-up (resume mode).
    resume: bool = False

    @property
    def step(self) -> int:
        """The bytes every entry's size is a multiple of."""
        return max(self.entry_granularity, self.granularity)

    @property
    def most_odts(self) -> int:
        """How many ODTs the identification field can tell apart."""
        return OVERLOAD_ODTS if self.overload_msb else LAST_DTO_PID + 1

    @property
    def id_size(self) -> int:
        return ID_SIZES[self.id_field]


def parse_processor(data: bytes, big_endian: bool) -> Processor:
    """GET_DAQ_PROCESSOR_INFO's answer, its PID included."""
    if len(data) < 8:
        raise DaqError("GET_DAQ_PROCESSOR_INFO's answer is too short")
    word = _word(big_endian)
    properties = data[1]
    max_daq = struct.unpack_from(word, data, 2)[0]
    max_events = struct.unpack_from(word, data, 4)[0]
    return Processor(
        dynamic=bool(properties & PROPERTY_DYNAMIC),
        max_daq=max_daq,
        min_daq=data[6],
        max_events=max_events,
        id_field=(data[7] >> 6) & 0x03,
        address_extension=(data[7] >> 4) & 0x03,
        prescaler=bool(properties & PROPERTY_PRESCALER),
        resume=bool(properties & PROPERTY_RESUME),
        overload_msb=bool(properties & PROPERTY_OVERLOAD_MSB),
        # Said here whether the slave timestamps at all; the resolution
        # answer says how, and is only asked for then.
        timestamp_size=1 if properties & PROPERTY_TIMESTAMP else 0,
    )


def with_resolution(processor: Processor, data: bytes, big_endian: bool) -> Processor:
    """The processor, with GET_DAQ_RESOLUTION_INFO's answer added."""
    if len(data) < 8:
        raise DaqError("GET_DAQ_RESOLUTION_INFO's answer is too short")
    granularity, max_entry, mode = data[1], data[2], data[5]
    ticks = struct.unpack_from(_word(big_endian), data, 6)[0]
    size = mode & 0x07
    if size not in (0, 1, 2, 4):
        raise DaqError(f"a timestamp of {size} bytes")
    if not processor.timestamp_size:
        size = 0  # the processor said it does not timestamp
    unit = TIMESTAMP_UNITS.get(mode >> 4)
    if size and unit is None:
        raise DaqError(f"timestamp unit {mode >> 4}, which XCP does not have")
    return replace(
        processor,
        timestamp_size=size,
        timestamp_tick=(unit or 0.0) * (ticks or 1),
        timestamp_fixed=bool(mode & 0x08),
        max_entry_size=max_entry or 255,
        entry_granularity=granularity or 1,
    )


@dataclass(frozen=True)
class StaticList:
    """One of a static slave's lists, as GET_DAQ_LIST_INFO describes it."""

    number: int
    max_odt: int
    max_entries: int
    #: The event the list is tied to, or None for one the master chooses.
    fixed_event: int | None = None
    predefined: bool = False
    #: Whether it can be a DAQ list at all: some are for stimulation only.
    daq: bool = True
    #: A predefined list's ODTs, each its entries, as the A2L's PREDEFINED
    #: block gives them: sizes in elements. No command asks a slave for them.
    odts: tuple[tuple[Entry, ...], ...] = ()


def parse_list_info(number: int, data: bytes, big_endian: bool) -> StaticList:
    """GET_DAQ_LIST_INFO's answer for list ``number``."""
    if len(data) < 6:
        raise DaqError("GET_DAQ_LIST_INFO's answer is too short")
    properties = data[1]
    fixed = struct.unpack_from(_word(big_endian), data, 4)[0]
    return StaticList(
        number=number,
        max_odt=data[2],
        max_entries=data[3],
        fixed_event=fixed if properties & LIST_EVENT_FIXED else None,
        predefined=bool(properties & LIST_PREDEFINED),
        # Neither bit is not allowed, and taken as a slave that never said.
        daq=bool(properties & LIST_DAQ) or not properties & (LIST_DAQ | LIST_STIM),
    )


@dataclass(frozen=True)
class Event:
    """One of the ECU's event channels: when it sends what is on it."""

    channel: int
    name: str = ""
    #: How often it happens, in seconds; 0 for an event with no fixed rate.
    period: float = 0.0
    priority: int = 0
    #: How many lists it takes: ANY_LISTS for no limit, 0 for none just now.
    max_lists: int = ANY_LISTS

    @property
    def shown(self) -> str:
        name = self.name or f"event {self.channel}"
        if not self.period:
            return name
        return f"{name} ({period_text(self.period)})"


def period_text(seconds: float) -> str:
    """A period as it is read: 10 ms, 2 s."""
    if seconds >= 1:
        return f"{seconds:g} s"
    return f"{seconds * 1000:g} ms"


def parse_event_info(channel: int, data: bytes, name: str = "") -> Event:
    """GET_DAQ_EVENT_INFO's answer; the name, if any, comes by UPLOAD after it."""
    if len(data) < 7:
        raise DaqError("GET_DAQ_EVENT_INFO's answer is too short")
    # The unit is the low four bits; the high four are not the unit's.
    cycle, unit, priority = data[4], data[5] & 0x0F, data[6]
    scale = EVENT_TIME_UNITS.get(unit, 0.0)
    return Event(
        channel=channel, name=name, period=cycle * scale, priority=priority, max_lists=data[2]
    )


@dataclass(frozen=True)
class Measured:
    """One thing to measure: where it is, how big, and on which event."""

    key: str
    address: int
    size: int
    event: int
    extension: int = 0
    #: Sent every this many times the event happens: 1 for every time.
    prescaler: int = 1


@dataclass(frozen=True)
class Entry:
    """One ODT entry: what WRITE_DAQ is given."""

    address: int
    size: int
    extension: int = 0
    #: WHOLE, or the one bit of the element meant.
    bit_offset: int = WHOLE


@dataclass
class Odt:
    entries: list[Entry] = field(default_factory=list)
    #: What the packet carries after its header: (key, offset, size).
    slots: list[tuple[str, int, int]] = field(default_factory=list)
    used: int = 0


@dataclass
class DaqList:
    number: int
    event: int
    odts: list[Odt] = field(default_factory=list)
    #: Whether its first ODT carries a timestamp.
    timestamp: bool = False
    #: Sent every this many times its event happens.
    prescaler: int = 1
    #: One of the slave's own, whose ODTs are neither made nor written.
    predefined: bool = False


@dataclass
class Plan:
    """What goes where, and what could not be fitted in."""

    lists: list[DaqList]
    #: Measurements left out, each with the reason.
    refused: list[tuple[str, str]]
    dynamic: bool

    def odt_count(self) -> int:
        return sum(len(daq.odts) for daq in self.lists)


def plan_to_dict(the_plan: Plan) -> dict:
    """The plan as plain data, to be kept with lists stored in a slave."""
    return {
        "dynamic": the_plan.dynamic,
        "lists": [
            {
                "number": each.number,
                "event": each.event,
                "timestamp": each.timestamp,
                "prescaler": each.prescaler,
                "predefined": each.predefined,
                "odts": [
                    {
                        "entries": [
                            [e.address, e.size, e.extension, e.bit_offset] for e in odt.entries
                        ],
                        "slots": [list(slot) for slot in odt.slots],
                        "used": odt.used,
                    }
                    for odt in each.odts
                ],
            }
            for each in the_plan.lists
        ],
    }


def plan_from_dict(data: dict) -> Plan:
    """The plan plan_to_dict made the data from."""
    return Plan(
        lists=[
            DaqList(
                number=int(each["number"]),
                event=int(each["event"]),
                timestamp=bool(each["timestamp"]),
                prescaler=int(each["prescaler"]),
                predefined=bool(each["predefined"]),
                odts=[
                    Odt(
                        entries=[Entry(*map(int, e)) for e in odt["entries"]],
                        slots=[(str(k), int(o), int(s)) for k, o, s in odt["slots"]],
                        used=int(odt["used"]),
                    )
                    for odt in each["odts"]
                ],
            )
            for each in data["lists"]
        ],
        refused=[],
        dynamic=bool(data["dynamic"]),
    )


def config_id(the_plan: Plan) -> int:
    """The session configuration ID for lists stored in a slave: a 16-bit
    sum of the plan, never 0, which a slave says when it has none stored."""
    text = json.dumps(plan_to_dict(the_plan), sort_keys=True, separators=(",", ":"))
    crc = zlib.crc32(text.encode())
    return ((crc >> 16) ^ crc) & 0xFFFF or 1


def _entries_of(item: Measured, processor: Processor) -> list[Entry]:
    """A measurement as entries: more than one where it is larger than one may
    be. Sizes are in bytes here, as addresses are; the slave's largest entry
    is in elements."""
    most = processor.max_entry_size * processor.granularity
    most -= most % processor.step
    entries, done = [], 0
    while done < item.size:
        size = min(most, item.size - done)
        entries.append(Entry(item.address + done, size, item.extension))
        done += size
    return entries


def _fill(
    items: list[Measured],
    processor: Processor,
    max_dto: int,
    max_odt: int,
    max_entries: int,
    timestamp: bool,
    refused: list[tuple[str, str]],
) -> list[Odt]:
    """Pack measurements into ODTs, in order, each whole in one ODT."""
    odts: list[Odt] = []
    for item in items:
        if item.size % processor.step:
            refused.append(
                (
                    item.key,
                    f"{item.size} bytes, where entries are in steps of {processor.step}",
                )
            )
            continue
        if item.address % processor.entry_granularity:
            refused.append(
                (
                    item.key,
                    f"at 0x{item.address:X}, where entries start on a multiple of "
                    f"{processor.entry_granularity}",
                )
            )
            continue
        entries = _entries_of(item, processor)
        placed = False
        for index, odt in enumerate(odts):
            if (
                processor.address_extension == EXTENSION_ODT
                and odt.entries[0].extension != item.extension
            ):
                continue  # every entry of an ODT has the same extension
            room = (
                max_dto
                - processor.id_size
                - (processor.timestamp_size if timestamp and index == 0 else 0)
            )
            if odt.used + item.size <= room and len(odt.entries) + len(entries) <= max_entries:
                odt.slots.append((item.key, odt.used, item.size))
                odt.entries.extend(entries)
                odt.used += item.size
                placed = True
                break
        if placed:
            continue
        first = not odts
        room = (
            max_dto - processor.id_size - (processor.timestamp_size if timestamp and first else 0)
        )
        if item.size > room or len(entries) > max_entries:
            refused.append((item.key, f"{item.size} bytes is more than one packet holds"))
            continue
        if len(odts) >= max_odt:
            refused.append((item.key, "the list is full"))
            continue
        odts.append(Odt(entries=list(entries), slots=[(item.key, 0, item.size)], used=item.size))
    return odts


def _carried(layout: list[Odt], item: Measured) -> tuple[int, int] | None:
    """Where in a predefined list's ODTs a measurement already is: the ODT,
    and its offset in the packet. Inside one entry of whole elements."""
    for index, odt in enumerate(layout):
        offset = 0
        for entry in odt.entries:
            if (
                entry.bit_offset == WHOLE
                and entry.extension == item.extension
                and entry.address <= item.address
                and item.address + item.size <= entry.address + entry.size
            ):
                return index, offset + item.address - entry.address
            offset += entry.size
    return None


def _predefined(
    measured: list[Measured],
    processor: Processor,
    static_lists: list[StaticList] | None,
    predefined: list[StaticList] | None,
    timestamp: bool,
) -> tuple[list[DaqList], list[Measured]]:
    """The slave's predefined lists that already carry measurements asked
    for, each on the event of the first it carries, and what is left.

    A list is used where the A2L says what is in it and the slave says it is
    predefined: one of a dynamic slave's first MIN_DAQ, or a static list
    GET_DAQ_LIST_INFO marks so. Its packets carry all it holds, and only what
    was asked for is read out of them.
    """
    said = {s.number for s in static_lists or [] if s.predefined}
    lists, left = [], list(measured)
    for source in sorted(predefined or [], key=lambda s: s.number):
        usable = source.number < processor.min_daq or source.number in said
        if not (source.odts and source.daq and usable):
            continue
        g = processor.granularity
        layout = [
            Odt(entries=[replace(e, size=e.size * g) for e in entries]) for entries in source.odts
        ]
        for odt in layout:
            odt.used = sum(e.size for e in odt.entries)
        chosen: tuple[int, int] | None = None
        for item in list(left):
            if source.fixed_event is not None and item.event != source.fixed_event:
                continue
            where = _carried(layout, item)
            which = (item.event, max(1, item.prescaler))
            if where is None or chosen not in (None, which):
                continue
            chosen = which
            index, offset = where
            layout[index].slots.append((item.key, offset, item.size))
            left.remove(item)
        if chosen is not None:
            lists.append(DaqList(source.number, chosen[0], layout, timestamp, chosen[1], True))
    return lists, left


def plan(
    measured: list[Measured],
    processor: Processor,
    max_dto: int,
    static_lists: list[StaticList] | None = None,
    max_odt: int = LAST_DTO_PID + 1,
    max_entries: int = 255,
    events: list[Event] | None = None,
    predefined: list[StaticList] | None = None,
) -> Plan:
    """Lay the measurements out in lists and ODTs, one list for each event
    and prescaler: the prescaler is the list's, so a measurement sent every
    fifth time is in a list of its own from one sent every time.

    A dynamic slave gets the lists made for it, numbered from its first one
    that is not predefined. A static slave's own lists are used, each event
    in one that is not predefined and is free for it: tied to that event, or
    to none. ``max_odt`` and ``max_entries`` bound a dynamic list, where the
    slave says nothing more until an ALLOC fails.

    ``events`` says how many lists each event takes; an event not among them
    takes any number. A slave whose lists must each have one address
    extension has a list for each extension on an event too.

    ``predefined`` are the A2L's lists with what is in the slave's own: a
    measurement one of them already carries is measured with it first.
    """
    timestamp = processor.timestamp_size > 0
    max_odt = min(max_odt, processor.most_odts)
    refused: list[tuple[str, str]] = []
    own, measured = _predefined(measured, processor, static_lists, predefined, timestamp)
    by_event: dict[tuple[int, int, int], list[Measured]] = {}
    per_list = processor.address_extension == EXTENSION_DAQ
    for item in measured:
        key = (item.event, max(1, item.prescaler), item.extension if per_list else 0)
        by_event.setdefault(key, []).append(item)
    room = {e.channel: e.max_lists for e in events or [] if e.max_lists != ANY_LISTS}
    given = {}
    for daq in own:  # the predefined lists count against their events' limits
        if daq.event in room:
            room[daq.event] -= 1
            given[daq.event] = True
    for key in sorted(by_event):
        if room.get(key[0], 1) <= 0:
            why = (
                f"event {key[0]} takes no DAQ list just now"
                if key[0] in room and not given.get(key[0])
                else f"event {key[0]} takes no more DAQ lists"
            )
            refused.extend((i.key, why) for i in by_event.pop(key))
            continue
        if key[0] in room:
            room[key[0]] -= 1
            given[key[0]] = True

    lists: list[DaqList] = list(own)
    if processor.dynamic:
        number = processor.min_daq
        for key in sorted(by_event):
            if number >= processor.max_daq:
                refused.extend((i.key, "the slave has no more DAQ lists") for i in by_event[key])
                continue
            odts = _fill(
                by_event[key], processor, max_dto, max_odt, max_entries, timestamp, refused
            )
            if odts:
                lists.append(DaqList(number, key[0], odts, timestamp, key[1]))
                number += 1
    else:
        free = [s for s in static_lists or [] if not s.predefined and s.daq]
        # The lists tied to an event first, so an event that has one does
        # not take a free list another event needs.
        for key in sorted(by_event, key=lambda k: not any(s.fixed_event == k[0] for s in free)):
            event = key[0]
            chosen = next((s for s in free if s.fixed_event == event), None) or next(
                (s for s in free if s.fixed_event is None), None
            )
            if chosen is None:
                refused.extend(
                    (i.key, f"no DAQ list is free for event {event}") for i in by_event[key]
                )
                continue
            free.remove(chosen)
            odts = _fill(
                by_event[key],
                processor,
                max_dto,
                min(chosen.max_odt, processor.most_odts),
                chosen.max_entries,
                timestamp,
                refused,
            )
            if odts:
                lists.append(DaqList(chosen.number, event, odts, timestamp, key[1]))
    # Absolute identification numbers every ODT of every list in one byte.
    if processor.id_field == ID_ABSOLUTE:
        total = 0
        for daq in lists:
            if total + len(daq.odts) > processor.most_odts:
                for odt in daq.odts:
                    refused.extend(
                        (key, "more ODTs than packets can be told apart") for key, *_ in odt.slots
                    )
                daq.odts = []
            total += len(daq.odts)
        lists = [daq for daq in lists if daq.odts]
    return Plan(lists=lists, refused=refused, dynamic=processor.dynamic)


@dataclass(frozen=True)
class Sample:
    """What one packet said: which list, its timestamp, and the values' bytes."""

    daq: int
    odt: int
    #: The ECU's time, in seconds from its own zero; None where it does not
    #: timestamp. A list's later ODTs have their first's.
    time: float | None
    values: dict[str, bytes]


class Decoder:
    """Turns DTO packets back into values, for a plan the slave is running.

    ``first_pids`` is what START_STOP_DAQ_LIST answered for each list when it
    was selected: where the list's ODTs start among the PIDs, for a slave
    that numbers them absolutely.
    """

    def __init__(
        self,
        the_plan: Plan,
        processor: Processor,
        big_endian: bool,
        first_pids: dict[int, int] | None = None,
    ) -> None:
        self._processor = processor
        self._big_endian = big_endian
        self._lists = {daq.number: daq for daq in the_plan.lists}
        self._by_pid: dict[int, tuple[DaqList, int]] = {}
        if processor.id_field == ID_ABSOLUTE:
            for daq in the_plan.lists:
                first = (first_pids or {}).get(daq.number)
                if first is None:
                    raise DaqError(f"no first PID for DAQ list {daq.number}")
                for index in range(len(daq.odts)):
                    self._by_pid[first + index] = (daq, index)
        #: The last timestamp of each list, for its ODTs after the first.
        self._times: dict[int, float] = {}
        self._wrap = 1 << (8 * processor.timestamp_size) if processor.timestamp_size else 0
        self._raw: dict[int, int] = {}
        self._rolls: dict[int, int] = {}
        #: How many packets came flagged as following a lost cycle.
        self.overloads = 0

    def _which(self, packet: bytes) -> tuple[DaqList, int] | None:
        field = self._processor.id_field
        if field == ID_ABSOLUTE:
            return self._by_pid.get(packet[0])
        if field == ID_RELATIVE_BYTE:
            number = packet[1]
        else:
            offset = 2 if field == ID_RELATIVE_WORD_ALIGNED else 1
            number = struct.unpack_from(_word(self._big_endian), packet, offset)[0]
        daq = self._lists.get(number)
        if daq is None or packet[0] >= len(daq.odts):
            return None
        return daq, packet[0]

    def decode(self, packet: bytes) -> Sample | None:
        """The values in one packet, or None for one that is not this plan's."""
        # Which PIDs are packets is the engine's to say: CCP's go up to 0xFD.
        if not packet or len(packet) < self._processor.id_size:
            return None
        if self._processor.overload_msb and packet[0] & OVERLOAD_BIT:
            # A cycle before this one was lost; this packet is still good.
            self.overloads += 1
            packet = bytes([packet[0] & ~OVERLOAD_BIT & 0xFF]) + packet[1:]
        found = self._which(packet)
        if found is None:
            return None
        daq, index = found
        at = self._processor.id_size
        if daq.timestamp and index == 0:
            size = self._processor.timestamp_size
            if len(packet) < at + size:
                return None
            raw = int.from_bytes(packet[at : at + size], "big" if self._big_endian else "little")
            # A counter of one, two or four bytes starts again from 0, the
            # one-byte kind every quarter of a second at a millisecond a
            # tick: counted, so that time goes on rising.
            last = self._raw.get(daq.number)
            if last is not None and raw < last:
                self._rolls[daq.number] = self._rolls.get(daq.number, 0) + 1
            self._raw[daq.number] = raw
            ticks = raw + self._rolls.get(daq.number, 0) * self._wrap
            self._times[daq.number] = ticks * self._processor.timestamp_tick
            at += size
        odt = daq.odts[index]
        if len(packet) < at + odt.used:
            return None  # cut short: better nothing than a wrong value
        values = {key: packet[at + offset : at + offset + size] for key, offset, size in odt.slots}
        return Sample(daq.number, index, self._times.get(daq.number), values)
