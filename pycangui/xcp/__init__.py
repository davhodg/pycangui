# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""XCP on CAN (ASAM MCD-1 XCP), implemented directly on the shared bus.

Only the command/response layer needed for measurement, calibration and
flashing is implemented: CONNECT / DISCONNECT, GET_STATUS, GET_COMM_MODE_INFO, GET_ID,
SYNCH, SET_MTA + UPLOAD / SHORT_UPLOAD, DOWNLOAD and DOWNLOAD_NEXT, GET_SEED / UNLOCK (key
from a hook), BUILD_CHECKSUM, and the programming commands PROGRAM_START, PROGRAM_CLEAR,
PROGRAM, PROGRAM_NEXT and PROGRAM_RESET -- in block mode where the slave offers it --
with GET_PGM_PROCESSOR_INFO, GET_SECTOR_INFO, PROGRAM_PREPARE, PROGRAM_FORMAT and
PROGRAM_VERIFY,
and calibration pages: GET_PAG_PROCESSOR_INFO, GET_SEGMENT_INFO, GET_PAGE_INFO,
GET_CAL_PAGE, SET_CAL_PAGE and COPY_CAL_PAGE.
Measurements are polled with SHORT_UPLOAD into the signal hub; DAQ lists are a later
addition.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

# Command PIDs (master -> slave)
CMD_CONNECT = 0xFF
CMD_DISCONNECT = 0xFE
CMD_GET_STATUS = 0xFD
CMD_SYNCH = 0xFC
CMD_GET_COMM_MODE_INFO = 0xFB
CMD_GET_ID = 0xFA
CMD_SET_REQUEST = 0xF9
CMD_GET_SEED = 0xF8
CMD_UNLOCK = 0xF7
CMD_SET_MTA = 0xF6
CMD_UPLOAD = 0xF5
CMD_SHORT_UPLOAD = 0xF4
CMD_BUILD_CHECKSUM = 0xF3
CMD_DOWNLOAD = 0xF0
CMD_DOWNLOAD_NEXT = 0xEF
CMD_SHORT_DOWNLOAD = 0xED
CMD_MODIFY_BITS = 0xEC
CMD_SET_CAL_PAGE = 0xEB
CMD_GET_CAL_PAGE = 0xEA
CMD_GET_PAG_PROCESSOR_INFO = 0xE9
CMD_GET_SEGMENT_INFO = 0xE8
CMD_GET_PAGE_INFO = 0xE7
CMD_SET_SEGMENT_MODE = 0xE6
CMD_GET_SEGMENT_MODE = 0xE5
CMD_COPY_CAL_PAGE = 0xE4
CMD_PROGRAM_START = 0xD2
CMD_PROGRAM_CLEAR = 0xD1
CMD_PROGRAM = 0xD0
CMD_PROGRAM_RESET = 0xCF
CMD_GET_PGM_PROCESSOR_INFO = 0xCE
CMD_GET_SECTOR_INFO = 0xCD
CMD_PROGRAM_PREPARE = 0xCC
CMD_PROGRAM_FORMAT = 0xCB
CMD_PROGRAM_NEXT = 0xCA
CMD_PROGRAM_VERIFY = 0xC8

#: CONNECT's COMM_MODE_BASIC: the slave sends an UPLOAD's answer in several
#: packets, and it answers GET_COMM_MODE_INFO.
COMM_SLAVE_BLOCK = 0x40
COMM_OPTIONAL = 0x80
#: GET_COMM_MODE_INFO's COMM_MODE_OPTIONAL, and PROGRAM_START's COMM_MODE_PGM:
#: the slave takes a DOWNLOAD (or PROGRAM) in several packets, answering the last.
COMM_MASTER_BLOCK = 0x01

#: SET_CAL_PAGE's and GET_CAL_PAGE's mode: the page the ECU works from, the
#: page the master reads and writes, and (setting only) every segment at once.
PAGE_ECU = 0x01
PAGE_XCP = 0x02
PAGE_ALL = 0x80
#: GET_PAGE_INFO's PAGE_PROPERTIES: the master may write the page, with or
#: without the ECU also using it.
PAGE_XCP_WRITES = 0x30
#: GET_PAG_PROCESSOR_INFO's PAG_PROPERTIES, and SET_SEGMENT_MODE's and
#: GET_SEGMENT_MODE's mode: a segment can be frozen, and is. Storing the
#: calibration saves a frozen segment's page as its page 0, which it starts on.
PAG_FREEZE = 0x01

