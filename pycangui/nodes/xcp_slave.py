# SPDX-License-Identifier: MIT-0
#
# A starting point, copied into your workspace for you to change. It is
# yours to edit, keep private or give away: pycangui claims nothing in it
# and asks for no credit, so what you write here needs nobody's permission.
"""An XCP slave: a block of memory the XCP pane can read and calibrate.

The example of a node that does *both* halves -- it answers commands in
``on_frame`` like the UDS server, and moves its measurements in ``poll`` like
the CANopen device -- which is what a real calibration slave does.

XCP is a memory protocol: the master says "give me four bytes from this
address", and the A2L says which address a named measurement lives at. So
this node is a ``bytearray`` and a command handler, and the addresses below
are the ones in ``resources/demo.a2l``.

Calibration is locked until a seed and key exchange, which is the usual
arrangement: reading a slave is one thing and writing new constants into a
running controller is quite another. Flashing is locked the same way, by its
own resource, PGM.

From 0x4000 up the memory behaves like flash: PROGRAM_CLEAR erases it to
FF, and PROGRAM can only turn ones into zeros, so writing over what was not
erased first leaves a mixture -- which a read back or a checksum then shows.
BUILD_CHECKSUM answers with CRC-32. GET_PGM_PROCESSOR_INFO and
GET_SECTOR_INFO say the two sectors resources/demo.a2l has, names and all;
PROGRAM_PREPARE lets a flash driver be downloaded from 0x3000 with PGM
unlocked; and PROGRAM_FORMAT takes one user-defined encryption, every byte
inverted, which the slave undoes as it programs. PROGRAM_VERIFY checks the
header, or a CRC-32 sent it.

Large transfers go in blocks, as a slave that has to move maps and flash
images quickly offers: one UPLOAD is answered in as many packets as its
count takes (slave block mode), and one DOWNLOAD or PROGRAM may be followed
by DOWNLOAD_NEXT or PROGRAM_NEXT packets, only the last of them answered
(master block mode). CONNECT says the first; GET_COMM_MODE_INFO and
PROGRAM_START say the second, and how many packets a block may be.

The constants, from 0x2000, are one segment with two calibration pages, as
resources/demo.a2l says: page 0 the working page, page 1 a reference copy
of how they shipped, which may be read but not written. The ECU works from
one page and the master reads and writes one, and SET_CAL_PAGE moves
either; COPY_CAL_PAGE puts the reference back over the working page.

SET_REQUEST stores the calibration in the slave's non-volatile memory, as a
moment's work: GET_STATUS says it is still storing until it is done, and an
EV_STORE_CAL event says it has. The segment can be frozen first, and then
the page the master is on is stored as page 0, which the ECU starts on.
``ecu_state_change`` is the ECU changing state and losing what the master set
up, for GET_STATUS to say so.

Measurements can also be sent by the slave itself, in DAQ lists: the master
says once which addresses it wants on which event, and the slave sends them
every time the event happens, with its own timestamp. Two events, every 10 ms
and every 100 ms. ``DAQ_DYNAMIC`` says which kind of DAQ it has: dynamic, where
the master makes the lists (FREE_DAQ, ALLOC_DAQ, ALLOC_ODT, ALLOC_ODT_ENTRY),
or static, two lists of its own -- the second tied to the 100 ms event -- that
the master clears and fills in.

XCP on CAN has no standard identifiers -- every project picks a pair -- so
these are pycangui's own.

To make it yours: point pycangui at your A2L, change the ids, and lay your
measurements out where your A2L says they are.
"""

from __future__ import annotations

import copy
import math
import struct
import time
import zlib

from pycangui import resources

NAME = "XCP slave"
DESCRIPTION = (
    "A calibratable memory with flash and two calibration pages: connect, upload, unlock, "
    "download, program, in blocks, and DAQ lists."
)
#: How often ``poll`` runs: the 10 ms event's rate.
RATE_HZ = 100

COMMAND_ID = 0x7A0
RESPONSE_ID = 0x7A1
#: Where GET_SLAVE_ID is sent to find every slave on the bus.
BROADCAST_ID = 0x7A2
#: XCP on CAN's own commands, under one code: GET_SLAVE_ID is one of them.
TRANSPORT_LAYER_CMD = 0xF2
GET_SLAVE_ID = 0xFF
#: GET_VERSION, under the level 1 command code: protocol 1.5, transport 1.5.
LEVEL_1_CMD = 0xC0
GET_VERSION = 0x00
VERSION = bytes([1, 5, 1, 5])
EV_SESSION_TERMINATED = 0x07

#: Command codes, from the ASAM XCP standard.
CONNECT = 0xFF
DISCONNECT = 0xFE
GET_STATUS = 0xFD
SYNCH = 0xFC
GET_COMM_MODE_INFO = 0xFB
GET_ID = 0xFA
SET_REQUEST = 0xF9
GET_SEED = 0xF8
UNLOCK = 0xF7
SET_MTA = 0xF6
UPLOAD = 0xF5
SHORT_UPLOAD = 0xF4
BUILD_CHECKSUM = 0xF3
DOWNLOAD = 0xF0
DOWNLOAD_NEXT = 0xEF
SHORT_DOWNLOAD = 0xED
MODIFY_BITS = 0xEC
SET_CAL_PAGE = 0xEB
GET_CAL_PAGE = 0xEA
GET_PAG_PROCESSOR_INFO = 0xE9
GET_SEGMENT_INFO = 0xE8
GET_PAGE_INFO = 0xE7
SET_SEGMENT_MODE = 0xE6
GET_SEGMENT_MODE = 0xE5
COPY_CAL_PAGE = 0xE4
PROGRAM_START = 0xD2
PROGRAM_CLEAR = 0xD1
PROGRAM = 0xD0
PROGRAM_RESET = 0xCF
GET_PGM_PROCESSOR_INFO = 0xCE
GET_SECTOR_INFO = 0xCD
PROGRAM_PREPARE = 0xCC
PROGRAM_FORMAT = 0xCB
PROGRAM_NEXT = 0xCA
PROGRAM_VERIFY = 0xC8
CLEAR_DAQ_LIST = 0xE3
SET_DAQ_PTR = 0xE2
WRITE_DAQ = 0xE1
SET_DAQ_LIST_MODE = 0xE0
START_STOP_DAQ_LIST = 0xDE
START_STOP_SYNCH = 0xDD
GET_DAQ_CLOCK = 0xDC
GET_DAQ_PROCESSOR_INFO = 0xDA
GET_DAQ_RESOLUTION_INFO = 0xD9
GET_DAQ_LIST_INFO = 0xD8
GET_DAQ_EVENT_INFO = 0xD7
FREE_DAQ = 0xD6
ALLOC_DAQ = 0xD5
ALLOC_ODT = 0xD4
ALLOC_ODT_ENTRY = 0xD3

