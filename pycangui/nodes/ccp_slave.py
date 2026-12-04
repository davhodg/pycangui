# SPDX-License-Identifier: MIT-0
#
# A starting point, copied into your workspace for you to change. It is
# yours to edit, keep private or give away: pycangui claims nothing in it
# and asks for no credit, so what you write here needs nobody's permission.
"""A CCP slave: the same calibratable memory, in the protocol XCP replaced.

Worth having beside ``xcp_slave`` for two reasons. Plenty of controllers in
service speak CCP and nothing else, so this is what somebody testing against
one can practise on; and it is what proves the calibration pane really is
protocol-agnostic, since the same pane reads the same A2L through a different
engine.

Three things differ from the XCP slave, and they are the three things that
differ in the protocol: a station address, so several controllers can share
one pair of identifiers; a counter in every command, echoed in the answer;
and addresses in Motorola order. Everything else -- a block of memory, a
seed and key before anything may be written -- is the same job.

It has the same flash from 0x4000 up: CLEAR_MEMORY erases it to FF, and
PROGRAM can only turn ones into zeros. CCP leaves the checksum algorithm to
the ECU; this one's BUILD_CHKSUM is a 16-bit sum of the bytes, XCP's ADD_12.

Its constants have two calibration pages, as resources/demo.a2l's
DEFINED_PAGES says: the working page where they are, from 0x2000, and a
read-only reference copy of it from 0x3000. CCP knows a page by where it
starts: SELECT_CAL_PAGE makes the page at the MTA the one the ECU works
from, GET_ACTIVE_CAL_PAGE says which that is, and MOVE copies from MTA 0 to
MTA 1 -- the reference over the working page, to start again. DNLOAD_6 and
PROGRAM_6 write six bytes a frame rather than five.

It has three DAQ lists of its own, as a CCP slave does, on two event
channels: 1 every 10 ms and 2 every 100 ms, which resources/demo.a2l's
RASTERs name, since CCP has no way to ask. Lists 0 and 1 run at one rate
each, as its QP_BLOBs say, and refuse the other; list 2 runs at either.
GET_DAQ_SIZE says how many ODTs
a list has and its first PID, and clears it; SET_DAQ_PTR and WRITE_DAQ fill
it in an element at a time; START_STOP prepares it on an event, and
START_STOP_ALL starts every prepared list at once. Each ODT goes out as its
PID and up to seven bytes, with no timestamp: CCP has none.

To make it yours: change the identifiers and the station address, point
pycangui at your A2L, and lay the memory out where that A2L says.
"""

from __future__ import annotations

import math
import struct

NAME = "CCP slave"
DESCRIPTION = (
    "A calibratable memory with flash and two calibration pages, over CCP: "
    "upload, unlock, download, program."
)
#: A hundred times a second, so the 10 ms event has a tick to happen on.
RATE_HZ = 100

#: CCP fixes no identifiers either, so these are pycangui's own, and chosen
#: not to collide with the XCP slave's so both can run at once.
COMMAND_ID = 0x7B0
RESPONSE_ID = 0x7B1
#: Which controller these identifiers are talking to. A master that asks for
#: another station is answered by that one, not this.
STATION = 0x0001

#: Command codes, from the ASAM CCP standard.
CONNECT = 0x01
SET_MTA = 0x02
DNLOAD = 0x03
UPLOAD = 0x04
DISCONNECT = 0x07
BUILD_CHKSUM = 0x0E
SHORT_UP = 0x0F
CLEAR_MEMORY = 0x10
GET_SEED = 0x12
UNLOCK = 0x13
PROGRAM = 0x18
GET_ACTIVE_CAL_PAGE = 0x09
SELECT_CAL_PAGE = 0x11
MOVE = 0x19
PROGRAM_6 = 0x22
DNLOAD_6 = 0x23
START_STOP = 0x06
START_STOP_ALL = 0x08
GET_DAQ_SIZE = 0x14
SET_DAQ_PTR = 0x15
WRITE_DAQ = 0x16

#: The DAQ lists, each its number of ODTs; their PIDs follow on from each
#: other's, from 0.
DAQ_LISTS = (4, 4, 2)
#: The event channels, each every how many polls: 10 ms and 100 ms.
EVENTS = {1: 1, 2: 10}
#: The lists that run on one event channel only, as resources/demo.a2l's
#: QP_BLOBs say: list 0 at 10 ms, list 1 at 100 ms. List 2 runs on either.
TIED = {0: 1, 1: 2}
#: What one packet carries after its PID.
ODT_BYTES = 7

