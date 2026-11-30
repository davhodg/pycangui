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
BUILD_CHECKSUM answers with CRC-32.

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

XCP on CAN has no standard identifiers -- every project picks a pair -- so
these are pycangui's own.

To make it yours: point pycangui at your A2L, change the ids, and lay your
measurements out where your A2L says they are.
"""

from __future__ import annotations

import math
import struct
import zlib

NAME = "XCP slave"
DESCRIPTION = (
    "A calibratable memory with flash and two calibration pages: connect, upload, unlock, "
    "download, program, in blocks."
)
RATE_HZ = 20

COMMAND_ID = 0x7A0
RESPONSE_ID = 0x7A1

#: Command codes, from the ASAM XCP standard.
CONNECT = 0xFF
DISCONNECT = 0xFE
GET_STATUS = 0xFD
SYNCH = 0xFC
GET_COMM_MODE_INFO = 0xFB
GET_ID = 0xFA
GET_SEED = 0xF8
UNLOCK = 0xF7
SET_MTA = 0xF6
UPLOAD = 0xF5
SHORT_UPLOAD = 0xF4
BUILD_CHECKSUM = 0xF3
DOWNLOAD = 0xF0
DOWNLOAD_NEXT = 0xEF
SET_CAL_PAGE = 0xEB
GET_CAL_PAGE = 0xEA
GET_PAG_PROCESSOR_INFO = 0xE9
GET_SEGMENT_INFO = 0xE8
GET_PAGE_INFO = 0xE7
COPY_CAL_PAGE = 0xE4
PROGRAM_START = 0xD2
PROGRAM_CLEAR = 0xD1
PROGRAM = 0xD0
PROGRAM_RESET = 0xCF
PROGRAM_NEXT = 0xCA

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
ERR_SEQUENCE = 0x29
ERR_ACCESS_DENIED = 0x35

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
    node.state.connected = False
    node.state.unlocked = 0  # the resources unlocked, as bits
    node.state.asked = 0  # the resource the last seed was for
    node.state.programming = False
    node.state.mta = 0
    node.state.polls = 0
    #: Elements still to come in a DOWNLOAD or PROGRAM block, and which.
    node.state.block = 0
    node.state.block_command = None


def poll(node, *, ctx):
    """Move the measurements, so the XCP pane has something that changes.

    A slave whose values never move cannot tell you whether the tool is
    reading the right address or simply reading zero.
    """
    node.state.polls += 1
    rpm = 800 + 3000 * (1 + math.sin(node.state.polls / 40)) / 2
    struct.pack_into("<H", node.state.memory, ENGINE_SPEED, int(rpm))


def on_frame(node, frame, *, ctx):
    if frame.arbitration_id != COMMAND_ID or frame.is_extended_id:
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
        resources = RESOURCE_CAL | RESOURCE_PGM
        basic = SLAVE_BLOCK_MODE | OPTIONAL_INFO
        return (
            bytes([POSITIVE, resources, basic, MAX_CTO])
            + struct.pack("<H", 8)
            + bytes([0x01, 0x01])
        )

    if not node.state.connected:
        # Everything else is meaningless before CONNECT, and answering
        # anyway would let a broken master look like a working one.
        return bytes([ERROR, ERR_OUT_OF_RANGE])

    if command == DISCONNECT:
        node.state.connected = False
        return bytes([POSITIVE])

    if command == SYNCH:
        # The master's way of starting again after an answer went missing. Its
        # answer is an error by its packet, and this one means it worked.
        return bytes([ERROR, ERR_CMD_SYNCH])

    if command == GET_COMM_MODE_INFO:
        # reserved, COMM_MODE_OPTIONAL, reserved, MAX_BS, MIN_ST, QUEUE_SIZE, version
        return bytes([POSITIVE, 0, MASTER_BLOCK_MODE, 0, MAX_BS, 0, 0, 0x10])

    if command == GET_ID:
        # Asked for the A2L's name (type 1): its length, and the MTA pointed at
        # it, for the master to UPLOAD. Anything else, nothing to say.
        if len(data) > 1 and data[1] == 1:
            node.state.mta = A2L_NAME_ADDRESS
            return bytes([POSITIVE, 0, 0, 0]) + struct.pack("<I", len(A2L_NAME))
        return bytes([POSITIVE, 0, 0, 0, 0, 0, 0, 0])

    if command == GET_STATUS:
        # The session, then which resources are still protected.
        locked = (RESOURCE_CAL | RESOURCE_PGM) & ~node.state.unlocked
        return bytes([POSITIVE, 0x00, locked, 0x00, 0x00, 0x00])

    if command == GET_SEED:
        # A master that names no resource is taken to mean calibration,
        # which is what this slave unlocked for anybody before it had PGM.
        node.state.asked = (data[2] if len(data) > 2 else 0) or RESOURCE_CAL
        if node.state.unlocked & node.state.asked:
            return bytes([POSITIVE, 0])  # no seed: it is not locked
        return bytes([POSITIVE, len(SEED), *SEED])

    if command == UNLOCK:
        key = data[2 : 2 + data[1]]
        if key != bytes(b ^ 0xFF for b in SEED):
            return bytes([ERROR, ERR_ACCESS_DENIED])
        node.state.unlocked |= node.state.asked
        # What is still protected.
        return bytes([POSITIVE, (RESOURCE_CAL | RESOURCE_PGM) & ~node.state.unlocked])

    if command == SET_MTA:
        node.state.mta = struct.unpack("<I", data[4:8])[0]
        return bytes([POSITIVE])

    if command == SHORT_UPLOAD:
        count = data[1]
        address = struct.unpack("<I", data[4:8])[0]
        return bytes([POSITIVE]) + bytes(node.state.memory[address : address + count])

    if command == UPLOAD:
        # As many packets as the count takes: slave block mode.
        count = data[1]
        chunk = bytes(node.state.memory[node.state.mta : node.state.mta + count])
        node.state.mta += count
        most = MAX_CTO - 1
        return [bytes([POSITIVE]) + chunk[at : at + most] for at in range(0, count, most)]

    if command in (DOWNLOAD, DOWNLOAD_NEXT):
        if not node.state.unlocked & RESOURCE_CAL:
            # The reason the seed exists: writing constants into a running
            # controller is not the same as reading one.
            return bytes([ERROR, ERR_ACCESS_LOCKED])
        if node.state.xcp_page == REFERENCE and _in_segment(node.state.mta, MAX_CTO - 2):
            node.state.block = 0
            return bytes([ERROR, ERR_WRITE_PROTECTED])
        return _take(node, data, DOWNLOAD, lambda at, piece: _store(node, at, piece))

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
    ):
        return _paging(node, command, data)

    return _programming(node, command, data)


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
        return bytes([POSITIVE, 1, 0x00])  # MAX_SEGMENT, PAG_PROPERTIES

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
    if command == PROGRAM_START:
        if not node.state.unlocked & RESOURCE_PGM:
            return bytes([ERROR, ERR_ACCESS_LOCKED])
        node.state.programming = True
        # reserved, COMM_MODE_PGM, MAX_CTO_PGM, MAX_BS_PGM, MIN_ST_PGM, QUEUE_SIZE_PGM
        return bytes([POSITIVE, 0x00, MASTER_BLOCK_MODE, MAX_CTO, MAX_BS, 0x00, 0x00])

    if command not in (PROGRAM_CLEAR, PROGRAM, PROGRAM_NEXT, PROGRAM_RESET):
        return bytes([ERROR, ERR_CMD_UNKNOWN])
    if not node.state.programming:
        return bytes([ERROR, ERR_SEQUENCE])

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

        def burn(at: int, piece: bytes) -> None:
            # Flash only turns ones into zeros: what was not erased stays mixed.
            for offset, byte in enumerate(piece):
                node.state.memory[at + offset] &= byte

        return _take(node, data, PROGRAM, burn)

    # PROGRAM_RESET: the session ends, and with it every unlock.
    node.state.programming = False
    node.state.connected = False
    node.state.unlocked = 0
    return bytes([POSITIVE])