POSITIVE = 0xFF
ERROR = 0xFE
ERR_CMD_SYNCH = 0x00
ERR_CMD_UNKNOWN = 0x20
ERR_OUT_OF_RANGE = 0x22
ERR_WRITE_PROTECTED = 0x23
ERR_ACCESS_LOCKED = 0x25
ERR_PAGE_NOT_VALID = 0x26
ERR_MODE_NOT_VALID = 0x27
ERR_SEGMENT_NOT_VALID = 0x28
ERR_GENERIC = 0x31
ERR_VERIFY = 0x32
ERR_SEQUENCE = 0x29
ERR_ACCESS_DENIED = 0x24
ERR_DAQ_ACTIVE = 0x11
ERR_DAQ_CONFIG = 0x2A
EVENT = 0xFD
EV_STORE_CAL = 0x03
EV_ECU_STATE_CHANGE = 0x0C
EV_RESUME_MODE = 0x00
EV_CLEAR_DAQ = 0x01
EV_STORE_DAQ = 0x02
EV_DAQ_OVERLOAD = 0x06

#: GET_STATUS's session bits, and SET_REQUEST's.
SESSION_STORE_CAL = 0x01
SESSION_CAL_LOST = 0x02
SESSION_DAQ_LOST = 0x10
SESSION_DAQ_RUNNING = 0x40
SESSION_RESUME = 0x80
REQUEST_STORE_CAL = 0x01
REQUEST_STORE_DAQ_NO_RESUME = 0x02
REQUEST_STORE_DAQ_RESUME = 0x04
REQUEST_CLEAR_DAQ = 0x08
REQUEST_CLEAR_CAL_LOST = 0x10
REQUEST_CLEAR_DAQ_LOST = 0x20
#: How long storing the calibration takes.
STORE_TIME = 0.05
#: GET_PAG_PROCESSOR_INFO's PAG_PROPERTIES, and a segment's mode: frozen.
FREEZE_SUPPORTED = 0x01
FREEZE = 0x01

#: CONNECT's communication mode: slave block mode (an UPLOAD answered in
#: several packets), and GET_COMM_MODE_INFO answered.
SLAVE_BLOCK_MODE = 0x40
OPTIONAL_INFO = 0x80
#: Master block mode, in GET_COMM_MODE_INFO and PROGRAM_START: a DOWNLOAD or a
#: PROGRAM taken in several packets, at most MAX_BS of them.
MASTER_BLOCK_MODE = 0x01
MAX_BS = 32
#: The most bytes in one packet: CAN's eight.
MAX_CTO = 8

#: Which resources are protected. Bit 0 is calibration, so a master has to
#: unlock before it may write anything; bit 4 is programming.
RESOURCE_CAL = 0x01
RESOURCE_PGM = 0x10
#: DAQ, which this slave offers to anybody: measuring is not writing.
RESOURCE_DAQ = 0x04
#: The checksum BUILD_CHECKSUM makes, by its XCP number: CRC-32.
CHECKSUM_CRC_32 = 0x09

MEMORY_BYTES = 0x8000
#: Flash: erased by PROGRAM_CLEAR, written by PROGRAM. resources/demo.a2l
#: lists it, in two sectors.
FLASH_START = 0x4000
FLASH_END = 0x8000
ENGINE_SPEED = 0x1000  # a measurement: poll() moves it
BATTERY_MV = 0x1002
COOLANT_C = 0x1004
SPEED_LIMIT = 0x2000  # characteristics: the master writes these
IDLE_TARGET = 0x2002
#: The calibration segment: where the constants are, in two pages -- 0 the
#: working page, 1 the reference, which the master may not write.
SEGMENT_START = 0x2000
SEGMENT_BYTES = 0x1000
WORKING, REFERENCE = 0, 1
#: GET_CAL_PAGE's and SET_CAL_PAGE's mode: the ECU's page, the master's, and
#: (setting) every segment.
PAGE_ECU, PAGE_XCP, PAGE_ALL = 0x01, 0x02, 0x80
#: GET_PAGE_INFO: who may use a page -- the ECU, the master reading, the
#: master writing, each with or without the other on it.
PAGE_READ_ONLY = 0x0F
PAGE_READ_WRITE = 0x3F

#: The seed handed out, and the key is every byte inverted. A real slave
#: keeps a secret and an algorithm; this shows that the exchange happens.
SEED = bytes([0xA5, 0x5A, 0x12, 0x34])

#: The software's identity, where resources/demo.a2l's MOD_PAR says it is
#: (EPK and ADDR_EPK). The XCP pane reads it on connecting and says if the
#: A2L was made for something else.
EPK_ADDRESS = 0x0F00
#: What GET_ID says the slave's A2L is called, kept where the master is
#: pointed to upload it from.
A2L_NAME_ADDRESS = 0x0F40
A2L_NAME = b"demo"
EPK = b"pycangui demo 1.0"

#: What else GET_ID answers: a line of text, the EPK, and the A2L file
#: itself, which is uploaded from where GET_ID points the MTA. Neither the
#: file nor a sector's name is in the memory: both are uploaded from a window
#: above it, at IDENT_ADDRESS, which holds whatever was asked for last.
IDENT_TEXT = b"pycangui demo XCP slave"
A2L_FILE = resources.path("demo.a2l")
IDENT_ADDRESS = 0x10000

#: The flash sectors, as resources/demo.a2l's PGM block has them: name,
#: address, length, then the order each is erased in and programmed in.
#: The header is erased first and written last.
SECTORS = ((b"application", 0x4000, 0x3000, 1, 0), (b"header", 0x7000, 0x1000, 0, 1))
#: GET_PGM_PROCESSOR_INFO's PGM_PROPERTIES: absolute addresses only.
PGM_ABSOLUTE = 0x01
#: PROGRAM_VERIFY, the slave's own check: run, its routine finds the header
#: valid (it starts VALID); sent a value, that is the CRC-32 of the code
#: areas (the application sector, verification type 2) or of the whole flash
#: (type 4). There are no calibration areas in the flash, so type 1 is refused.
HEADER_MARK = b"VALID"
VERIFY_CODE, VERIFY_ALL = 0x0002, 0x0004