#: Resources, as CCP numbers them: calibration, DAQ and programming.
RESOURCE_CAL = 0x01
RESOURCE_DAQ = 0x02
RESOURCE_PGM = 0x40

#: Every answer is a command return message: this, a return code, then the
#: counter the command carried.
RETURN = 0xFF
ACKNOWLEDGE = 0x00
ERR_UNKNOWN = 0x30
ERR_SYNTAX = 0x31
ERR_OUT_OF_RANGE = 0x32
ERR_ACCESS_DENIED = 0x33
ERR_ACCESS_LOCKED = 0x35
ERR_NOT_AVAILABLE = 0x36

MEMORY_BYTES = 0x8000
FLASH_START = 0x4000
FLASH_END = 0x8000
ENGINE_SPEED = 0x1000  # a measurement: poll() moves it
BATTERY_MV = 0x1002
COOLANT_C = 0x1004
SPEED_LIMIT = 0x2000  # characteristics: the master writes these
IDLE_TARGET = 0x2002
#: The calibration pages: where each starts, and how long both are. The
#: reference page is read-only.
WORKING_PAGE = 0x2000
REFERENCE_PAGE = 0x3000
PAGE_BYTES = 0x1000

#: The seed handed out, and the key is every byte inverted -- the same
#: arrangement as the XCP slave, so one hook answers for both.
SEED = bytes([0xA5, 0x5A, 0x12, 0x34])

#: CCP is a Motorola-order protocol, so the values in memory are written
#: big-endian: an A2L for a CCP slave says so, and reading them the other
#: way round is the classic first mistake.
ORDER = ">"

#: The software's identity, where resources/demo.a2l's MOD_PAR says it is
#: (EPK and ADDR_EPK). The XCP pane reads it on connecting and says if the
#: A2L was made for something else.
EPK_ADDRESS = 0x0F00
EPK = b"pycangui demo 1.0"

#: A curve and a map, where resources/demo.a2l says they are. The curve
#: keeps its number of points first, then the points, then the values; the
#: map's speeds are an AXIS_PTS of their own, and its values go row by row,
#: a row being the five speeds at one load.
IDLE_CURVE = 0x2100
IDLE_TEMPS = (-20, 0, 20, 40, 60, 80)
IDLE_RPM = (1400, 1200, 1000, 900, 850, 850)
SPEED_AXIS = 0x2200
SPEEDS = (800, 2000, 3500, 5000, 6500)
IGNITION_MAP = 0x2300
#: A curve normalised by another (resources/demo.a2l's IdleTrim, a
#: CURVE_AXIS): the places along it for four coolant temperatures, in
#: hundredths, then its four trims in rpm.
TRIM_PLACE = 0x2500
TRIM_TEMPS = (-20, 10, 40, 80)
TRIM_PLACES = (0, 100, 200, 300)
IDLE_TRIM = 0x2600
IDLE_TRIMS = (60, 30, 0, -20)
#: A cuboid (resources/demo.a2l's IgnitionCorrection): three speeds by two
#: loads by two temperatures, a map for each temperature, row by row.
IGNITION_CORRECTION = 0x2800
CORRECTION_SIZES = (3, 2, 2)


def correction(speed: int, load: int, temperature: int) -> int:
    """IgnitionCorrection's value, in half degrees, at those places."""
    return 2 * speed + 4 * load - 6 * temperature


#: The part number, as text where resources/demo.a2l's PartNumber says.
PART_NUMBER = 0x2400
PART_NUMBER_TEXT = b"PCG-DEMO-0001"


def _tables(memory: bytearray, order: str) -> None:
    """Lay out the curve and the map, in this slave's byte order."""
    memory[IDLE_CURVE] = len(IDLE_TEMPS)
    struct.pack_into(f"{order}6h", memory, IDLE_CURVE + 2, *IDLE_TEMPS)
    struct.pack_into(f"{order}6H", memory, IDLE_CURVE + 14, *IDLE_RPM)
    struct.pack_into(f"{order}5H", memory, SPEED_AXIS, *SPEEDS)
    for load in range(5):
        for speed in range(5):
            degrees = 8 + 6 * speed - 2 * load  # stored in half degrees
            struct.pack_into("b", memory, IGNITION_MAP + 5 * load + speed, degrees * 2)
    struct.pack_into(f"{order}4h", memory, TRIM_PLACE, *TRIM_TEMPS)
    struct.pack_into(f"{order}4H", memory, TRIM_PLACE + 8, *TRIM_PLACES)
    struct.pack_into("4b", memory, IDLE_TRIM, *IDLE_TRIMS)
    across, down, deep = CORRECTION_SIZES
    for z in range(deep):
        for y in range(down):
            for x in range(across):
                at = IGNITION_CORRECTION + (z * down + y) * across + x
                struct.pack_into("b", memory, at, correction(x, y, z))