#: GET_STATUS's session status bits.
SESSION_STORE_CAL = 0x01  # a store of the calibration is still under way
SESSION_CAL_LOST = 0x02  # the slave lost the calibration and page setup
SESSION_STORE_DAQ = 0x04
SESSION_CLEAR_DAQ = 0x08
SESSION_DAQ_LOST = 0x10  # the slave lost the DAQ lists
SESSION_DAQ_RUNNING = 0x40
SESSION_RESUME = 0x80  # sending DAQ lists stored in it, from power-up
#: SET_REQUEST's mode bits.
REQUEST_STORE_CAL = 0x01
#: Store the selected DAQ lists, to be started at power-up (resume) or not.
REQUEST_STORE_DAQ_NO_RESUME = 0x02
REQUEST_STORE_DAQ_RESUME = 0x04
#: Clear the DAQ lists stored in the slave.
REQUEST_CLEAR_DAQ = 0x08
REQUEST_CLEAR_CAL_LOST = 0x10
REQUEST_CLEAR_DAQ_LOST = 0x20

PID_RES = 0xFF  # positive response
PID_ERR = 0xFE
PID_EV = 0xFD  # an event packet
#: The event a slave sends to say a command is taking a while, and to wait.
EV_CMD_PENDING = 0x05
EV_STORE_CAL = 0x03
#: Sent at power-up by a slave starting the DAQ lists stored in it: the
#: session configuration ID they were stored with follows.
EV_RESUME_MODE = 0x00
EV_CLEAR_DAQ = 0x01
EV_STORE_DAQ = 0x02
#: The slave could not send a DAQ cycle in time.
EV_DAQ_OVERLOAD = 0x06
EV_SESSION_TERMINATED = 0x07
EV_ECU_STATE_CHANGE = 0x0C
#: A service request: the slave asks to be reset, or sends some text.
PID_SERV = 0xFC

#: What an event packet's second byte says. A slave may send one at any time,
#: in the middle of a command too: none of them is that command's answer.
EVENT_CODES = {
    0x00: "EV_RESUME_MODE",
    0x01: "EV_CLEAR_DAQ",
    0x02: "EV_STORE_DAQ",
    0x03: "EV_STORE_CAL",
    0x05: "EV_CMD_PENDING",
    0x06: "EV_DAQ_OVERLOAD",
    0x07: "EV_SESSION_TERMINATED",
    0x08: "EV_TIME_SYNC",
    0x09: "EV_STIM_TIMEOUT",
    0x0A: "EV_SLEEP",
    0x0B: "EV_WAKE_UP",
    0x0C: "EV_ECU_STATE_CHANGE",
    0xFE: "EV_USER",
    0xFF: "EV_TRANSPORT",
}

#: The answer to SYNCH: an error by its packet, and the one that means it worked.
ERR_CMD_SYNCH = 0x00
ERR_CMD_BUSY = 0x10
ERR_CMD_UNKNOWN = 0x20
ERR_OUT_OF_RANGE = 0x22
#: The slave cannot reach what was asked for just now, and is asked again
#: later, as for ERR_CMD_BUSY.
ERR_RESOURCE_TEMPORARY_NOT_ACCESSIBLE = 0x33

ERROR_CODES = {
    0x00: "ERR_CMD_SYNCH",
    0x10: "ERR_CMD_BUSY",
    0x11: "ERR_DAQ_ACTIVE",
    0x12: "ERR_PGM_ACTIVE",
    0x20: "ERR_CMD_UNKNOWN",
    0x21: "ERR_CMD_SYNTAX",
    0x22: "ERR_OUT_OF_RANGE",
    0x23: "ERR_WRITE_PROTECTED",
    0x24: "ERR_ACCESS_DENIED",
    0x25: "ERR_ACCESS_LOCKED",
    0x26: "ERR_PAGE_NOT_VALID",
    0x27: "ERR_MODE_NOT_VALID",
    0x28: "ERR_SEGMENT_NOT_VALID",
    0x29: "ERR_SEQUENCE",
    0x2A: "ERR_DAQ_CONFIG",
    0x30: "ERR_MEMORY_OVERFLOW",
    0x31: "ERR_GENERIC",
    0x32: "ERR_VERIFY",
    0x33: "ERR_RESOURCE_TEMPORARY_NOT_ACCESSIBLE",
    0x34: "ERR_SUBCMD_UNKNOWN",
    0x35: "ERR_TIMECORR_STATE_CHANGE",
}