#: Where a flash driver may be put, after PROGRAM_PREPARE: RAM nothing else uses.
DRIVER_START = 0x3000
DRIVER_END = 0x4000
#: The one encryption PROGRAM_FORMAT takes, a user-defined one: every byte
#: inverted, which shows that the slave, not the master, undoes it.
INVERTED = 0x80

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

#: DAQ: dynamic, where the master makes the lists, or static, the two below.
DAQ_DYNAMIC = True
#: The most lists a master may make, on a dynamic slave.
MAX_DAQ_DYNAMIC = 4
#: A dynamic slave's own list, before the master's: list 0, predefined, which
#: the master can neither make nor change, only start. Its one ODT carries
#: the engine speed and the battery voltage, as resources/demo.a2l's
#: PREDEFINED block says: what is in it is the A2L's to say, not the slave's.
MIN_DAQ = 1
PREDEFINED_ODTS = (((ENGINE_SPEED, 2), (BATTERY_MV, 2)),)
#: A static slave's lists: its most ODTs, its most entries in one, and the
#: event it is tied to (None for any).
STATIC_LISTS = ((3, 7, None), (2, 7, 1))
#: The events: (name, how many polls apart, cycle and unit as XCP gives them).
#: Unit 6 is milliseconds.
EVENTS = ((b"10 ms", 1, 10, 6), (b"100 ms", 10, 100, 6))
#: Where an event's name is put for the master to UPLOAD.
EVENT_NAME_ADDRESS = 0x0F80
#: The timestamp: four bytes, in microseconds (XCP's unit 3).
TIMESTAMP_BYTES = 4
TIMESTAMP_UNIT = 3
#: SET_DAQ_LIST_MODE's timestamp bit.
MODE_TIMESTAMP = 0x10
#: The largest one entry may be: a whole packet after its PID.
MAX_ENTRY = MAX_CTO - 1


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
    memory[A2L_NAME_ADDRESS : A2L_NAME_ADDRESS + len(A2L_NAME)] = A2L_NAME
    memory[PART_NUMBER : PART_NUMBER + len(PART_NUMBER_TEXT)] = PART_NUMBER_TEXT
    _tables(memory, "<")
    struct.pack_into("<H", memory, BATTERY_MV, 1320)  # 13.20 V
    struct.pack_into("<h", memory, COOLANT_C, 90)
    struct.pack_into("<H", memory, SPEED_LIMIT, 6500)
    struct.pack_into("<H", memory, IDLE_TARGET, 850)
    node.state.memory = memory
    # Both pages start the same; the one the master is on is kept in memory,
    # where everything reads and writes it, and the other one here.
    node.state.pages = [bytes(memory[SEGMENT_START : SEGMENT_START + SEGMENT_BYTES])] * 2
    node.state.ecu_page = WORKING
    node.state.xcp_page = WORKING
    #: What the non-volatile memory holds of the segment: page 0 as it was
    #: last stored, which the ECU would start on.
    node.state.stored = node.state.pages[WORKING]
    #: When a store asked for is done, or None; the segment frozen; and the
    #: session's lost-setup bits.
    node.state.store_due = None
    node.state.frozen = False
    node.state.lost = 0
    node.state.connected = False
    node.state.unlocked = 0  # the resources unlocked, as bits
    #: The resources protected by the seed and key: add RESOURCE_DAQ to have
    #: DAQ locked too.
    node.state.protected = RESOURCE_CAL | RESOURCE_PGM
    node.state.asked = 0  # the resource the last seed was for
    node.state.programming = False
    node.state.mta = 0
    #: What the window at IDENT_ADDRESS holds; where a flash driver may now
    #: be downloaded, after PROGRAM_PREPARE; and PROGRAM_FORMAT's methods.
    node.state.ident = b""
    node.state.prepared = None
    node.state.format = (0, 0, 0, 0)
    node.state.polls = 0
    #: Elements still to come in a DOWNLOAD or PROGRAM block, and which.
    node.state.block = 0
    node.state.block_command = None
    node.state.daq_dynamic = DAQ_DYNAMIC
    _free_daq(node)
    node.state.started = time.monotonic()
    #: The DAQ lists stored in the non-volatile memory, or None: the
    #: session configuration ID, whether they start at power-up, and the
    #: lists themselves. And whether lists started so are running.
    node.state.stored_daq = None
    node.state.resumed = False


def power_up(node) -> None:
    """The ECU is switched off and on again. The session and any lists the
    master made are gone; lists stored are set up again, and those stored to
    resume are started, with EV_RESUME_MODE saying which configuration they
    are, before any master has connected."""
    node.state.connected = False
    node.state.unlocked = 0
    node.state.lost = 0
    node.state.resumed = False
    _free_daq(node)
    stored = node.state.stored_daq
    if stored is None:
        return
    for number, daq in copy.deepcopy(stored["lists"]).items():
        node.state.daq[number] = daq
    node.state.daq_allocated = True
    if stored["resume"]:
        for number in stored["lists"]:
            node.state.daq[number]["running"] = True
        node.state.resumed = True
        node.send(
            RESPONSE_ID,
            bytes([EVENT, EV_RESUME_MODE])
            + struct.pack("<H", stored["id"])
            + struct.pack("<I", _ticks(node)),
        )


def end_session(node) -> None:
    """The slave ends the session itself, and says so with an event."""
    if node.state.connected:
        node.state.connected = False
        node.send(RESPONSE_ID, bytes([EVENT, EV_SESSION_TERMINATED]))


def ecu_state_change(node) -> None:
    """The ECU changes state: the master's DAQ lists and page setup are lost,
    GET_STATUS says so, and an event says to ask."""
    _free_daq(node)
    node.state.lost |= SESSION_CAL_LOST | SESSION_DAQ_LOST
    if node.state.connected:
        node.send(RESPONSE_ID, bytes([EVENT, EV_ECU_STATE_CHANGE]))


def daq_overload(node) -> None:
    """The slave could not send a DAQ cycle in time, and says so with an event."""
    if node.state.connected:
        node.send(RESPONSE_ID, bytes([EVENT, EV_DAQ_OVERLOAD]))


#: What the Simulated nodes dialog offers to do to the slave while it runs.
ACTIONS = {
    "Power cycle": power_up,
    "Change ECU state": ecu_state_change,
    "End the session": end_session,
    "Lose a DAQ cycle": daq_overload,
}