def start(node, *, ctx):
    memory = bytearray(MEMORY_BYTES)
    memory[FLASH_START:FLASH_END] = b"\xff" * (FLASH_END - FLASH_START)  # erased
    memory[EPK_ADDRESS : EPK_ADDRESS + len(EPK)] = EPK
    memory[PART_NUMBER : PART_NUMBER + len(PART_NUMBER_TEXT)] = PART_NUMBER_TEXT
    _tables(memory, ORDER)
    struct.pack_into(f"{ORDER}H", memory, BATTERY_MV, 1320)  # 13.20 V
    struct.pack_into(f"{ORDER}h", memory, COOLANT_C, 90)
    struct.pack_into(f"{ORDER}H", memory, SPEED_LIMIT, 6500)
    struct.pack_into(f"{ORDER}H", memory, IDLE_TARGET, 850)
    # The reference page: the constants as they shipped.
    memory[REFERENCE_PAGE : REFERENCE_PAGE + PAGE_BYTES] = memory[
        WORKING_PAGE : WORKING_PAGE + PAGE_BYTES
    ]
    node.state.memory = memory
    node.state.active = WORKING_PAGE  # the page the ECU works from
    node.state.mta1 = 0  # where MOVE copies to
    node.state.connected = False
    node.state.unlocked = 0  # the resources unlocked, as bits
    #: The resources protected by the seed and key: add RESOURCE_DAQ to have
    #: DAQ locked too.
    node.state.protected = RESOURCE_CAL | RESOURCE_PGM
    node.state.asked = 0  # the resource the last seed was for
    node.state.mta = 0
    node.state.polls = 0
    _clear_daq(node)


def _clear_daq(node) -> None:
    """Every list empty and stopped, as on power-up."""
    node.state.daq = {number: _empty_list(number) for number in range(len(DAQ_LISTS))}
    node.state.daq_ptr = None


def _empty_list(number: int) -> dict:
    return {
        "odts": [[None] * ODT_BYTES for _ in range(DAQ_LISTS[number])],
        "first_pid": sum(DAQ_LISTS[:number]),
        "event": None,
        "last": 0,
        "prescaler": 1,
        "prepared": False,
        "running": False,
    }


def poll(node, *, ctx):
    """Move the measurements, so there is something that changes to read."""
    node.state.polls += 1
    rpm = 800 + 3000 * (1 + math.sin(node.state.polls / 200)) / 2
    struct.pack_into(f"{ORDER}H", node.state.memory, ENGINE_SPEED, int(rpm))
    _send_daq(node)


def _send_daq(node) -> None:
    """Each running list whose event has come round sends its ODTs up to the
    last one asked for: the PID, then the elements' bytes one after another."""
    for number in sorted(node.state.daq):
        daq = node.state.daq[number]
        if not daq["running"] or node.state.polls % (EVENTS[daq["event"]] * daq["prescaler"]):
            continue
        for index in range(daq["last"] + 1):
            packet = bytearray([daq["first_pid"] + index])
            for element in daq["odts"][index]:
                if element is not None:
                    address, size = element
                    packet += node.state.memory[address : address + size]
            node.send(RESPONSE_ID, bytes(packet))


def on_frame(node, frame, *, ctx):
    if frame.arbitration_id != COMMAND_ID or frame.is_extended_id:
        return
    if (answer := _handle(node, bytes(frame.data))) is not None:
        node.send(RESPONSE_ID, answer)


def _answer(code: int, counter: int, payload: bytes = b"") -> bytes:
    """A command return message: the code, the counter back, then the data."""
    return (bytes([RETURN, code, counter]) + payload).ljust(8, b"\x00")[:8]