RESOURCE_CAL = 0x01
RESOURCE_DAQ = 0x04
RESOURCE_STIM = 0x08
RESOURCE_PGM = 0x10


@dataclass(frozen=True)
class ConnectInfo:
    resources: int  # RESOURCE_* bits available
    protection: int = 0  # bits still locked (from GET_STATUS)
    big_endian: bool = False
    max_cto: int = 8
    max_dto: int = 8
    #: Bytes in one addressed element: 1, 2 or 4. Sizes in UPLOAD, DOWNLOAD,
    #: PROGRAM and BUILD_CHECKSUM count elements, not bytes.
    granularity: int = 1
    #: Block transfer. The slave answers one UPLOAD with several packets
    #: (slave block mode); it takes one DOWNLOAD as several packets, the rest
    #: DOWNLOAD_NEXT, at most ``max_bs`` of them, ``min_st`` hundreds of
    #: microseconds apart (master block mode).
    slave_block: bool = False
    master_block: bool = False
    max_bs: int = 0
    min_st: int = 0
    #: GET_STATUS's session status on connecting: SESSION_* bits.
    session: int = 0

    @property
    def blocks(self) -> str:
        """Which block modes the slave offers, in words, or ''."""
        modes = [
            name
            for on, name in ((self.slave_block, "upload"), (self.master_block, "download"))
            if on
        ]
        return f"block {' and '.join(modes)}" if modes else ""

    def resource_names(self, bits: int) -> str:
        names = []
        for bit, name in (
            (RESOURCE_CAL, "CAL"),
            (RESOURCE_DAQ, "DAQ"),
            (RESOURCE_STIM, "STIM"),
            (RESOURCE_PGM, "PGM"),
        ):
            if bits & bit:
                names.append(name)
        return "+".join(names) or "none"


@dataclass(frozen=True)
class CalPage:
    """One calibration page: a copy of a segment's constants, of which the
    ECU works from one and the master reads and writes one.

    XCP numbers pages within numbered segments and the slave can say which
    there are; CCP has neither, and knows a page by where it starts, which
    only the A2L's DEFINED_PAGES says.
    """

    segment: int
    number: int
    #: The page's own name: CCP's DEFINED_PAGES gives one, XCP none.
    name: str = ""
    #: The MEMORY_SEGMENT it is a page of, where the A2L says.
    segment_name: str = ""
    address: int | None = None
    size: int = 0
    extension: int = 0
    #: Whether the master may write it: a reference page in flash may not be.
    writable: bool = True
    #: Whether its segment is frozen, so that storing the calibration saves
    #: it as the segment's page 0; None for a segment that cannot be.
    frozen: bool | None = None

    @property
    def shown(self) -> str:
        """How the page is named on screen and in the log."""
        return self.name or f"page {self.number}"


# A2L-style data types -> (struct format char, size)
DATATYPES = {
    "UBYTE": ("B", 1),
    "SBYTE": ("b", 1),
    "UWORD": ("H", 2),
    "SWORD": ("h", 2),
    "ULONG": ("I", 4),
    "SLONG": ("i", 4),
    "A_UINT64": ("Q", 8),
    "A_INT64": ("q", 8),
    "FLOAT16_IEEE": ("e", 2),
    "FLOAT32_IEEE": ("f", 4),
    "FLOAT64_IEEE": ("d", 8),
}


def decode_value(data: bytes, datatype: str, big_endian: bool) -> float:
    fmt, size = DATATYPES[datatype]
    return struct.unpack((">" if big_endian else "<") + fmt, data[:size])[0]


def encode_value(value: float, datatype: str, big_endian: bool) -> bytes:
    fmt = DATATYPES[datatype][0]
    if fmt not in "fd":
        value = round(value)
    return struct.pack((">" if big_endian else "<") + fmt, value)