def _session(node) -> bytes | list[bytes]:
    """GET_STATUS: the session, then which resources are still protected. A
    store that is due is finished first, and the event saying so sent."""
    done = node.state.store_due is not None and time.monotonic() >= node.state.store_due
    if done:
        node.state.store_due = None
        if node.state.frozen:  # the page the master is on, as page 0
            _keep(node, WORKING, _page(node, node.state.xcp_page))
        node.state.stored = _page(node, WORKING)
    flags = node.state.lost
    flags |= SESSION_STORE_CAL if node.state.store_due is not None else 0
    flags |= SESSION_DAQ_RUNNING if any(d["running"] for d in node.state.daq.values()) else 0
    flags |= SESSION_RESUME if node.state.resumed else 0
    locked = node.state.protected & ~node.state.unlocked
    stored = node.state.stored_daq
    config = struct.pack("<H", stored["id"] if stored else 0)
    status = bytes([POSITIVE, flags, locked, 0x00]) + config
    return [bytes([EVENT, EV_STORE_CAL]), status] if done else status


def _request(node, data: bytes) -> bytes | list[bytes]:
    """SET_REQUEST: store the calibration, store the selected DAQ lists with
    the configuration ID or clear those stored, or clear a lost-setup bit.
    Storing the lists is done at once, and the event sent after the answer."""
    mode = data[1] if len(data) > 1 else 0
    if mode & 0xC0 or (mode & REQUEST_STORE_DAQ_NO_RESUME and mode & REQUEST_STORE_DAQ_RESUME):
        return bytes([ERROR, ERR_OUT_OF_RANGE])
    events = []
    if mode & (REQUEST_STORE_DAQ_NO_RESUME | REQUEST_STORE_DAQ_RESUME):
        chosen = {n: d for n, d in node.state.daq.items() if d["selected"]}
        if not chosen or len(data) < 4:
            return bytes([ERROR, ERR_DAQ_CONFIG])
        kept = copy.deepcopy(chosen)
        for daq in chosen.values():
            daq["selected"] = False
        for daq in kept.values():
            daq["selected"] = daq["running"] = False
        node.state.stored_daq = {
            "id": _word(data, 2),
            "resume": bool(mode & REQUEST_STORE_DAQ_RESUME),
            "lists": kept,
        }
        events.append(bytes([EVENT, EV_STORE_DAQ]))
    if mode & REQUEST_CLEAR_DAQ:
        node.state.stored_daq = None
        events.append(bytes([EVENT, EV_CLEAR_DAQ]))
    if mode & REQUEST_CLEAR_CAL_LOST:
        node.state.lost &= ~SESSION_CAL_LOST
    if mode & REQUEST_CLEAR_DAQ_LOST:
        node.state.lost &= ~SESSION_DAQ_LOST
    if mode & REQUEST_STORE_CAL:
        node.state.store_due = time.monotonic() + STORE_TIME
    return [bytes([POSITIVE]), *events] if events else bytes([POSITIVE])


def _free_daq(node) -> None:
    """No lists running, and on a dynamic slave none at all. Each list is a
    dict: its ODTs, each a list of (address, size); its event; whether it
    timestamps; whether it is selected and running; its first PID."""
    node.state.daq_pointer = None
    if node.state.daq_dynamic:
        own = _empty_list(len(PREDEFINED_ODTS))
        own["odts"] = [list(entries) for entries in PREDEFINED_ODTS]
        own["predefined"] = True
        node.state.daq = {0: own}
        node.state.daq_allocated = False
    else:
        node.state.daq = {
            number: _empty_list(max_odt, fixed)
            for number, (max_odt, _e, fixed) in enumerate(STATIC_LISTS)
        }


def _empty_list(odts: int, event: int | None = None) -> dict:
    return {
        "odts": [[] for _ in range(odts)],
        "sizes": [None] * odts,  # entries allocated in each ODT; None, as many as fit
        "event": event if event is not None else 0,
        "timestamp": False,
        "prescaler": 1,
        "selected": False,
        "running": False,
        "first_pid": 0,
        "predefined": False,
    }


def poll(node, *, ctx):
    """Move the measurements, so the XCP pane has something that changes.

    A slave whose values never move cannot tell you whether the tool is
    reading the right address or simply reading zero.
    """
    node.state.polls += 1
    rpm = 800 + 3000 * (1 + math.sin(node.state.polls / 200)) / 2
    struct.pack_into("<H", node.state.memory, ENGINE_SPEED, int(rpm))
    _send_daq(node)


def _ticks(node) -> int:
    """The slave's clock in microseconds, as its timestamps carry it."""
    elapsed = int((time.monotonic() - node.state.started) * 1_000_000)
    return elapsed & ((1 << (8 * TIMESTAMP_BYTES)) - 1)


def _send_daq(node) -> None:
    """Each running list whose event has come round sends its ODTs: the PID,
    the timestamp in the first where asked for, and the entries' bytes."""
    stamp = struct.pack("<I", _ticks(node))
    for number in sorted(node.state.daq):
        daq = node.state.daq[number]
        if not daq["running"]:
            continue
        _name, every, _cycle, _unit = EVENTS[daq["event"]]
        if node.state.polls % (every * daq["prescaler"]):
            continue
        for index, odt in enumerate(daq["odts"]):
            if not odt:
                continue
            packet = bytearray([daq["first_pid"] + index])
            if index == 0 and daq["timestamp"]:
                packet += stamp
            for address, size in odt:
                packet += node.state.memory[address : address + size]
            node.send(RESPONSE_ID, bytes(packet))


def on_frame(node, frame, *, ctx):
    if frame.is_extended_id:
        return
    if frame.arbitration_id == BROADCAST_ID:
        data = bytes(frame.data)
        # GET_SLAVE_ID, identify by echo: answered whether connected or not,
        # with the identifier commands come on, in Intel order.
        if data[:5] == bytes([TRANSPORT_LAYER_CMD, GET_SLAVE_ID]) + b"XCP" and data[5:6] in (
            b"",
            bytes(1),
        ):
            node.send(RESPONSE_ID, bytes([POSITIVE]) + b"XCP" + struct.pack("<I", COMMAND_ID))
        return
    if frame.arbitration_id != COMMAND_ID:
        return
    answer = _handle(node, bytes(frame.data))
    # A block UPLOAD is answered in several packets; the middle of a
    # DOWNLOAD block not at all.
    for packet in answer if isinstance(answer, list) else [answer] if answer else []:
        node.send(RESPONSE_ID, packet)