def _handle(node, data: bytes) -> bytes | None:
    if len(data) < 2:
        return None
    command, counter = data[0], data[1]
    body = data[2:]

    if command == CONNECT:
        # Little-endian, the one place CCP is not Motorola order. A master
        # asking for another station is talking to a different controller,
        # and this one says nothing at all rather than answering for it.
        if len(body) < 2 or struct.unpack("<H", body[:2])[0] != STATION:
            return None
        node.state.connected = True
        return _answer(ACKNOWLEDGE, counter)

    if not node.state.connected:
        return _answer(ERR_NOT_AVAILABLE, counter)

    if command == DISCONNECT:
        # Byte 0 says whether this ends the session or is a pause. A pause
        # keeps the unlock, which is what a master reconnecting expects.
        if body and body[0]:
            node.state.unlocked = 0
        for daq in node.state.daq.values():
            daq["running"] = daq["prepared"] = False
        node.state.connected = False
        return _answer(ACKNOWLEDGE, counter)

    if command == GET_SEED:
        node.state.asked = (body[0] if body else 0) or RESOURCE_CAL
        protected = 1 if node.state.protected & node.state.asked & ~node.state.unlocked else 0
        return _answer(ACKNOWLEDGE, counter, bytes([protected, *SEED]))

    if command == UNLOCK:
        if body[:4] != bytes(b ^ 0xFF for b in SEED):
            return _answer(ERR_ACCESS_DENIED, counter)
        node.state.unlocked |= node.state.asked
        return _answer(ACKNOWLEDGE, counter, bytes([node.state.unlocked]))

    if command == SET_MTA:
        if len(body) < 6 or body[0] > 1:
            return _answer(ERR_SYNTAX, counter)
        # MTA 0 for everything, MTA 1 for where MOVE copies to.
        if body[0]:
            node.state.mta1 = struct.unpack(">I", body[2:6])[0]
        else:
            node.state.mta = struct.unpack(">I", body[2:6])[0]
        return _answer(ACKNOWLEDGE, counter)

    if command == SHORT_UP:
        size, address = body[0], struct.unpack(">I", body[2:6])[0]
        if address + size > len(node.state.memory):
            return _answer(ERR_OUT_OF_RANGE, counter)
        return _answer(ACKNOWLEDGE, counter, bytes(node.state.memory[address : address + size]))

    if command == UPLOAD:
        size = body[0]
        chunk = bytes(node.state.memory[node.state.mta : node.state.mta + size])
        node.state.mta += size
        return _answer(ACKNOWLEDGE, counter, chunk)

    if command in (DNLOAD, DNLOAD_6):
        if not node.state.unlocked & RESOURCE_CAL:
            # The reason the seed exists: writing constants into a running
            # controller is not the same as reading one.
            return _answer(ERR_ACCESS_LOCKED, counter)
        # DNLOAD says how many bytes; DNLOAD_6 is always six, and has room
        # for them because it does not say.
        data = body[1 : 1 + body[0]] if command == DNLOAD else body[:6]
        if _read_only(node.state.mta, len(data)):
            return _answer(ERR_ACCESS_DENIED, counter)
        node.state.memory[node.state.mta : node.state.mta + len(data)] = data
        node.state.mta += len(data)
        return _answer(ACKNOWLEDGE, counter, struct.pack(">I", node.state.mta)[:4])

    if command == GET_ACTIVE_CAL_PAGE:
        # The address extension and the address the active page starts at.
        return _answer(ACKNOWLEDGE, counter, bytes([0]) + struct.pack(">I", node.state.active))

    if command == SELECT_CAL_PAGE:
        if node.state.mta not in (WORKING_PAGE, REFERENCE_PAGE):
            return _answer(ERR_OUT_OF_RANGE, counter)
        node.state.active = node.state.mta
        return _answer(ACKNOWLEDGE, counter)

    if command == MOVE:
        if not node.state.unlocked & RESOURCE_CAL:
            return _answer(ERR_ACCESS_LOCKED, counter)
        size, start, end = struct.unpack(">I", body[:4])[0], node.state.mta, node.state.mta1
        if max(start, end) + size > len(node.state.memory):
            return _answer(ERR_OUT_OF_RANGE, counter)
        if _read_only(end, size):
            return _answer(ERR_ACCESS_DENIED, counter)
        node.state.memory[end : end + size] = node.state.memory[start : start + size]
        return _answer(ACKNOWLEDGE, counter)

    if command == BUILD_CHKSUM:
        size, start = struct.unpack(">I", body[:4])[0], node.state.mta
        if start + size > len(node.state.memory):
            return _answer(ERR_OUT_OF_RANGE, counter)
        total = sum(node.state.memory[start : start + size]) & 0xFFFF
        return _answer(ACKNOWLEDGE, counter, bytes([2]) + struct.pack(">H", total))

    if command in (CLEAR_MEMORY, PROGRAM, PROGRAM_6):
        return _flash(node, command, counter, body)

    if command in (GET_DAQ_SIZE, SET_DAQ_PTR, WRITE_DAQ, START_STOP, START_STOP_ALL):
        return _daq(node, command, counter, body)

    return _answer(ERR_UNKNOWN, counter)