@dataclass(frozen=True)
class Session:
    """What GET_STATUS says of the session."""

    #: SESSION_* bits.
    flags: int
    #: The resources still locked.
    protection: int = 0
    #: The ECU's state, where it has states.
    state: int = 0
    #: The id the DAQ lists stored in the slave were saved with.
    config_id: int = 0


#: GET_PGM_PROCESSOR_INFO's PGM_PROPERTIES: the clear and programming modes,
#: then whether compressed data, encrypted data and programming out of order
#: are each supported and required.
PGM_ABSOLUTE = 0x01
PGM_FUNCTIONAL = 0x02
PGM_COMPRESSION = 0x04
PGM_COMPRESSION_REQUIRED = 0x08
PGM_ENCRYPTION = 0x10
PGM_ENCRYPTION_REQUIRED = 0x20
PGM_NON_SEQUENTIAL = 0x40
PGM_NON_SEQUENTIAL_REQUIRED = 0x80

#: PROGRAM_VERIFY's verification types: what the slave checks.
VERIFY_CAL_AREAS = 0x0001
VERIFY_CODE_AREAS = 0x0002
VERIFY_ALL = 0x0004
VERIFY_TYPES = {
    VERIFY_CAL_AREAS: "Calibration areas",
    VERIFY_CODE_AREAS: "Code areas",
    VERIFY_ALL: "Whole flash",
}
#: PROGRAM_VERIFY's modes: the slave runs its own check, or is sent a value
#: to check against.
VERIFY_RUN = 0
VERIFY_VALUE = 1

#: GET_ID's request types.
ID_TEXT = 0
ID_A2L_NAME = 1
ID_A2L_PATH = 2
ID_A2L_URL = 3
ID_A2L_FILE = 4
ID_EPK = 5
ID_ECU = 6
ID_POD_SYSTEM = 7
#: Each type by name, as the pane offers them. The A2L file itself is not
#: text, and is asked for on its own.
ID_NAMES = {
    ID_TEXT: "Text",
    ID_A2L_NAME: "A2L name",
    ID_A2L_PATH: "A2L path",
    ID_A2L_URL: "A2L URL",
    ID_EPK: "EPK",
    ID_ECU: "ECU",
    ID_POD_SYSTEM: "POD system id",
}


@dataclass(frozen=True)
class PgmProcessor:
    """What GET_PGM_PROCESSOR_INFO says of programming, or the A2L's PGM block."""

    #: PGM_* bits.
    properties: int = PGM_ABSOLUTE
    #: How many sectors the slave has, each asked with GET_SECTOR_INFO.
    max_sectors: int = 0

    @property
    def absolute(self) -> bool:
        """Addresses are physical: the only mode pycangui programs in. A slave
        that names neither mode is taken to mean this one."""
        return bool(self.properties & PGM_ABSOLUTE) or not self.properties & PGM_FUNCTIONAL

    def required(self) -> list[str]:
        """What the slave insists the data be: compressed, encrypted, out of order."""
        return [
            name
            for bit, name in (
                (PGM_COMPRESSION_REQUIRED, "compressed"),
                (PGM_ENCRYPTION_REQUIRED, "encrypted"),
                (PGM_NON_SEQUENTIAL_REQUIRED, "programmed out of order"),
            )
            if self.properties & bit
        ]


@dataclass(frozen=True)
class Sector:
    """One flash sector, as GET_SECTOR_INFO says it."""

    number: int
    name: str
    address: int
    size: int
    #: The order sectors are erased in, and then programmed in.
    clear_order: int = 0
    program_order: int = 0
    #: Its programming method, for PROGRAM_FORMAT: 0 is sequential.
    method: int = 0


@dataclass(frozen=True)
class ProgramFormat:
    """PROGRAM_FORMAT's methods, passed to the slave as the A2L gives them: the
    master does not compress or encrypt, the file is already so."""

    compression: int = 0
    encryption: int = 0
    #: 0 is sequential programming.
    method: int = 0
    #: 0 is absolute access, the MTA a physical address.
    access: int = 0

    @property
    def plain(self) -> bool:
        """Unmodified, in order, absolute: what a slave takes without being told."""
        return not (self.compression or self.encryption or self.method or self.access)