def _handle(node, data: bytes) -> bytes | list[bytes] | None:
    if not data:
        return None
    command = data[0]
    if node.state.block and command not in (DOWNLOAD_NEXT, PROGRAM_NEXT):
        node.state.block = 0  # a block left unfinished is dropped

    if command == CONNECT:
        node.state.connected = True
        # What the master reads its whole world out of: which resources are
        # protected, the byte order and granularity, then the biggest
        # command and data packets it may use, then the protocol version.
        resources = RESOURCE_CAL | RESOURCE_DAQ | RESOURCE_PGM
        basic = SLAVE_BLOCK_MODE | OPTIONAL_INFO
        return (
            bytes([POSITIVE, resources, basic, MAX_CTO])
            + struct.pack("<H", 8)
            + bytes([0x01, 0x01])
        )

    if command == LEVEL_1_CMD and node.state.connected:
        if len(data) > 1 and data[1] == GET_VERSION:
            return bytes([POSITIVE, 0]) + VERSION
        return bytes([ERROR, ERR_CMD_UNKNOWN])

    if not node.state.connected:
        # Everything else is meaningless before CONNECT, and answering
        # anyway would let a broken master look like a working one.
        return bytes([ERROR, ERR_OUT_OF_RANGE])

    if command == DISCONNECT:
        node.state.connected = False
        node.state.resumed = False
        for daq in node.state.daq.values():  # a master gone measures nothing
            daq["running"] = daq["selected"] = False
        return bytes([POSITIVE])

    if command == SYNCH:
        # The master's way of starting again after an answer went missing. Its
        # answer is an error by its packet, and this one means it worked.
        return bytes([ERROR, ERR_CMD_SYNCH])

    if command == GET_COMM_MODE_INFO:
        # reserved, COMM_MODE_OPTIONAL, reserved, MAX_BS, MIN_ST, QUEUE_SIZE, version
        return bytes([POSITIVE, 0, MASTER_BLOCK_MODE, 0, MAX_BS, 0, 0, 0x10])

    if command == GET_ID:
        # The identification's length, and the MTA pointed at it, for the
        # master to UPLOAD: the A2L's name (type 1) from the memory, the rest
        # from the window above it. Any other type, nothing to say.
        kind = data[1] if len(data) > 1 else 0
        if kind == 1:
            node.state.mta = A2L_NAME_ADDRESS
            return bytes([POSITIVE, 0, 0, 0]) + struct.pack("<I", len(A2L_NAME))
        found = {0: IDENT_TEXT, 4: A2L_FILE.read_bytes() if kind == 4 else b"", 5: EPK}
        node.state.ident = found.get(kind, b"")
        node.state.mta = IDENT_ADDRESS
        return bytes([POSITIVE, 0, 0, 0]) + struct.pack("<I", len(node.state.ident))

    if command == GET_STATUS:
        return _session(node)

    if command == SET_REQUEST:
        return _request(node, data)

    if command == GET_SEED:
        # A master that names no resource is taken to mean calibration,
        # which is what this slave unlocked for anybody before it had PGM.
        node.state.asked = (data[2] if len(data) > 2 else 0) or RESOURCE_CAL
        if not node.state.protected & node.state.asked & ~node.state.unlocked:
            return bytes([POSITIVE, 0])  # no seed: it is not locked
        return bytes([POSITIVE, len(SEED), *SEED])

    if command == UNLOCK:
        key = data[2 : 2 + data[1]]
        if key != bytes(b ^ 0xFF for b in SEED):
            return bytes([ERROR, ERR_ACCESS_DENIED])
        node.state.unlocked |= node.state.asked
        # What is still protected.
        return bytes([POSITIVE, node.state.protected & ~node.state.unlocked])

    if command == SET_MTA:
        node.state.mta = struct.unpack("<I", data[4:8])[0]
        node.state.format = (0, 0, 0, 0)  # a format lasts until the MTA is set
        return bytes([POSITIVE])

    if command == SHORT_UPLOAD:
        count = data[1]
        address = struct.unpack("<I", data[4:8])[0]
        return bytes([POSITIVE]) + bytes(node.state.memory[address : address + count])

    if command == UPLOAD:
        # As many packets as the count takes: slave block mode.
        count = data[1]
        at = node.state.mta
        if at >= IDENT_ADDRESS:
            chunk = node.state.ident[at - IDENT_ADDRESS : at - IDENT_ADDRESS + count]
            chunk = chunk.ljust(count, bytes(1))
        else:
            chunk = bytes(node.state.memory[at : at + count])
        node.state.mta += count
        most = MAX_CTO - 1
        return [bytes([POSITIVE]) + chunk[at : at + most] for at in range(0, count, most)]

    if command in (DOWNLOAD, DOWNLOAD_NEXT):
        if not node.state.unlocked & RESOURCE_CAL and node.state.prepared is None:
            # The reason the seed exists: writing constants into a running
            # controller is not the same as reading one.
            return bytes([ERROR, ERR_ACCESS_LOCKED])
        if node.state.prepared is not None and node.state.unlocked & RESOURCE_PGM:
            start, end = node.state.prepared
            if start <= node.state.mta < end:
                # A flash driver, after PROGRAM_PREPARE: PGM unlocked is enough.
                return _take(node, data, DOWNLOAD, lambda at, piece: _store(node, at, piece))
        if node.state.xcp_page == REFERENCE and _in_segment(node.state.mta, MAX_CTO - 2):
            node.state.block = 0
            return bytes([ERROR, ERR_WRITE_PROTECTED])
        return _take(node, data, DOWNLOAD, lambda at, piece: _store(node, at, piece))

    if command in (SHORT_DOWNLOAD, MODIFY_BITS):
        return _write_at_once(node, command, data)

    if command == BUILD_CHECKSUM:
        size = struct.unpack("<I", data[4:8])[0]
        start = node.state.mta
        if start + size > len(node.state.memory):
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        crc = zlib.crc32(bytes(node.state.memory[start : start + size])) & 0xFFFFFFFF
        node.state.mta += size
        return bytes([POSITIVE, CHECKSUM_CRC_32, 0, 0]) + struct.pack("<I", crc)

    if command in (
        GET_PAG_PROCESSOR_INFO,
        GET_SEGMENT_INFO,
        GET_PAGE_INFO,
        GET_CAL_PAGE,
        SET_CAL_PAGE,
        COPY_CAL_PAGE,
        GET_SEGMENT_MODE,
        SET_SEGMENT_MODE,
    ):
        return _paging(node, command, data)

    if CLEAR_DAQ_LIST >= command >= ALLOC_ODT_ENTRY:
        return _daq(node, command, data)

    return _programming(node, command, data)


def _word(data: bytes, at: int) -> int:
    return struct.unpack_from("<H", data, at)[0]