def _daq(node, command: int, counter: int, body: bytes) -> bytes:
    """The DAQ commands: a list sized and cleared, filled, prepared, started."""
    if node.state.protected & ~node.state.unlocked & RESOURCE_DAQ:
        return _answer(ERR_ACCESS_LOCKED, counter)
    if command == START_STOP_ALL:
        for daq in node.state.daq.values():
            # Start every prepared list, or stop every one.
            daq["running"] = bool(body[0]) and daq["prepared"]
            daq["prepared"] = daq["prepared"] and not body[0]
        return _answer(ACKNOWLEDGE, counter)

    if command == WRITE_DAQ:
        if node.state.daq_ptr is None:
            return _answer(ERR_SYNTAX, counter)
        number, odt, element = node.state.daq_ptr
        size, address = body[0], struct.unpack(">I", body[2:6])[0]
        if size not in (1, 2, 4) or address + size > len(node.state.memory):
            return _answer(ERR_OUT_OF_RANGE, counter)
        elements = node.state.daq[number]["odts"][odt]
        elements[element] = (address, size)
        if sum(e[1] for e in elements if e is not None) > ODT_BYTES:
            elements[element] = None
            return _answer(ERR_OUT_OF_RANGE, counter)  # more than a packet holds
        return _answer(ACKNOWLEDGE, counter)

    number = body[0] if command != START_STOP else body[1]
    if number not in node.state.daq:
        if command == GET_DAQ_SIZE:
            return _answer(ACKNOWLEDGE, counter, bytes([0, 0]))  # no such list
        return _answer(ERR_OUT_OF_RANGE, counter)
    daq = node.state.daq[number]

    if command == GET_DAQ_SIZE:
        node.state.daq[number] = daq = _empty_list(number)  # cleared and stopped
        return _answer(ACKNOWLEDGE, counter, bytes([len(daq["odts"]), daq["first_pid"]]))

    if command == SET_DAQ_PTR:
        odt, element = body[1], body[2]
        if odt >= len(daq["odts"]) or element >= ODT_BYTES:
            return _answer(ERR_OUT_OF_RANGE, counter)
        node.state.daq_ptr = (number, odt, element)
        return _answer(ACKNOWLEDGE, counter)

    # START_STOP: mode, list, last ODT, event channel, prescaler.
    mode, last, event = body[0], body[2], body[3]
    if mode == 0:
        daq["running"] = daq["prepared"] = False
        return _answer(ACKNOWLEDGE, counter)
    if last >= len(daq["odts"]) or event not in EVENTS:
        return _answer(ERR_OUT_OF_RANGE, counter)
    if TIED.get(number, event) != event:
        return _answer(ERR_OUT_OF_RANGE, counter)  # this list runs at another rate
    every = max(1, struct.unpack(">H", body[4:6])[0])  # 0 is taken as 1
    daq.update(last=last, event=event, prescaler=every, prepared=mode == 2, running=mode == 1)
    return _answer(ACKNOWLEDGE, counter)


def _read_only(at: int, size: int) -> bool:
    """Whether any of these bytes are the reference page's."""
    return at < REFERENCE_PAGE + PAGE_BYTES and at + size > REFERENCE_PAGE


def _flash(node, command: int, counter: int, body: bytes) -> bytes:
    """CLEAR_MEMORY and PROGRAM, both once PGM is unlocked."""
    if not node.state.unlocked & RESOURCE_PGM:
        return _answer(ERR_ACCESS_LOCKED, counter)
    start = node.state.mta
    if command == CLEAR_MEMORY:
        size = struct.unpack(">I", body[:4])[0]
        if start < FLASH_START or start + size > FLASH_END:
            return _answer(ERR_OUT_OF_RANGE, counter)
        node.state.memory[start : start + size] = b"\xff" * size
        return _answer(ACKNOWLEDGE, counter)
    data = body[1 : 1 + body[0]] if command == PROGRAM else body[:6]
    if start < FLASH_START or start + len(data) > FLASH_END:
        return _answer(ERR_OUT_OF_RANGE, counter)
    # Flash only turns ones into zeros: what was not erased stays mixed.
    for at, byte in enumerate(data):
        node.state.memory[start + at] &= byte
    node.state.mta += len(data)
    return _answer(ACKNOWLEDGE, counter, struct.pack(">I", node.state.mta)[:4])