def _daq(node, command: int, data: bytes) -> bytes:
    """The DAQ commands: describing the processor and the events, making or
    clearing lists, filling them in, and starting and stopping them."""
    lists = node.state.daq
    if node.state.protected & ~node.state.unlocked & RESOURCE_DAQ:
        return bytes([ERROR, ERR_ACCESS_LOCKED])
    if command == GET_DAQ_PROCESSOR_INFO:
        dynamic = node.state.daq_dynamic
        # Dynamic or not; prescalers; resume mode; timestamps.
        properties = (0x01 if dynamic else 0x00) | 0x02 | 0x04 | 0x10
        max_daq = MIN_DAQ + MAX_DAQ_DYNAMIC if dynamic else len(STATIC_LISTS)
        # MAX_DAQ, MAX_EVENT_CHANNEL, MIN_DAQ (the predefined lists), and the
        # key byte: absolute ODT numbers, one byte of PID.
        first = MIN_DAQ if dynamic else 0
        return (
            bytes([POSITIVE, properties])
            + struct.pack("<HH", max_daq, len(EVENTS))
            + bytes([first, 0])
        )

    if command == GET_DAQ_RESOLUTION_INFO:
        # Granularity and largest entry, the same for STIM, then the
        # timestamp's size and unit, and the ticks in one count.
        mode = TIMESTAMP_BYTES | TIMESTAMP_UNIT << 4
        return bytes([POSITIVE, 1, MAX_ENTRY, 1, MAX_ENTRY, mode]) + struct.pack("<H", 1)

    if command == GET_DAQ_EVENT_INFO:
        channel = _word(data, 2)
        if channel >= len(EVENTS):
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        name, _every, cycle, unit = EVENTS[channel]
        node.state.memory[EVENT_NAME_ADDRESS : EVENT_NAME_ADDRESS + len(name)] = name
        node.state.mta = EVENT_NAME_ADDRESS
        # Properties (DAQ), most lists on it, name length, cycle, unit, priority.
        return bytes([POSITIVE, 0x04, 0xFF, len(name), cycle, unit, 0])

    if command == GET_DAQ_LIST_INFO:
        number = _word(data, 2)
        if node.state.daq_dynamic:
            return bytes([ERROR, ERR_CMD_UNKNOWN])  # a dynamic slave's lists are the master's
        if number >= len(STATIC_LISTS):
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        max_odt, max_entries, fixed = STATIC_LISTS[number]
        properties = 0x04 | (0x02 if fixed is not None else 0)  # DAQ; event fixed
        return bytes([POSITIVE, properties, max_odt, max_entries]) + struct.pack("<H", fixed or 0)

    if command == GET_DAQ_CLOCK:
        return bytes([POSITIVE, 0, 0, 0]) + struct.pack("<I", _ticks(node))

    if command == START_STOP_SYNCH:
        mode = data[1]
        if mode == 0:
            node.state.resumed = False
        for daq in lists.values():
            if mode == 0:  # stop every list
                daq["running"] = daq["selected"] = False
            elif daq["selected"]:
                daq["running"] = mode == 1  # 1 starts the selected, 2 stops them
                daq["selected"] = False
        return bytes([POSITIVE])

    if command == START_STOP_DAQ_LIST:
        number = _word(data, 2)
        if number not in lists:
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        daq = lists[number]
        # Numbered across every list in order: absolute ODT numbers.
        daq["first_pid"] = sum(len(lists[n]["odts"]) for n in sorted(lists) if n < number)
        mode = data[1]
        if mode == 2:
            daq["selected"] = True
        else:
            daq["running"] = mode == 1
        return bytes([POSITIVE, daq["first_pid"]])

    if any(daq["running"] for daq in lists.values()):
        # Changing a list's set-up while lists run would send half of each.
        return bytes([ERROR, ERR_DAQ_ACTIVE])

    if command in (FREE_DAQ, ALLOC_DAQ, ALLOC_ODT, ALLOC_ODT_ENTRY):
        if not node.state.daq_dynamic:
            return bytes([ERROR, ERR_CMD_UNKNOWN])
        return _allocate(node, command, data)

    if command in (CLEAR_DAQ_LIST, SET_DAQ_PTR):
        number = _word(data, 2)
        if number in lists and lists[number]["predefined"]:
            return bytes([ERROR, ERR_WRITE_PROTECTED])  # the slave's own, as it is

    if command == CLEAR_DAQ_LIST:
        number = _word(data, 2)
        if number not in lists:
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        for odt in lists[number]["odts"]:
            odt.clear()
        return bytes([POSITIVE])

    if command == SET_DAQ_PTR:
        number, odt, entry = _word(data, 2), data[4], data[5]
        if number not in lists or odt >= len(lists[number]["odts"]):
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        node.state.daq_pointer = [number, odt, entry]
        del lists[number]["odts"][odt][entry:]  # written from here on
        return bytes([POSITIVE])

    if command == WRITE_DAQ:
        if node.state.daq_pointer is None:
            return bytes([ERROR, ERR_SEQUENCE])
        number, odt, entry = node.state.daq_pointer
        daq = lists[number]
        size, address = data[2], struct.unpack_from("<I", data, 4)[0]
        entries = daq["odts"][odt]
        most = daq["sizes"][odt]
        if most is None:  # a static list's ODT, as many as it allows
            most = STATIC_LISTS[number][1] if not node.state.daq_dynamic else 0
        room = MAX_CTO - 1 - (TIMESTAMP_BYTES if odt == 0 else 0)
        used = sum(s for _a, s in entries)
        if entry >= most or size > MAX_ENTRY or used + size > room:
            return bytes([ERROR, ERR_DAQ_CONFIG])
        if address + size > len(node.state.memory):
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        entries.append((address, size))
        node.state.daq_pointer[2] += 1
        return bytes([POSITIVE])

    if command == SET_DAQ_LIST_MODE:
        mode, number, event = data[1], _word(data, 2), _word(data, 4)
        if number not in lists or event >= len(EVENTS):
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        fixed = None if node.state.daq_dynamic else STATIC_LISTS[number][2]
        if fixed is not None and event != fixed:
            return bytes([ERROR, ERR_DAQ_CONFIG])
        lists[number]["event"] = event
        lists[number]["timestamp"] = bool(mode & MODE_TIMESTAMP)
        # Sent every this many times the event happens; 0 is taken as 1.
        lists[number]["prescaler"] = max(1, data[6]) if len(data) > 6 else 1
        return bytes([POSITIVE])

    return bytes([ERROR, ERR_CMD_UNKNOWN])


def _allocate(node, command: int, data: bytes) -> bytes:
    """A dynamic slave's lists, made by the master in the standard's order:
    FREE_DAQ, ALLOC_DAQ, every ALLOC_ODT, then every ALLOC_ODT_ENTRY."""
    lists = node.state.daq
    if command == FREE_DAQ:
        _free_daq(node)
        return bytes([POSITIVE])
    if command == ALLOC_DAQ:
        count = _word(data, 2)
        made = len(lists) > MIN_DAQ
        if made or count > MAX_DAQ_DYNAMIC:
            return bytes([ERROR, ERR_SEQUENCE if made else ERR_OUT_OF_RANGE])
        for number in range(MIN_DAQ, MIN_DAQ + count):  # numbered after the predefined
            lists[number] = _empty_list(0)
        return bytes([POSITIVE])
    number = _word(data, 2)
    if number not in lists or lists[number]["predefined"]:
        return bytes([ERROR, ERR_OUT_OF_RANGE])
    daq = lists[number]
    if command == ALLOC_ODT:
        if daq["odts"] or any(s is not None for d in lists.values() for s in d["sizes"]):
            return bytes([ERROR, ERR_SEQUENCE])  # an ODT after the entries began
        daq["odts"] = [[] for _ in range(data[4])]
        daq["sizes"] = [None] * data[4]
        return bytes([POSITIVE])
    # ALLOC_ODT_ENTRY
    odt, count = data[4], data[5]
    if odt >= len(daq["odts"]):
        return bytes([ERROR, ERR_OUT_OF_RANGE])
    daq["sizes"][odt] = count
    return bytes([POSITIVE])


def _in_segment(at: int, size: int) -> bool:
    return at < SEGMENT_START + SEGMENT_BYTES and at + size > SEGMENT_START


def _page(node, number: int) -> bytes:
    """A page's bytes: the master's from memory, where it is being written."""
    if number == node.state.xcp_page:
        return bytes(node.state.memory[SEGMENT_START : SEGMENT_START + SEGMENT_BYTES])
    return node.state.pages[number]


def _keep(node, number: int, data: bytes) -> None:
    node.state.pages[number] = data
    if number == node.state.xcp_page:
        node.state.memory[SEGMENT_START : SEGMENT_START + SEGMENT_BYTES] = data


def _paging(node, command: int, data: bytes) -> bytes:
    """The calibration page commands, for the one segment and its two pages."""
    if command == GET_PAG_PROCESSOR_INFO:
        return bytes([POSITIVE, 1, FREEZE_SUPPORTED])  # MAX_SEGMENT, PAG_PROPERTIES

    if command in (GET_SEGMENT_MODE, SET_SEGMENT_MODE):
        segment = data[2] if len(data) > 2 else 0xFF
        if segment != 0:
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        if command == SET_SEGMENT_MODE:
            node.state.frozen = bool(data[1] & FREEZE)
            return bytes([POSITIVE])
        return bytes([POSITIVE, 0, FREEZE if node.state.frozen else 0])  # reserved, mode

    if command == GET_SEGMENT_INFO:
        mode, segment, info = data[1], data[2], data[3]
        if segment != 0:
            return bytes([ERROR, ERR_SEGMENT_NOT_VALID])
        if mode == 0:  # where it is (info 0) and how long (info 1)
            value = SEGMENT_BYTES if info else SEGMENT_START
            return bytes([POSITIVE, 0, 0, 0]) + struct.pack("<I", value)
        # MAX_PAGES, ADDRESS_EXTENSION, MAX_MAPPING, compression, encryption
        return bytes([POSITIVE, 2, 0, 0, 0, 0])

    if command == GET_PAGE_INFO:
        segment, page = data[2], data[3]
        if segment != 0 or page > REFERENCE:
            return bytes([ERROR, ERR_PAGE_NOT_VALID])
        access = PAGE_READ_ONLY if page == REFERENCE else PAGE_READ_WRITE
        return bytes([POSITIVE, access, 0])  # PAGE_PROPERTIES, INIT_SEGMENT

    if command == GET_CAL_PAGE:
        mode, segment = data[1], data[2]
        if segment != 0:
            return bytes([ERROR, ERR_SEGMENT_NOT_VALID])
        if mode not in (PAGE_ECU, PAGE_XCP):
            return bytes([ERROR, ERR_MODE_NOT_VALID])
        page = node.state.ecu_page if mode == PAGE_ECU else node.state.xcp_page
        return bytes([POSITIVE, 0, 0, page])

    if command == SET_CAL_PAGE:
        mode, segment, page = data[1], data[2], data[3]
        if segment != 0 and not mode & PAGE_ALL:
            return bytes([ERROR, ERR_SEGMENT_NOT_VALID])
        if page > REFERENCE:
            return bytes([ERROR, ERR_PAGE_NOT_VALID])
        if not mode & (PAGE_ECU | PAGE_XCP):
            return bytes([ERROR, ERR_MODE_NOT_VALID])
        if mode & PAGE_ECU:
            node.state.ecu_page = page
        if mode & PAGE_XCP and page != node.state.xcp_page:
            # What the master wrote stays on the page it wrote it to.
            node.state.pages[node.state.xcp_page] = _page(node, node.state.xcp_page)
            node.state.xcp_page = page
            _keep(node, page, node.state.pages[page])
        return bytes([POSITIVE])

    # COPY_CAL_PAGE: source segment and page, then target segment and page.
    if not node.state.unlocked & RESOURCE_CAL:
        return bytes([ERROR, ERR_ACCESS_LOCKED])
    if data[1] != 0 or data[3] != 0:
        return bytes([ERROR, ERR_SEGMENT_NOT_VALID])
    source, target = data[2], data[4]
    if max(source, target) > REFERENCE:
        return bytes([ERROR, ERR_PAGE_NOT_VALID])
    if target == REFERENCE:
        return bytes([ERROR, ERR_WRITE_PROTECTED])
    _keep(node, target, _page(node, source))
    return bytes([POSITIVE])


def _write_at_once(node, command: int, data: bytes) -> bytes:
    """SHORT_DOWNLOAD, the address in the command; or MODIFY_BITS, which
    clears and toggles bits of the 32-bit value at the MTA in one step: the
    masks a word wide, moved up by the shift."""
    if not node.state.unlocked & RESOURCE_CAL:
        return bytes([ERROR, ERR_ACCESS_LOCKED])
    if command == SHORT_DOWNLOAD:
        count, at = data[1], struct.unpack_from("<I", data, 4)[0]
        piece = data[8 : 8 + count]
        if count > MAX_CTO - 8 or len(piece) < count:
            return bytes([ERROR, ERR_OUT_OF_RANGE])
    else:
        at, piece = node.state.mta, bytes(4)
    if at + len(piece) > len(node.state.memory):
        return bytes([ERROR, ERR_OUT_OF_RANGE])
    if node.state.xcp_page == REFERENCE and _in_segment(at, len(piece)):
        return bytes([ERROR, ERR_WRITE_PROTECTED])
    if command == SHORT_DOWNLOAD:
        _store(node, at, piece)
        node.state.mta = at + count
        return bytes([POSITIVE])
    shift, keep, toggle = data[1], _word(data, 2), _word(data, 4)
    value = struct.unpack_from("<I", node.state.memory, at)[0]
    value = ((value & ~((~keep & 0xFFFF) << shift)) ^ (toggle << shift)) & 0xFFFFFFFF
    _store(node, at, struct.pack("<I", value))
    return bytes([POSITIVE])


def _store(node, at: int, piece: bytes) -> None:
    node.state.memory[at : at + len(piece)] = piece


def _take(node, data: bytes, first: int, write) -> bytes | None:
    """One packet of a DOWNLOAD or a PROGRAM, alone or in a block.

    The first packet's count is the whole block's, in elements; each packet
    after it, a ..._NEXT, says how many are still to come, which is how a
    lost packet is noticed. Only the packet that ends the block is answered.
    """
    count = data[1]
    if data[0] != first and count != node.state.block:
        node.state.block = 0
        return bytes([ERROR, ERR_SEQUENCE])  # not the packet that was due
    piece = data[2 : 2 + min(count, MAX_CTO - 2)]
    write(node.state.mta, piece)
    node.state.mta += len(piece)
    node.state.block = count - len(piece)
    return None if node.state.block else bytes([POSITIVE])


def _programming(node, command: int, data: bytes) -> bytes:
    """PROGRAM_START, then clear, program and reset: flashing.

    Unlocking PGM comes first, and PROGRAM_START before anything else, as a
    real bootloader insists.
    """
    if command == GET_PGM_PROCESSOR_INFO:
        return bytes([POSITIVE, PGM_ABSOLUTE, len(SECTORS)])

    if command == GET_SECTOR_INFO:
        mode, number = data[1], data[2]
        if number >= len(SECTORS) or mode > 2:
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        name, address, size, clear, program = SECTORS[number]
        if mode == 2:
            # The name's length, and the MTA pointed at it in the window.
            node.state.ident = name
            node.state.mta = IDENT_ADDRESS
            return bytes([POSITIVE, len(name)])
        # Clear and program sequence numbers, the method, then what was asked.
        info = address if mode == 0 else size
        return bytes([POSITIVE, clear, program, 0]) + struct.pack("<I", info)

    if command == PROGRAM_PREPARE:
        if not node.state.unlocked & RESOURCE_PGM:
            return bytes([ERROR, ERR_ACCESS_LOCKED])
        start, size = node.state.mta, _word(data, 2)
        if start < DRIVER_START or start + size > DRIVER_END:
            return bytes([ERROR, ERR_GENERIC])  # not memory code may go in
        node.state.prepared = (start, start + size)
        return bytes([POSITIVE])

    if command == PROGRAM_START:
        if not node.state.unlocked & RESOURCE_PGM:
            return bytes([ERROR, ERR_ACCESS_LOCKED])
        node.state.programming = True
        # reserved, COMM_MODE_PGM, MAX_CTO_PGM, MAX_BS_PGM, MIN_ST_PGM, QUEUE_SIZE_PGM
        return bytes([POSITIVE, 0x00, MASTER_BLOCK_MODE, MAX_CTO, MAX_BS, 0x00, 0x00])

    if command not in (
        PROGRAM_CLEAR,
        PROGRAM,
        PROGRAM_NEXT,
        PROGRAM_RESET,
        PROGRAM_FORMAT,
        PROGRAM_VERIFY,
    ):
        return bytes([ERROR, ERR_CMD_UNKNOWN])
    if not node.state.programming:
        return bytes([ERROR, ERR_SEQUENCE])

    if command == PROGRAM_VERIFY:
        mode, kind = data[1], _word(data, 2)
        value = struct.unpack_from("<I", data, 4)[0]
        memory = node.state.memory
        if mode == 0:
            header = SECTORS[1][1]
            good = memory[header : header + len(HEADER_MARK)] == HEADER_MARK
        elif kind in (VERIFY_CODE, VERIFY_ALL):
            _name, start, size, *_orders = SECTORS[0]
            end = start + size if kind == VERIFY_CODE else FLASH_END
            good = zlib.crc32(bytes(memory[start:end])) & 0xFFFFFFFF == value
        else:
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        return bytes([POSITIVE] if good else [ERROR, ERR_VERIFY])

    if command == PROGRAM_FORMAT:
        # Compression, encryption, programming method, access method: the
        # only one taken that is not the default is inverted bytes.
        wanted = tuple(data[1:5])
        if wanted not in ((0, 0, 0, 0), (0, INVERTED, 0, 0)):
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        node.state.format = wanted
        return bytes([POSITIVE])

    if command == PROGRAM_CLEAR:
        size = struct.unpack("<I", data[4:8])[0]
        start = node.state.mta
        if start < FLASH_START or start + size > FLASH_END:
            return bytes([ERROR, ERR_OUT_OF_RANGE])
        node.state.memory[start : start + size] = b"\xff" * size
        return bytes([POSITIVE])

    if command in (PROGRAM, PROGRAM_NEXT):
        count = data[1]
        if count == 0 and command == PROGRAM:
            return bytes([POSITIVE])  # the end of a memory segment
        start = node.state.mta
        if start < FLASH_START or start + min(count, MAX_CTO - 2) > FLASH_END:
            node.state.block = 0
            return bytes([ERROR, ERR_OUT_OF_RANGE])

        inverted = node.state.format[1] == INVERTED

        def burn(at: int, piece: bytes) -> None:
            if inverted:
                piece = bytes(b ^ 0xFF for b in piece)  # decrypted, as the slave alone can
            # Flash only turns ones into zeros: what was not erased stays mixed.
            for offset, byte in enumerate(piece):
                node.state.memory[at + offset] &= byte

        return _take(node, data, PROGRAM, burn)

    # PROGRAM_RESET: the session ends, and with it every unlock.
    node.state.programming = False
    node.state.prepared = None
    node.state.connected = False
    node.state.unlocked = 0
    return bytes([POSITIVE])
