# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""XCP engine interface and the built-in implementation.

An engine only has to move XCP commands and responses; everything above it
(A2L, conversions, polling, plotting, GUI) lives in ``XcpManager``. Replace it
by registering another component of kind ``"xcp"`` -- for example one calling
into a Rust or C library through ctypes.

All methods are called from a worker thread and may block. Raise ``XcpError``
for a slave-reported error code and ``TimeoutError`` if the slave says nothing.
"""

from __future__ import annotations

import queue
import struct
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace

import can
from PySide6.QtCore import QObject

from pycangui.core.bus import BusManager, Frame
from pycangui.core.components import register_component
from pycangui.xcp import (
    CMD_BUILD_CHECKSUM,
    CMD_CONNECT,
    CMD_COPY_CAL_PAGE,
    CMD_DISCONNECT,
    CMD_DOWNLOAD,
    CMD_DOWNLOAD_NEXT,
    CMD_GET_CAL_PAGE,
    CMD_GET_COMM_MODE_INFO,
    CMD_GET_ID,
    CMD_GET_PAG_PROCESSOR_INFO,
    CMD_GET_PAGE_INFO,
    CMD_GET_PGM_PROCESSOR_INFO,
    CMD_GET_SECTOR_INFO,
    CMD_GET_SEED,
    CMD_GET_SEGMENT_INFO,
    CMD_GET_SEGMENT_MODE,
    CMD_GET_STATUS,
    CMD_MODIFY_BITS,
    CMD_PROGRAM,
    CMD_PROGRAM_CLEAR,
    CMD_PROGRAM_FORMAT,
    CMD_PROGRAM_NEXT,
    CMD_PROGRAM_PREPARE,
    CMD_PROGRAM_RESET,
    CMD_PROGRAM_START,
    CMD_PROGRAM_VERIFY,
    CMD_SET_CAL_PAGE,
    CMD_SET_MTA,
    CMD_SET_REQUEST,
    CMD_SET_SEGMENT_MODE,
    CMD_SHORT_DOWNLOAD,
    CMD_SHORT_UPLOAD,
    CMD_SYNCH,
    CMD_UNLOCK,
    CMD_UPLOAD,
    COMM_MASTER_BLOCK,
    COMM_OPTIONAL,
    COMM_SLAVE_BLOCK,
    ERR_CMD_BUSY,
    ERR_CMD_UNKNOWN,
    ERR_OUT_OF_RANGE,
    ERR_RESOURCE_TEMPORARY_NOT_ACCESSIBLE,
    ERROR_CODES,
    EV_CMD_PENDING,
    EVENT_CODES,
    ID_A2L_NAME,
    PAG_FREEZE,
    PAGE_ALL,
    PAGE_ECU,
    PAGE_XCP,
    PAGE_XCP_WRITES,
    PID_ERR,
    PID_EV,
    PID_RES,
    PID_SERV,
    REQUEST_CLEAR_DAQ,
    REQUEST_STORE_CAL,
    REQUEST_STORE_DAQ_NO_RESUME,
    REQUEST_STORE_DAQ_RESUME,
    RESOURCE_DAQ,
    RESOURCE_PGM,
    SESSION_CLEAR_DAQ,
    SESSION_STORE_CAL,
    SESSION_STORE_DAQ,
    VERIFY_RUN,
    VERIFY_VALUE,
    CalPage,
    ConnectInfo,
    PgmProcessor,
    ProgramFormat,
    Sector,
    Session,
    daq,
)

#: XCP on CAN's own commands come under one command code, each by a sub-command:
#: GET_DAQ_ID asks which identifier a DAQ list is sent on.
CMD_TRANSPORT_LAYER = 0xF2
SUB_GET_DAQ_ID = 0xFE

#: How long a classic CAN frame is: what a padded command is filled out to.
CAN_FRAME = 8
#: The lengths a CAN FD frame can have.
FD_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)
#: XCP on CAN's GET_SLAVE_ID: its sub-command, the pattern a slave echoes,
#: and how long answers are waited for, every slave on the bus answering.
SUB_GET_SLAVE_ID = 0xFF
SLAVE_PATTERN = b"XCP"
SLAVE_WAIT = 0.3
#: GET_VERSION, under the level 1 command code.
CMD_LEVEL_1 = 0xC0
SUB_GET_VERSION = 0x00
#: CONNECT's address granularity bits, as bytes in one element.
GRANULARITIES = {0: 1, 1: 2, 2: 4}


def _name(pid: int) -> str:
    return _NAMES.get(pid, f"command 0x{pid:02X}")


class XcpError(Exception):
    def __init__(self, code: int, data: bytes = b"") -> None:
        super().__init__(ERROR_CODES.get(code, f"0x{code:02X}"))
        self.code = code
        #: What the error packet carried after its code.
        self.data = data
        #: BUILD_CHECKSUM's refusal: the most elements it sums at once.
        self.max_block: int | None = None


@dataclass(frozen=True)
class FoundSlave:
    """A slave that answered GET_SLAVE_ID: what it is sent and answers on."""

    command_id: int
    response_id: int
    extended: bool


#: Stands for "nobody has said yet", and cannot collide with a real
#: identifier because no CAN id is negative.
NO_ID = -1

#: How long a command that erases or sums a whole area may take before the
#: slave is given up on. Erasing flash is seconds, not milliseconds, and a
#: slave that says so with EV_CMD_PENDING is waited for again each time.
LONG_TIMEOUT = 30.0

#: XCP's timeouts, in seconds, until an A2L's PROTOCOL_LAYER gives its own:
#: T1 for most commands, T2 for BUILD_CHECKSUM, T3 for PROGRAM_START, T4 for
#: PROGRAM_CLEAR, T5 for PROGRAM and PROGRAM_RESET, T6 for CONNECT, and T7
#: how long to wait before asking a busy slave again.
DEFAULT_TIMEOUTS = {
    "T1": 1.0,
    "T2": LONG_TIMEOUT,
    "T3": LONG_TIMEOUT,
    "T4": LONG_TIMEOUT,
    "T5": LONG_TIMEOUT,
    "T6": 1.0,
    "T7": 0.2,
}
#: Which timeout each command waits for, where it is not T1.
TIMEOUT_OF = {
    CMD_BUILD_CHECKSUM: "T2",
    CMD_PROGRAM_START: "T3",
    CMD_PROGRAM_CLEAR: "T4",
    CMD_PROGRAM: "T5",
    CMD_PROGRAM_RESET: "T5",
    CMD_PROGRAM_VERIFY: "T5",
    CMD_CONNECT: "T6",
}
#: How many times a command whose answer did not come is sent again, after a
#: SYNCH, as the standard has it.
REPEATS = 2
#: How many times a slave that says ERR_CMD_BUSY is asked again, T7 apart,
#: before it is taken to be stuck.
BUSY_REPEATS = 10
#: The errors that mean "not now": asked again after T7.
BUSY_ERRORS = {ERR_CMD_BUSY, ERR_RESOURCE_TEMPORARY_NOT_ACCESSIBLE}
#: The least time between two reports of the same event, in seconds: a slave
#: that is overloaded says so with every cycle.
EVENT_QUIET = 1.0
#: How often a slave storing its calibration is asked whether it has finished.
STORE_POLL = 0.05
#: The commands sent again when their answer does not come: those it does
#: no harm to do twice, given the MTA put back first where they move it.
#: Not the seed and key, which start again from GET_SEED; not CONNECT,
#: which is how talking starts; not PROGRAM_RESET, which a slave that
#: resets at once never answers; and not GET_ID, which a slave without it
#: may simply not answer, and connecting should not wait three times for.
REPEATED = {
    CMD_DISCONNECT,
    CMD_GET_STATUS,
    CMD_SET_MTA,
    CMD_UPLOAD,
    CMD_SHORT_UPLOAD,
    CMD_BUILD_CHECKSUM,
    CMD_DOWNLOAD,
    CMD_SHORT_DOWNLOAD,
    # Clears the bits, then sets them: twice is the same as once.
    CMD_MODIFY_BITS,
    CMD_PROGRAM_START,
    CMD_PROGRAM_CLEAR,
    CMD_PROGRAM,
    CMD_GET_PGM_PROCESSOR_INFO,
    CMD_GET_SECTOR_INFO,
    CMD_GET_PAG_PROCESSOR_INFO,
    CMD_GET_SEGMENT_INFO,
    CMD_GET_PAGE_INFO,
    CMD_GET_CAL_PAGE,
    CMD_SET_CAL_PAGE,
    CMD_COPY_CAL_PAGE,
    CMD_GET_SEGMENT_MODE,
    CMD_SET_SEGMENT_MODE,
    CMD_SET_REQUEST,
}
#: Commands by number, for saying which one went unanswered.
_NAMES = {
    CMD_CONNECT: "CONNECT",
    CMD_DISCONNECT: "DISCONNECT",
    CMD_GET_STATUS: "GET_STATUS",
    CMD_GET_COMM_MODE_INFO: "GET_COMM_MODE_INFO",
    CMD_GET_ID: "GET_ID",
    CMD_SET_MTA: "SET_MTA",
    CMD_UPLOAD: "UPLOAD",
    CMD_SHORT_UPLOAD: "SHORT_UPLOAD",
    CMD_BUILD_CHECKSUM: "BUILD_CHECKSUM",
    CMD_DOWNLOAD: "DOWNLOAD",
    CMD_DOWNLOAD_NEXT: "DOWNLOAD_NEXT",
    CMD_SHORT_DOWNLOAD: "SHORT_DOWNLOAD",
    CMD_MODIFY_BITS: "MODIFY_BITS",
    CMD_PROGRAM_START: "PROGRAM_START",
    CMD_PROGRAM_CLEAR: "PROGRAM_CLEAR",
    CMD_PROGRAM: "PROGRAM",
    CMD_PROGRAM_NEXT: "PROGRAM_NEXT",
    CMD_PROGRAM_RESET: "PROGRAM_RESET",
    CMD_GET_PGM_PROCESSOR_INFO: "GET_PGM_PROCESSOR_INFO",
    CMD_GET_SECTOR_INFO: "GET_SECTOR_INFO",
    CMD_PROGRAM_PREPARE: "PROGRAM_PREPARE",
    CMD_PROGRAM_FORMAT: "PROGRAM_FORMAT",
    CMD_PROGRAM_VERIFY: "PROGRAM_VERIFY",
    CMD_GET_PAG_PROCESSOR_INFO: "GET_PAG_PROCESSOR_INFO",
    CMD_GET_SEGMENT_INFO: "GET_SEGMENT_INFO",
    CMD_GET_PAGE_INFO: "GET_PAGE_INFO",
    CMD_GET_CAL_PAGE: "GET_CAL_PAGE",
    CMD_SET_CAL_PAGE: "SET_CAL_PAGE",
    CMD_COPY_CAL_PAGE: "COPY_CAL_PAGE",
    CMD_GET_SEGMENT_MODE: "GET_SEGMENT_MODE",
    CMD_SET_SEGMENT_MODE: "SET_SEGMENT_MODE",
    CMD_SET_REQUEST: "SET_REQUEST",
}
#: The most elements one UPLOAD, DOWNLOAD or PROGRAM can ask for: its count is a byte.
MOST_ELEMENTS = 255
#: What a command's first packet is followed by in a block of them.
_NEXT = {CMD_DOWNLOAD: CMD_DOWNLOAD_NEXT, CMD_PROGRAM: CMD_PROGRAM_NEXT}
#: GET_SECTOR_INFO's modes: the sector's start address, its length, and its name.
SECTOR_START, SECTOR_LENGTH, SECTOR_NAME = 0, 1, 2


class UnsupportedError(Exception):
    """This engine has no way to do what was asked: an engine written before
    the Transfer tab existed, or a protocol without the command."""


class XcpEngine(ABC):
    """What the calibration pane needs from an implementation.

    Named for XCP because that is what it was written for, and kept that
    way because CCP fits it unchanged -- which says more for the interface
    than renaming it would. What an engine speaks is its own business; the
    pane asks for an address and gets bytes back.
    """

    #: What to call this in the log, since a pane that says XCP while
    #: speaking CCP is a pane that will waste somebody's morning.
    protocol = "XCP"
    #: True for an engine that needs a station address as well as a pair of
    #: identifiers, which the pane then shows a box for.
    needs_station = False

    #: Filled in by connect(); the manager reads byte order and limits from it.
    info: ConnectInfo | None = None

    #: The resource that unlocks flashing, as this protocol numbers it.
    pgm_resource = RESOURCE_PGM
    #: Whether program_reset() means anything: CCP has no such command.
    can_reset = False
    #: Whether every command goes out as a full 8-byte frame. An A2L's
    #: MAX_DLC_REQUIRED says the slave ignores a shorter one.
    pad = False
    #: XCP on CAN FD, from the A2L: frames up to ``max_dlc`` bytes, which is
    #: what a padded command is filled out to, and the data sent faster
    #: where ``brs``.
    fd = False
    max_dlc = CAN_FRAME
    brs = False
    #: CAN_ID_MASTER_INCREMENTAL: each packet of a block on the next identifier.
    incremental = False
    #: Told, in words, when a command is sent again because its answer did
    #: not come or the slave was busy. None to say nothing.
    on_recover = None

    def set_ids(self, cmd_id: int, res_id: int, extended: bool) -> None:
        """Addressing for XCP on CAN. Engines on another link may ignore it."""
        return None

    @abstractmethod
    def connect(self) -> ConnectInfo:
        """CONNECT; return what the slave reports."""

    @abstractmethod
    def disconnect(self) -> None:
        """DISCONNECT (best effort)."""

    @abstractmethod
    def get_seed(self, resource: int) -> bytes:
        """GET_SEED for a resource."""

    @abstractmethod
    def unlock(self, key: bytes) -> None:
        """UNLOCK with the key computed from the seed."""

    @abstractmethod
    def read(self, address: int, size: int, extension: int = 0) -> bytes:
        """Read *size* bytes from *address* (SHORT_UPLOAD or equivalent).

        *extension* is the address extension, which of the slave's address
        spaces is meant. It is only passed when it is not 0, so an engine
        written before it existed goes on working for every slave that has
        one address space, which is most of them.
        """

    @abstractmethod
    def write(self, address: int, data: bytes, extension: int = 0) -> None:
        """Write *data* at *address* (SET_MTA + DOWNLOAD or equivalent)."""

    def modify_bits(
        self,
        address: int,
        size: int,
        mask: int,
        bits: int,
        big_endian: bool,
        extension: int = 0,
    ) -> None:
        """Optional: set the bits ``mask`` covers of the ``size``-byte value at
        ``address`` to those of ``bits``, the rest untouched, in one step on the
        slave. Raises UnsupportedError where it cannot, and the caller reads,
        changes and writes the value instead."""
        raise UnsupportedError(f"{self.protocol} has no MODIFY_BITS")

    # --- flashing: optional, for the Transfer tab ------------------------------------
    # Not abstract, so an engine written before them goes on loading: what it
    # cannot do is said when it is asked, not by refusing to start.
    def program_start(self) -> None:
        """Begin a programming session (XCP PROGRAM_START). Optional."""
        return None

    def program_clear(self, address: int, size: int, extension: int = 0) -> None:
        """Erase *size* bytes from *address*, before they are programmed."""
        raise UnsupportedError(f"this {self.protocol} engine cannot erase memory")

    def program(self, address: int, data: bytes, extension: int = 0) -> None:
        """Program *data* at *address* (XCP PROGRAM, CCP PROGRAM)."""
        raise UnsupportedError(f"this {self.protocol} engine cannot program memory")

    def program_end(self) -> None:
        """Say that one memory segment is finished. Optional."""
        return None

    def program_reset(self) -> None:
        """End the programming session and reset the slave."""
        raise UnsupportedError(f"{self.protocol} has no reset after programming")

    def pgm_processor(self) -> PgmProcessor | None:
        """What the slave says of programming (XCP GET_PGM_PROCESSOR_INFO);
        None where it says nothing."""
        return None

    def sector(self, number: int) -> Sector:
        """One flash sector as the slave describes it (XCP GET_SECTOR_INFO)."""
        raise UnsupportedError(f"{self.protocol} cannot be asked for its sectors")

    def program_prepare(self, address: int, size: int, extension: int = 0) -> None:
        """Say that code is about to be downloaded to *address*, to program
        with (XCP PROGRAM_PREPARE). The code itself goes with ``write``."""
        raise UnsupportedError(f"{self.protocol} has no PROGRAM_PREPARE")

    def program_verify(self, kind: int, value: int | None = None) -> None:
        """Have the slave check what it was given (XCP PROGRAM_VERIFY): its own
        routine, or against ``value``. What it checks is ``kind``, VERIFY_*."""
        raise UnsupportedError(f"{self.protocol} has no PROGRAM_VERIFY")

    def set_program_format(self, fmt: ProgramFormat | None) -> None:
        """How the data ``program`` is given next is formatted (XCP
        PROGRAM_FORMAT); None, or plain, for unmodified data."""
        if fmt is not None and not fmt.plain:
            raise UnsupportedError(f"{self.protocol} has no PROGRAM_FORMAT")

    def get_id(self, kind: int = ID_A2L_NAME) -> str:
        """GET_ID: what the slave calls itself, or its A2L. Optional."""
        raise UnsupportedError(f"{self.protocol} has no GET_ID")

    def get_id_bytes(self, kind: int) -> bytes:
        """GET_ID's identification as the slave sends it: for the A2L file
        itself, which is not a line of text."""
        raise UnsupportedError(f"{self.protocol} has no GET_ID")

    # --- the session: optional -------------------------------------------------------------
    #: Whether the slave can be asked to store its calibration, and told what
    #: its session flags say: XCP's GET_STATUS and SET_REQUEST.
    can_store = False
    #: Called with an event's code as it comes, on the thread that reads the bus.
    on_event = None

    def session(self) -> Session | None:
        """What GET_STATUS says of the session; None for a protocol without it."""
        return None

    def get_version(self) -> tuple[int, int, int, int] | None:
        """GET_VERSION: the protocol and transport layers' versions, major and
        minor each; None from a slave or protocol without it."""
        return None

    def find_slaves(self, broadcast_id: int, extended: bool) -> list[FoundSlave]:
        """Ask every slave on the bus where it is: XCP on CAN's GET_SLAVE_ID."""
        raise UnsupportedError(f"this {self.protocol} engine cannot look for slaves")

    def set_request(self, mode: int, config_id: int = 0) -> None:
        """SET_REQUEST: store the calibration, or clear a lost-setup flag."""
        raise UnsupportedError(f"{self.protocol} has no SET_REQUEST")

    def store_calibration(self, wait: float = LONG_TIMEOUT) -> None:
        """Have the slave save its calibration to non-volatile memory, and
        wait until it says it has."""
        raise UnsupportedError(f"this {self.protocol} engine cannot store the calibration")

    def set_freeze(self, segment: int, on: bool) -> None:
        """Freeze a segment, so storing the calibration saves its page, or not."""
        raise UnsupportedError(f"this {self.protocol} engine cannot freeze a segment")

    def checksum(self, address: int, size: int, extension: int = 0) -> tuple[int | None, int, int]:
        """BUILD_CHECKSUM over *size* bytes from *address*.

        Returns which algorithm the slave used (an XCP checksum type, or None
        where the protocol does not say), the checksum, and its size in bytes.
        """
        raise UnsupportedError(f"this {self.protocol} engine cannot build a checksum")

    # --- calibration pages: optional -------------------------------------------------
    #: The pages the A2L lists for this protocol, given by the manager. CCP
    #: needs them, since only the A2L says where its pages are; XCP asks the
    #: slave, and takes from them what the slave does not say.
    known_pages: tuple[CalPage, ...] = ()
    #: Whether the ECU and the master can be on different pages, as XCP's
    #: can. A CCP slave has one active page, which both use.
    pages_apart = True

    def pages(self) -> list[CalPage]:
        """Every calibration page the slave has, segment by segment."""
        raise UnsupportedError(f"this {self.protocol} engine cannot switch calibration pages")

    def get_page(self, segment: int) -> tuple[int | None, int | None]:
        """The page of ``segment`` the ECU works from and the one the master
        reads and writes, by number; None for one that is not a known page."""
        raise UnsupportedError(f"this {self.protocol} engine cannot switch calibration pages")

    def set_page(
        self, segment: int, page: int, ecu: bool = True, xcp: bool = True, every: bool = False
    ) -> None:
        """Switch ``segment`` -- or with ``every``, every segment -- to ``page``,
        for the ECU, the master or both."""
        raise UnsupportedError(f"this {self.protocol} engine cannot switch calibration pages")

    def copy_page(self, segment: int, source: int, target: int) -> None:
        """Copy one page of ``segment`` over another."""
        raise UnsupportedError(f"this {self.protocol} engine cannot copy calibration pages")

    # --- DAQ lists: optional -----------------------------------------------------------
    #: Called with each DTO packet the slave sends, and when it arrived on the
    #: shared clock, on the thread that reads the bus: see ``AnswerTap``.
    on_daq = None
    #: The highest PID a DAQ packet can have: above it, an answer or an event.
    last_dto_pid = daq.LAST_DTO_PID
    #: The resource DAQ is unlocked as, and whether the slave says which
    #: resources are protected (XCP's GET_STATUS) or has to be asked for a seed.
    daq_resource = RESOURCE_DAQ
    says_protection = True
    #: What the A2L says of the slave's DAQ, for a slave that will not say
    #: itself: its processor, and its own lists.
    known_processor: daq.Processor | None = None
    known_lists: tuple[daq.StaticList, ...] = ()
    #: The identifiers the A2L says DAQ lists come on besides the response's,
    #: each with whether it is 29-bit; and those listened to now, the slave's
    #: own word on the lists running added.
    known_daq_ids: tuple[tuple[int, bool], ...] = ()
    daq_ids: frozenset[tuple[int, bool]] = frozenset()

    def offers_daq(self, info: ConnectInfo) -> bool:
        """Whether to ask the slave about DAQ lists on connecting: XCP's
        CONNECT says, among the resources."""
        return bool(info.resources & RESOURCE_DAQ)

    def daq_processor(self) -> daq.Processor:
        """What kind of DAQ the slave has: static or dynamic, its lists,
        events, identification field and timestamps."""
        raise UnsupportedError(f"this {self.protocol} engine cannot run DAQ lists")

    def daq_lists(self, processor: daq.Processor) -> list[daq.StaticList]:
        """A static slave's lists, each with its limits and any fixed event."""
        raise UnsupportedError(f"this {self.protocol} engine cannot run DAQ lists")

    def daq_events(self, processor: daq.Processor) -> list[daq.Event]:
        """The slave's events as it describes them; [] for one that will not."""
        return []

    def daq_start(self, plan: daq.Plan, processor: daq.Processor) -> dict[int, int]:
        """Set the lists up as ``plan`` says and start them together. Returns
        each list's first PID, which the decoder needs."""
        raise UnsupportedError(f"this {self.protocol} engine cannot run DAQ lists")

    def daq_stop(self) -> None:
        """Stop every list."""
        raise UnsupportedError(f"this {self.protocol} engine cannot run DAQ lists")

    def store_daq(
        self, numbers: list[int], resume: bool, config_id: int, wait: float = LONG_TIMEOUT
    ) -> None:
        """Optional: have the slave store lists ``numbers``, set up already,
        with ``config_id``; with ``resume`` it starts them itself at power-up."""
        raise UnsupportedError(f"{self.protocol} cannot store DAQ lists")

    def clear_stored_daq(self, wait: float = LONG_TIMEOUT) -> None:
        """Optional: have the slave clear the DAQ lists stored in it."""
        raise UnsupportedError(f"{self.protocol} cannot store DAQ lists")

    def daq_start_stored(self, plan: daq.Plan, start: bool = True) -> dict[int, int] | None:
        """Optional: start the lists the slave has stored, as they are, which
        ``plan`` describes, and returns each list's first PID; or, without
        ``start``, lists it started itself only listened for, and None."""
        raise UnsupportedError(f"{self.protocol} cannot store DAQ lists")

    def owns_frame(self, frame: Frame) -> str | None:
        """Optional: label a frame for the trace ("XCP cmd" / "XCP resp")."""
        return None

    def close(self) -> None:
        """Release any resources (called when the pane or app shuts down)."""
        return None


class AnswerTap(can.Listener):
    """Hands an engine its slave's answers on the thread that reads the bus.

    DAQ packets come on the same identifier as the answers, told apart by
    their PID: from 0xFC up is the command layer, below it a DTO. Those go
    to the engine's ``on_daq`` and never into the answers, where a running
    list would bury the answer a command is waiting for.

    They used to come round by the window: collected by the reader, handed
    over every few milliseconds on the window's thread, and only then put
    where the command was waiting. That is a second's timeout resting on the
    window not being busy for a second -- redrawing a long trace, loading a
    large A2L -- when the answer had been in for most of it. CANopen and UDS
    have always listened here; now these do.

    ``engine`` is anything with ``res_id``, ``extended`` and a ``_responses``
    queue. The listener follows the bus through a disconnect, a reconnect and
    a change of channel, since each of those is a new reader.
    """

    def __init__(self, bus, engine) -> None:
        self._bus = bus
        self._engine = engine
        # Kept to disconnect by: this is not a QObject, and a signal cannot
        # be disconnected from a plain method by naming the method again.
        self._links = [
            bus.connected.connect(self._attach),
            bus.disconnected.connect(self._detach),
        ]
        self._attach()

    def on_message_received(self, msg: can.Message) -> None:
        engine = self._engine
        if (
            msg.is_rx
            and getattr(engine, "_found", None) is not None
            and engine.takes_slave(bytes(msg.data), msg.arbitration_id, bool(msg.is_extended_id))
        ):
            return
        if (
            msg.is_rx
            and not msg.is_error_frame
            and (msg.arbitration_id, bool(msg.is_extended_id)) in getattr(engine, "daq_ids", ())
            and msg.arbitration_id != engine.res_id
        ):
            # An identifier of the DAQ lists' own carries nothing else.
            if msg.data and (on_daq := getattr(engine, "on_daq", None)) is not None:
                on_daq(bytes(msg.data), self._bus.now())
            return
        if (
            msg.is_rx
            and not msg.is_error_frame
            and msg.arbitration_id == engine.res_id
            and bool(msg.is_extended_id) == engine.extended
        ):
            data = bytes(msg.data)
            # An event or a service request is nobody's answer: the engine
            # that knows them takes them here, whether a command is waiting
            # or not.
            taken = getattr(engine, "takes_event", None)
            if data and taken is not None and taken(data):
                return
            if data and data[0] <= getattr(engine, "last_dto_pid", daq.LAST_DTO_PID):
                if (on_daq := getattr(engine, "on_daq", None)) is not None:
                    on_daq(data, self._bus.now())
                return
            engine._responses.put(data)

    def on_error(self, exc: Exception) -> None:
        pass  # the bus reports its own

    def _attach(self, *_said) -> None:
        self._detach()  # never twice on one reader
        self._bus.add_listener(self)

    def _detach(self) -> None:
        self._bus.remove_listener(self)

    def close(self) -> None:
        for link in self._links:
            QObject.disconnect(link)
        self._links = []
        self._detach()


@register_component("xcp", "xcp-builtin", "XCP on CAN, implemented in pycangui")
class NativeCanEngine(XcpEngine):
    """XCP on CAN over the shared python-can bus."""

    def __init__(self, bus: BusManager, ctx=None) -> None:
        self._bus = bus
        self._responses: queue.Queue = queue.Queue()
        # No identifiers until somebody gives them. XCP on CAN standardises
        # none, so a default pair would send commands to whatever happened
        # to answer on it, and would label frames in the trace as XCP that
        # have nothing to do with XCP.
        self.cmd_id = NO_ID
        self.res_id = NO_ID
        self.extended = False
        self.info: ConnectInfo | None = None
        #: The largest command packet while programming, from PROGRAM_START.
        self._max_cto_pgm = 8
        #: Whether PROGRAM goes in blocks, and their most packets and spacing,
        #: from PROGRAM_START: programming has block modes of its own.
        self._pgm_block = (False, 0, 0)
        #: T1 to T7, in seconds: the A2L's PROTOCOL_LAYER, where the manager has one.
        self.timeouts = dict(DEFAULT_TIMEOUTS)
        self.on_daq = None
        #: Whether to ask GET_DAQ_ID, which is optional: until a slave refuses it.
        self._asks_daq_id = True
        #: The slaves that have answered GET_SLAVE_ID, while it is asked.
        self._found: list[FoundSlave] | None = None
        #: When each event was last reported, by its code.
        self._events_said: dict[int, float] = {}
        self._answers = AnswerTap(bus, self)

    can_reset = True
    can_store = True

    # --- plumbing -----------------------------------------------------------
    def set_ids(self, cmd_id: int, res_id: int, extended: bool) -> None:
        self.cmd_id, self.res_id, self.extended = cmd_id, res_id, extended

    def takes_event(self, data: bytes) -> bool:
        """Whether ``data`` is an event or a service request, which is
        reported and never taken for an answer. EV_CMD_PENDING is left for the
        command it is about, which waits on for it. On the thread that reads
        the bus."""
        if data[0] == PID_EV:
            code = data[1] if len(data) > 1 else -1
            if code == EV_CMD_PENDING:
                return False
            if self.on_event is not None:
                self.on_event(code)
            now = time.monotonic()
            if now - self._events_said.get(code, -EVENT_QUIET) >= EVENT_QUIET:
                self._events_said[code] = now
                self._say(f"the slave sent {EVENT_CODES.get(code, f'event 0x{code:02X}')}")
            return True
        if data[0] == PID_SERV:
            if len(data) > 1 and data[1] == 0x01:  # SERV_TEXT
                text = data[2:].split(b"\x00", 1)[0].decode("latin-1")
                self._say(f"the slave says: {text}")
            elif len(data) > 1 and data[1] == 0x00:  # SERV_RESET
                self._say("the slave asks to be reset")
            return True
        return False

    def owns_frame(self, frame: Frame) -> str | None:
        if self.cmd_id == NO_ID:
            return None
        if frame.extended != self.extended:
            return "XCP DAQ" if (frame.can_id, frame.extended) in self.daq_ids else None
        if frame.can_id == self.cmd_id:
            return "XCP cmd"
        if frame.can_id == self.res_id:
            return "XCP resp"
        if (frame.can_id, frame.extended) in self.daq_ids:
            return "XCP DAQ"
        return None

    def command(
        self,
        pid: int,
        payload: bytes = b"",
        timeout: float | None = None,
        mta: tuple[int, int] | None = None,
        repeat: bool = True,
    ) -> bytes:
        """Send a command and wait for its answer: see ``block``."""
        return self.block(pid, payload, timeout=timeout, mta=mta, repeat=repeat)[0]

    def block(
        self,
        pid: int,
        payload: bytes = b"",
        *,
        then: list[bytes] = (),
        answers: int = 1,
        gap: float = 0.0,
        timeout: float | None = None,
        mta: tuple[int, int] | None = None,
        repeat: bool = True,
    ) -> list[bytes]:
        """Send a command and wait for its answer, recovering as XCP says to.

        In block mode a command is more than one packet, or its answer is:
        ``then`` are the packets that follow the first, ``gap`` seconds apart,
        unanswered until the last (a DOWNLOAD's DOWNLOAD_NEXTs); ``answers``
        is how many packets the answer comes in (a block UPLOAD's). A block
        that goes wrong anywhere is sent again whole, from where it started.

        An answer that does not come in time is followed by a SYNCH, which puts
        the slave back to waiting for a command, and the command is sent
        again, up to REPEATS times -- with the MTA put back to ``mta`` first,
        where the command moves it, so that a lost answer does not make a read
        or a write skip or repeat bytes. A slave that says it is busy is asked
        again after T7. ``repeat`` False sends it once, as a command whose MTA
        is not known has to be.
        """
        if self.cmd_id == NO_ID:
            raise XcpError(0x31)  # nothing has said where the slave is
        wait = timeout if timeout is not None else self.timeouts[TIMEOUT_OF.get(pid, "T1")]
        lost = busy = 0
        while True:
            try:
                return self._exchange(pid, payload, wait, then, answers, gap)
            except TimeoutError:
                if not repeat or pid not in REPEATED or lost >= REPEATS:
                    raise
                lost += 1
                self._say(f"no answer to {_name(pid)}: SYNCH, and again ({lost} of {REPEATS})")
                self._synch()
                if mta is not None:
                    self._exchange(CMD_SET_MTA, self._mta_payload(*mta), self.timeouts["T1"])
            except XcpError as exc:
                if exc.code not in BUSY_ERRORS or busy >= BUSY_REPEATS:
                    raise
                busy += 1
                time.sleep(self.timeouts["T7"])

    def _say(self, text: str) -> None:
        if self.on_recover is not None:
            self.on_recover(text)

    def _synch(self) -> None:
        """SYNCH: the slave stops whatever it was in the middle of. It answers
        with an error, ERR_CMD_SYNCH, which is how it says it worked."""
        try:
            self._exchange(CMD_SYNCH, b"", self.timeouts["T1"])
        except (XcpError, TimeoutError):
            pass

    def _exchange(
        self,
        pid: int,
        payload: bytes,
        timeout: float,
        then: list[bytes] = (),
        answers: int = 1,
        gap: float = 0.0,
    ) -> list[bytes]:
        """One command and its answer, nothing more: each packet's data, the
        PID taken off."""
        while not self._responses.empty():  # drop stale responses
            self._responses.get_nowait()
        self._send(bytes([pid]) + payload)
        for n, packet in enumerate(then, 1):
            if gap:
                time.sleep(gap)  # the slave's MIN_ST
            # A slave may want each packet of a block one identifier on.
            self._send(packet, self.cmd_id + n if self.incremental else None)
        got = []
        while len(got) < answers:
            try:
                data = self._responses.get(timeout=timeout)
            except queue.Empty as exc:
                raise TimeoutError from exc
            if not data:
                raise TimeoutError
            # A slave busy erasing says so, and is waited for again.
            if data[0] == PID_EV and len(data) > 1 and data[1] == EV_CMD_PENDING:
                continue
            if data[0] == PID_ERR:
                raise XcpError(data[1] if len(data) > 1 else 0x31, bytes(data[2:]))
            if data[0] != PID_RES:
                raise XcpError(0x31)
            got.append(bytes(data[1:]))
        return got

    def _send(self, frame: bytes, can_id: int | None = None) -> None:
        """One packet to the slave, on its command identifier or ``can_id``."""
        self._send_to(self.cmd_id if can_id is None else can_id, self.extended, frame)

    def _send_to(self, can_id: int, extended: bool, frame: bytes) -> None:
        """A packet padded where the A2L says the slave wants whole frames, and
        on CAN FD to a length a frame can have."""
        if self.fd:
            want = self.max_dlc if self.pad else len(frame)
            size = next((n for n in FD_LENGTHS if n >= want), FD_LENGTHS[-1])
            frame = frame.ljust(size, b"\x00")
            self._bus.send(can_id, frame, extended=extended, fd=True, brs=self.brs)
            return
        if self.pad:
            frame = frame.ljust(CAN_FRAME, b"\x00")
        self._bus.send(can_id, frame, extended=extended)

    @property
    def _big_endian(self) -> bool:
        return bool(self.info and self.info.big_endian)

    def _pack_address(self, address: int) -> bytes:
        return struct.pack(">I" if self._big_endian else "<I", address)

    # --- XcpEngine ------------------------------------------------------------
    def connect(self) -> ConnectInfo:
        r = self.command(CMD_CONNECT, bytes([0x00]))
        self._asks_daq_id = True
        self._short_download = self._modifies = True
        # resource, commModeBasic, maxCTO, maxDTO(2), protocol version, transport version
        big_endian = bool(r[1] & 0x01)
        # Bits 1 and 2: the address granularity, as BYTE, WORD or DWORD.
        granularity = GRANULARITIES.get((r[1] >> 1) & 0x03, 1)
        max_dto = struct.unpack(">H" if big_endian else "<H", r[3:5])[0]
        self.info = ConnectInfo(
            r[0],
            0,
            big_endian,
            r[2],
            max_dto,
            granularity,
            slave_block=bool(r[1] & COMM_SLAVE_BLOCK),
        )
        if r[1] & COMM_OPTIONAL:
            self._comm_mode_info()
        # What is still locked. GET_STATUS is one every slave must answer, but
        # a slave that does not is still worth talking to.
        try:
            status = self.command(CMD_GET_STATUS)
        except (XcpError, TimeoutError):
            return self.info
        if len(status) > 1:
            self.info = replace(self.info, protection=status[1], session=status[0])
        return self.info

    def _comm_mode_info(self) -> None:
        """GET_COMM_MODE_INFO: whether the slave takes a DOWNLOAD in blocks, how
        many packets a block may be and how far apart. A slave that says it
        answers and then does not is talked to a packet at a time."""
        try:
            # reserved, COMM_MODE_OPTIONAL, reserved, MAX_BS, MIN_ST, QUEUE_SIZE, version
            r = self.command(CMD_GET_COMM_MODE_INFO, repeat=False)
        except (XcpError, TimeoutError):
            return
        if len(r) > 4 and r[1] & COMM_MASTER_BLOCK and r[3]:
            self.info = replace(self.info, master_block=True, max_bs=r[3], min_st=r[4])

    def disconnect(self) -> None:
        try:
            self.command(CMD_DISCONNECT)
        finally:
            self.info = None

    def get_seed(self, resource: int) -> bytes:
        # The first answer says how long the whole seed is; one longer than a
        # frame holds comes in pieces, each asked for with mode 1, and each
        # saying how much is still to come.
        answer = self.command(CMD_GET_SEED, bytes([0x00, resource]))
        total = answer[0]
        seed = bytearray(answer[1 : 1 + total])
        while len(seed) < total:
            answer = self.command(CMD_GET_SEED, bytes([0x01, resource]))
            left = answer[0]
            if not left:
                break
            seed += answer[1 : 1 + left]
        return bytes(seed[:total])

    def unlock(self, key: bytes) -> None:
        # Likewise in pieces, each saying how much of the key is left,
        # counting itself.
        most = self._max_cto - 2  # the PID and the length
        at = 0
        while True:
            piece = key[at : at + most]
            answer = self.command(CMD_UNLOCK, bytes([len(key) - at, *piece]))
            at += len(piece)
            if at >= len(key):
                break
        if answer and self.info is not None:
            self.info = replace(self.info, protection=answer[0])

    @property
    def _max_cto(self) -> int:
        return self.info.max_cto if self.info and self.info.max_cto >= 8 else 8

    @property
    def _granularity(self) -> int:
        return self.info.granularity if self.info else 1

    def read(self, address: int, size: int, extension: int = 0) -> bytes:
        # Counted in elements, and an answer's elements start on an element's
        # boundary: after the PID come granularity - 1 bytes of padding.
        g = self._granularity
        elements = -(-size // g)
        most = (self._max_cto - g) // g
        if elements <= most:
            where = bytes([elements, 0x00, extension & 0xFF]) + self._pack_address(address)
            return self.command(CMD_SHORT_UPLOAD, where)[g - 1 : g - 1 + size]
        # More than one answer holds: point the MTA at it and UPLOAD a frame
        # at a time, which every slave can do, rather than in block mode,
        # which only some can.
        self._set_mta(address, extension)
        return self._upload(size, address, extension)

    def _upload(self, size: int, address: int | None = None, extension: int = 0) -> bytes:
        """UPLOAD from where the MTA is: a frame at a time, or, from a slave in
        block mode, up to 255 elements an UPLOAD, answered in as many packets
        as they take. With ``address``, each UPLOAD is sent again from where
        it should start if its answer is lost; without it, where the slave
        put the MTA itself, it is sent once."""
        g = self._granularity
        elements = -(-size // g)
        most = (self._max_cto - g) // g  # the elements one packet holds
        block = bool(self.info and self.info.slave_block)
        out = bytearray()
        while len(out) < elements * g:
            want = min(MOST_ELEMENTS if block else most, elements - len(out) // g)
            at = (address + len(out), extension) if address is not None else None
            packets = self.block(
                CMD_UPLOAD, bytes([want]), answers=-(-want // most), mta=at, repeat=at is not None
            )
            # Each packet's elements start on an element's boundary, as a
            # single answer's do; the last packet holds what is left.
            left = want * g
            for packet in packets:
                piece = packet[g - 1 : g - 1 + min(left, most * g)]
                out += piece
                left -= len(piece)
        return bytes(out[:size])

    def _whole(self, data: bytes) -> int:
        """The elements ``data`` makes, refusing what is not a whole number."""
        g = self._granularity
        if len(data) % g:
            raise ValueError(
                f"{len(data)} bytes is not a whole number of the slave's "
                f"{g}-byte elements, so it cannot be written"
            )
        return len(data) // g

    def _send_elements(
        self,
        pid: int,
        data: bytes,
        max_cto: int,
        address: int,
        extension: int,
        blocks: tuple[bool, int, int] = (False, 0, 0),
        repeat: bool = True,
    ) -> None:
        """DOWNLOAD or PROGRAM: the count in elements, the data on an element's
        boundary -- after two bytes of padding when elements are four bytes.

        In master block mode -- ``blocks`` is whether, the most packets in a
        block, and the least time between them in hundreds of microseconds
        -- one command carries the count of a whole block, up to 255 elements,
        and the rest of it follows as DOWNLOAD_NEXT (PROGRAM_NEXT), each
        saying how many elements are still to come. Only the last is answered.
        """
        self._whole(data)
        g = self._granularity
        align = -2 % g
        most = (max_cto - 2 - align) // g * g  # the bytes one packet holds
        block, max_bs, min_st = blocks
        size = most
        if block:
            size = min(MOST_ELEMENTS * g // most * most, max(1, max_bs) * most)
        for at in range(0, len(data), size):
            chunk = data[at : at + size]
            packets = []
            for start in range(0, len(chunk), most):
                left = (len(chunk) - start) // g
                first = start == 0
                head = b"" if first else bytes([_NEXT[pid]])
                packets.append(head + bytes([left]) + bytes(align) + chunk[start : start + most])
            self.block(
                pid,
                packets[0],
                then=packets[1:],
                gap=min_st / 10_000,
                mta=(address + at, extension),
                repeat=repeat,
            )

    #: Whether the slave is still thought to have SHORT_DOWNLOAD and
    #: MODIFY_BITS: both optional, and each tried until it is refused.
    _short_download = True
    _modifies = True

    def write(self, address: int, data: bytes, extension: int = 0) -> None:
        # In one command, address and all, where it fits: on CAN FD. Classic
        # CAN's eight bytes hold the address and nothing else.
        g = self._granularity
        room = (self._max_cto - 8) // g * g
        if self._short_download and data and len(data) <= room and not len(data) % g:
            head = bytes([len(data) // g, 0, extension & 0xFF]) + self._pack_address(address)
            try:
                self.command(CMD_SHORT_DOWNLOAD, head + data)
                return
            except XcpError as exc:
                if exc.code != ERR_CMD_UNKNOWN:
                    raise
                self._short_download = False
        self._set_mta(address, extension)
        info = self.info
        blocks = (info.master_block, info.max_bs, info.min_st) if info else (False, 0, 0)
        self._send_elements(CMD_DOWNLOAD, data, self._max_cto, address, extension, blocks)

    def modify_bits(
        self,
        address: int,
        size: int,
        mask: int,
        bits: int,
        big_endian: bool,
        extension: int = 0,
    ) -> None:
        """MODIFY_BITS on the 32-bit value at ``address``, in the slave's byte
        order: a value of fewer bytes is the low end of it on a little-endian
        slave and the high end on a big-endian one. The masks are a word wide,
        moved up by the shift, so the bits must lie within 16 of each other."""
        if not self._modifies or size > 4 or big_endian != self._big_endian or not mask:
            raise UnsupportedError("MODIFY_BITS cannot be used for this value")
        offset = 8 * (4 - size) if self._big_endian else 0
        wide = mask << offset
        shift = (wide & -wide).bit_length() - 1
        if wide >> shift > 0xFFFF:
            raise UnsupportedError("the bits are too far apart for MODIFY_BITS")
        keep = ~(wide >> shift) & 0xFFFF  # 0 for each bit cleared
        toggle = ((bits << offset) & wide) >> shift  # then set
        self._set_mta(address, extension)
        try:
            self.command(CMD_MODIFY_BITS, bytes([shift]) + self._word(keep) + self._word(toggle))
        except XcpError as exc:
            if exc.code == ERR_CMD_UNKNOWN:
                self._modifies = False
            if exc.code in (ERR_CMD_UNKNOWN, ERR_OUT_OF_RANGE):
                raise UnsupportedError(f"MODIFY_BITS refused: {exc}") from exc
            raise

    def _mta_payload(self, address: int, extension: int = 0) -> bytes:
        return bytes([0x00, 0x00, extension & 0xFF]) + self._pack_address(address)

    def _set_mta(self, address: int, extension: int = 0) -> None:
        self.command(CMD_SET_MTA, self._mta_payload(address, extension))

    def get_id(self, kind: int = ID_A2L_NAME) -> str:
        """GET_ID: the answer says how long the identification is and whether it
        is in the answer itself; on CAN it hardly ever fits, and is uploaded
        from where the slave has put the MTA."""
        data = self.get_id_bytes(kind)
        return data.split(b"\x00", 1)[0].decode("latin-1").strip()

    def get_id_bytes(self, kind: int) -> bytes:
        r = self.command(CMD_GET_ID, bytes([kind]))
        order = ">I" if self._big_endian else "<I"
        length = struct.unpack(order, r[3:7])[0] if len(r) >= 7 else 0
        if not length:
            return b""  # the slave has none of this kind
        if r[0] & 0x02:
            # COMPRESSED_ENCRYPTED: bytes only the slave maker's own function
            # can read, allowed for the A2L file alone.
            self._say("GET_ID's answer is compressed or encrypted, and is not read")
            return b""
        return r[7 : 7 + length] if r[0] & 0x01 else self._upload(length)

    # --- the session ----------------------------------------------------------
    def session(self) -> Session:
        # Session status, protection status, STATE_NUMBER, session configuration id
        r = self.command(CMD_GET_STATUS)
        config = struct.unpack(">H" if self._big_endian else "<H", r[3:5])[0] if len(r) > 4 else 0
        found = Session(
            r[0] if r else 0,
            r[1] if len(r) > 1 else 0,
            r[2] if len(r) > 2 else 0,
            config,
        )
        if self.info is not None:
            self.info = replace(self.info, protection=found.protection, session=found.flags)
        return found

    def set_request(self, mode: int, config_id: int = 0) -> None:
        self.command(CMD_SET_REQUEST, bytes([mode]) + self._word(config_id))

    def get_version(self) -> tuple[int, int, int, int] | None:
        try:
            # reserved, protocol major and minor, transport major and minor
            r = self.command(CMD_LEVEL_1, bytes([SUB_GET_VERSION]), repeat=False)
        except (XcpError, TimeoutError):
            return None  # optional; CONNECT has said the major versions
        return (r[1], r[2], r[3], r[4]) if len(r) >= 5 else None

    def find_slaves(self, broadcast_id: int, extended: bool) -> list[FoundSlave]:
        """GET_SLAVE_ID on the broadcast identifier, identify by echo: every
        slave answers on its response identifier, with the pattern and the
        identifier it is sent commands on (Intel order, whatever its own)."""
        self._found = []
        try:
            # Mode 0: identify by echo.
            frame = bytes([CMD_TRANSPORT_LAYER, SUB_GET_SLAVE_ID]) + SLAVE_PATTERN + b"\x00"
            self._send_to(broadcast_id, extended, frame)
            time.sleep(SLAVE_WAIT)
        finally:
            found, self._found = self._found, None
        return list(dict.fromkeys(found))

    def takes_slave(self, data: bytes, can_id: int, extended: bool) -> bool:
        """An answer to GET_SLAVE_ID, while one is being asked, on whatever
        identifier it comes. On the thread that reads the bus."""
        found = self._found
        if found is None or len(data) < 8 or data[:4] != bytes([PID_RES]) + SLAVE_PATTERN:
            return False
        command = struct.unpack("<I", data[4:8])[0]
        found.append(
            FoundSlave(command & 0x1FFFFFFF, can_id, extended or bool(command & 0x80000000))
        )
        return True

    def store_calibration(self, wait: float = LONG_TIMEOUT) -> None:
        """SET_REQUEST to store, then GET_STATUS until the slave has cleared
        the request, which it does once its calibration is saved."""
        self.set_request(REQUEST_STORE_CAL)
        self._until_cleared(SESSION_STORE_CAL, wait)

    def set_freeze(self, segment: int, on: bool) -> None:
        self.command(CMD_SET_SEGMENT_MODE, bytes([PAG_FREEZE if on else 0, segment]))

    # --- flashing -------------------------------------------------------------
    def program_start(self) -> None:
        # reserved, COMM_MODE_PGM, MAX_CTO_PGM, MAX_BS_PGM, MIN_ST_PGM, QUEUE_SIZE_PGM
        r = self.command(CMD_PROGRAM_START)
        self._max_cto_pgm = r[2] if len(r) > 2 and r[2] >= 8 else self._max_cto
        block = len(r) > 4 and bool(r[1] & COMM_MASTER_BLOCK) and r[3] > 0
        self._pgm_block = (block, r[3], r[4]) if block else (False, 0, 0)

    def program_clear(self, address: int, size: int, extension: int = 0) -> None:
        self._set_mta(address, extension)
        # Mode 0, absolute: the range is a number of bytes from the MTA.
        payload = bytes([0x00, 0x00, 0x00]) + self._pack_address(size)
        self.command(CMD_PROGRAM_CLEAR, payload, mta=(address, extension))

    def program(self, address: int, data: bytes, extension: int = 0) -> None:
        self._set_mta(address, extension)
        fmt = self._program_format
        if fmt is not None:
            # After SET_MTA, which ends the format before it: compression,
            # encryption, programming method, access method.
            payload = bytes([fmt.compression, fmt.encryption, fmt.method, fmt.access])
            self.command(CMD_PROGRAM_FORMAT, payload)
        self._send_elements(
            CMD_PROGRAM,
            data,
            self._max_cto_pgm,
            address,
            extension,
            self._pgm_block,
            # Compressed or encrypted bytes do not move the MTA one for one,
            # so a lost answer cannot be put right by sending from an address.
            repeat=fmt is None,
        )

    #: PROGRAM_FORMAT sent before each PROGRAM, or None for plain data.
    _program_format: ProgramFormat | None = None

    def program_verify(self, kind: int, value: int | None = None) -> None:
        # The mode, the verification type, then the value, project specific.
        mode = VERIFY_RUN if value is None else VERIFY_VALUE
        payload = bytes([mode]) + self._word(kind) + self._pack_address(value or 0)
        self.command(CMD_PROGRAM_VERIFY, payload, repeat=False)

    def set_program_format(self, fmt: ProgramFormat | None) -> None:
        self._program_format = None if fmt is None or fmt.plain else fmt

    def pgm_processor(self) -> PgmProcessor | None:
        """GET_PGM_PROCESSOR_INFO, optional: None from a slave without it."""
        try:
            # PGM_PROPERTIES, MAX_SECTOR
            r = self.command(CMD_GET_PGM_PROCESSOR_INFO)
        except XcpError as exc:
            if exc.code != ERR_CMD_UNKNOWN:
                raise
            return None
        return PgmProcessor(r[0] if r else 0, r[1] if len(r) > 1 else 0)

    def sector(self, number: int) -> Sector:
        """GET_SECTOR_INFO three times: the start address, the length, then
        the name, which the slave puts the MTA at to be uploaded."""
        order = ">I" if self._big_endian else "<I"
        # Clear and program sequence numbers, programming method, the DWORD asked.
        r = self.command(CMD_GET_SECTOR_INFO, bytes([SECTOR_START, number]))
        clear, program, method = r[0], r[1], r[2]
        address = struct.unpack(order, r[3:7])[0]
        r = self.command(CMD_GET_SECTOR_INFO, bytes([SECTOR_LENGTH, number]))
        size = struct.unpack(order, r[3:7])[0]
        name = ""
        try:
            r = self.command(CMD_GET_SECTOR_INFO, bytes([SECTOR_NAME, number]))
            if r and r[0]:
                name = self._upload(r[0]).split(b"\x00", 1)[0].decode("latin-1").strip()
        except (XcpError, TimeoutError):
            pass  # a sector without a name is still a sector
        return Sector(number, name or f"sector {number}", address, size, clear, program, method)

    def program_prepare(self, address: int, size: int, extension: int = 0) -> None:
        self._set_mta(address, extension)
        # Not used, then the code's size in elements, a WORD.
        elements = -(-size // self._granularity)
        if elements > 0xFFFF:
            raise ValueError(f"PROGRAM_PREPARE takes at most 0xFFFF elements, not 0x{elements:X}")
        self.command(CMD_PROGRAM_PREPARE, b"\x00" + self._word(elements), mta=(address, extension))

    def program_end(self) -> None:
        # A PROGRAM of nothing is how XCP says a memory segment is complete.
        self.command(CMD_PROGRAM, bytes([0x00]))

    def program_reset(self) -> None:
        try:
            self.command(CMD_PROGRAM_RESET)
        except TimeoutError:
            pass  # a slave that resets at once has nobody left to answer
        self.info = None

    # --- calibration pages ------------------------------------------------------------
    def pages(self) -> list[CalPage]:
        """Asked of the slave: how many segments, how many pages each, where
        each segment is and whether the master may write a page. What the
        slave will not say is taken from the A2L's pages; a slave that says
        nothing at all has the A2L's pages, if it lists some."""
        try:
            # MAX_SEGMENT, PAG_PROPERTIES
            processor = self.command(CMD_GET_PAG_PROCESSOR_INFO)
        except XcpError as exc:
            if exc.code != ERR_CMD_UNKNOWN:
                raise
            if self.known_pages:
                return list(self.known_pages)
            raise UnsupportedError("the slave has no calibration pages to switch") from exc
        segments = processor[0]
        freezes = len(processor) > 1 and bool(processor[1] & PAG_FREEZE)
        listed = {(p.segment, p.number): p for p in self.known_pages}
        found = []
        for segment in range(segments):
            frozen = self._frozen(segment) if freezes else None
            # Mode 1: MAX_PAGES, ADDRESS_EXTENSION, MAX_MAPPING, compression, encryption
            standard = self.command(CMD_GET_SEGMENT_INFO, bytes([1, segment, 0, 0]))
            count, extension = standard[0], standard[1]
            address, size = self._segment_where(segment)
            for number in range(count):
                known = listed.get((segment, number), CalPage(segment, number))
                writable = known.writable
                try:
                    # PAGE_PROPERTIES, INIT_SEGMENT
                    properties = self.command(CMD_GET_PAGE_INFO, bytes([0, segment, number]))[0]
                    writable = bool(properties & PAGE_XCP_WRITES)
                except XcpError:
                    pass  # optional: the A2L's word stands
                found.append(
                    replace(
                        known,
                        address=address if address is not None else known.address,
                        size=size or known.size,
                        extension=extension,
                        writable=writable,
                        frozen=frozen,
                    )
                )
        return found

    def _frozen(self, segment: int) -> bool | None:
        """GET_SEGMENT_MODE: whether the segment is frozen; None from a slave
        that will not say."""
        try:
            # reserved, mode
            mode = self.command(CMD_GET_SEGMENT_MODE, bytes([0, segment]))
        except XcpError:
            return None
        return bool(mode[1] & PAG_FREEZE) if len(mode) > 1 else None

    def _segment_where(self, segment: int) -> tuple[int | None, int]:
        """GET_SEGMENT_INFO mode 0: the segment's address, then its length in
        elements. None and 0 from a slave that will not say."""
        order = ">I" if self._big_endian else "<I"
        try:
            # reserved, reserved, reserved, BASIC_INFO as a DWORD
            at = self.command(CMD_GET_SEGMENT_INFO, bytes([0, segment, 0, 0]))
            length = self.command(CMD_GET_SEGMENT_INFO, bytes([0, segment, 1, 0]))
        except XcpError:
            return None, 0
        size = struct.unpack(order, length[3:7])[0] * self._granularity
        return struct.unpack(order, at[3:7])[0], size

    def get_page(self, segment: int) -> tuple[int | None, int | None]:
        # reserved, reserved, PAGE_NUMBER
        ecu = self.command(CMD_GET_CAL_PAGE, bytes([PAGE_ECU, segment]))[2]
        xcp = self.command(CMD_GET_CAL_PAGE, bytes([PAGE_XCP, segment]))[2]
        return ecu, xcp

    def set_page(
        self, segment: int, page: int, ecu: bool = True, xcp: bool = True, every: bool = False
    ) -> None:
        mode = (PAGE_ECU if ecu else 0) | (PAGE_XCP if xcp else 0) | (PAGE_ALL if every else 0)
        self.command(CMD_SET_CAL_PAGE, bytes([mode, segment, page]))

    def copy_page(self, segment: int, source: int, target: int) -> None:
        self.command(CMD_COPY_CAL_PAGE, bytes([segment, source, segment, target]))

    def checksum(self, address: int, size: int, extension: int = 0) -> tuple[int | None, int, int]:
        self._set_mta(address, extension)
        # The block size is in elements.
        payload = bytes([0x00, 0x00, 0x00]) + self._pack_address(-(-size // self._granularity))
        order = ">I" if self._big_endian else "<I"
        try:
            r = self.command(CMD_BUILD_CHECKSUM, payload, mta=(address, extension))
        except XcpError as exc:
            # Too big a block: MTA_BLOCK_SIZE_ALIGN, then the most it sums.
            if exc.code == ERR_OUT_OF_RANGE and len(exc.data) >= 6:
                exc.max_block = struct.unpack(order, exc.data[2:6])[0] or None
            raise
        # The checksum type, two reserved bytes, then the checksum as a DWORD.
        return r[0], struct.unpack(order, r[3:7])[0], 4

    # --- DAQ lists ------------------------------------------------------------------
    def _word(self, value: int) -> bytes:
        return struct.pack(">H" if self._big_endian else "<H", value)

    def daq_processor(self) -> daq.Processor:
        """GET_DAQ_PROCESSOR_INFO and GET_DAQ_RESOLUTION_INFO, both optional:
        what a slave without one says nothing of is the A2L's DAQ block."""
        known = self.known_processor
        try:
            # Parsed with the PID in front, as the slave sent them.
            answer = bytes([PID_RES]) + self.command(daq.CMD_GET_DAQ_PROCESSOR_INFO)
        except XcpError as exc:
            if exc.code != ERR_CMD_UNKNOWN or known is None:
                raise
            self._say("GET_DAQ_PROCESSOR_INFO unknown: the A2L's DAQ block is used")
            return replace(known, granularity=self._granularity)
        processor = daq.parse_processor(answer, self._big_endian)
        try:
            answer = bytes([PID_RES]) + self.command(daq.CMD_GET_DAQ_RESOLUTION_INFO)
        except XcpError as exc:
            if exc.code != ERR_CMD_UNKNOWN or known is None:
                raise
            self._say("GET_DAQ_RESOLUTION_INFO unknown: the A2L's DAQ block is used")
            processor = replace(
                processor,
                timestamp_size=known.timestamp_size if processor.timestamp_size else 0,
                timestamp_tick=known.timestamp_tick,
                timestamp_fixed=known.timestamp_fixed,
                max_entry_size=known.max_entry_size,
                entry_granularity=known.entry_granularity,
            )
        else:
            processor = daq.with_resolution(processor, answer, self._big_endian)
        return replace(processor, granularity=self._granularity)

    def daq_lists(self, processor: daq.Processor) -> list[daq.StaticList]:
        """GET_DAQ_LIST_INFO for each list, optional: a slave without it has
        the lists of the A2L's DAQ block."""
        known = {each.number: each for each in self.known_lists}
        lists = []
        for number in range(processor.max_daq):
            try:
                answer = self.command(daq.CMD_GET_DAQ_LIST_INFO, bytes([0]) + self._word(number))
            except XcpError as exc:
                if exc.code != ERR_CMD_UNKNOWN or not known:
                    raise
                self._say("GET_DAQ_LIST_INFO unknown: the A2L's DAQ lists are used")
                return [known[n] for n in sorted(known) if n < processor.max_daq]
            lists.append(daq.parse_list_info(number, bytes([PID_RES]) + answer, self._big_endian))
        return lists

    def daq_events(self, processor: daq.Processor) -> list[daq.Event]:
        """GET_DAQ_EVENT_INFO for each channel, its name uploaded from where
        the slave puts the MTA. Optional: a slave without it gives []."""
        events = []
        for channel in range(processor.max_events):
            try:
                answer = self.command(daq.CMD_GET_DAQ_EVENT_INFO, bytes([0]) + self._word(channel))
            except XcpError as exc:
                if exc.code == ERR_CMD_UNKNOWN:
                    return []
                raise
            length = answer[2] if len(answer) > 2 else 0
            name = ""
            if length:
                try:
                    name = self._upload(length).split(b"\x00", 1)[0].decode("latin-1")
                except (XcpError, TimeoutError):
                    pass  # a name is a nicety; the event is still one
            events.append(daq.parse_event_info(channel, bytes([PID_RES]) + answer, name))
        return events

    def daq_start(self, plan: daq.Plan, processor: daq.Processor) -> dict[int, int]:
        """The lists made (dynamic) or cleared (static), their entries written,
        their mode and event set, each selected, and all started at once."""
        word = self._word
        # Whatever was running stops first: a slave will not have lists
        # changed under it while it sends them.
        self.command(daq.CMD_START_STOP_SYNCH, bytes([daq.SYNCH_STOP_ALL]))
        # A predefined list is the slave's, made and filled already.
        made = [each for each in plan.lists if not each.predefined]
        if plan.dynamic:
            # In this order and no other: every ALLOC_ODT before any
            # ALLOC_ODT_ENTRY, as the standard has it.
            self.command(daq.CMD_FREE_DAQ)
            if made:
                self.command(daq.CMD_ALLOC_DAQ, bytes([0]) + word(len(made)))
            for each in made:
                count = bytes([len(each.odts)])
                self.command(daq.CMD_ALLOC_ODT, bytes([0]) + word(each.number) + count)
            for each in made:
                for index, odt in enumerate(each.odts):
                    sizes = bytes([index, len(odt.entries)])
                    self.command(daq.CMD_ALLOC_ODT_ENTRY, bytes([0]) + word(each.number) + sizes)
        else:
            for each in made:
                self.command(daq.CMD_CLEAR_DAQ_LIST, bytes([0]) + word(each.number))
        for each in made:
            for index, odt in enumerate(each.odts):
                where = bytes([0]) + word(each.number) + bytes([index, 0])
                self.command(daq.CMD_SET_DAQ_PTR, where)
                for entry in odt.entries:
                    # No bit offset: whole elements, which the size counts.
                    # The pointer moves on by itself.
                    elements = entry.size // processor.granularity
                    payload = bytes([0xFF, elements, entry.extension & 0xFF])
                    self.command(daq.CMD_WRITE_DAQ, payload + self._pack_address(entry.address))
        mode = daq.MODE_TIMESTAMP if processor.timestamp_size else 0
        for each in plan.lists:
            # The list's prescaler, 1 for every time the event happens; priority 0.
            every = bytes([min(max(each.prescaler, 1), 0xFF), 0])
            payload = bytes([mode]) + word(each.number) + word(each.event) + every
            self.command(daq.CMD_SET_DAQ_LIST_MODE, payload)
        first_pids = self._select([each.number for each in plan.lists])
        self._listen_for(plan)
        if plan.lists:
            self.command(daq.CMD_START_STOP_SYNCH, bytes([daq.SYNCH_START_SELECTED]))
        return first_pids

    def daq_stop(self) -> None:
        self.command(daq.CMD_START_STOP_SYNCH, bytes([daq.SYNCH_STOP_ALL]))

    def _select(self, numbers: list[int]) -> dict[int, int]:
        first_pids = {}
        for number in numbers:
            answer = self.command(
                daq.CMD_START_STOP_DAQ_LIST, bytes([daq.SELECT]) + self._word(number)
            )
            first_pids[number] = answer[0] if answer else 0
        return first_pids

    def _until_cleared(self, flag: int, wait: float) -> None:
        deadline = time.monotonic() + wait
        while self.session().flags & flag:
            if time.monotonic() > deadline:
                raise TimeoutError
            time.sleep(STORE_POLL)

    def store_daq(
        self, numbers: list[int], resume: bool, config_id: int, wait: float = LONG_TIMEOUT
    ) -> None:
        """The lists selected, since the slave stores those, then SET_REQUEST
        with the configuration ID, and GET_STATUS until the slave has done.
        Starting the lists cleared their selection."""
        self._select(numbers)
        mode = REQUEST_STORE_DAQ_RESUME if resume else REQUEST_STORE_DAQ_NO_RESUME
        self.set_request(mode, config_id)
        self._until_cleared(SESSION_STORE_DAQ, wait)

    def clear_stored_daq(self, wait: float = LONG_TIMEOUT) -> None:
        self.set_request(REQUEST_CLEAR_DAQ)
        self._until_cleared(SESSION_CLEAR_DAQ, wait)

    def daq_start_stored(self, plan: daq.Plan, start: bool = True) -> dict[int, int] | None:
        """Stored lists are set up already, mode and event too: selected and
        started, nothing written. Lists the slave is sending are left alone."""
        if not start:
            self._listen_for(plan)
            return None
        first_pids = self._select([each.number for each in plan.lists])
        self._listen_for(plan)
        if plan.lists:
            self.command(daq.CMD_START_STOP_SYNCH, bytes([daq.SYNCH_START_SELECTED]))
        return first_pids

    def _listen_for(self, plan: daq.Plan) -> None:
        """The identifiers the lists come on: the A2L's, and each list's own as
        GET_DAQ_ID says, where the slave has it. Asked before the lists start,
        so that their first packets are not missed."""
        ids = set(self.known_daq_ids)
        if self._asks_daq_id:
            for each in plan.lists:
                try:
                    # CAN_ID_FIXED, reserved, then the identifier as a DWORD
                    answer = self.command(
                        CMD_TRANSPORT_LAYER,
                        bytes([SUB_GET_DAQ_ID]) + self._word(each.number),
                        repeat=False,
                    )
                except (XcpError, TimeoutError):
                    self._asks_daq_id = False  # optional: asked no more this session
                    break
                if len(answer) >= 7:
                    can_id = struct.unpack(">I" if self._big_endian else "<I", answer[3:7])[0]
                    extended = bool(can_id & 0x80000000) or self.extended
                    ids.add((can_id & 0x1FFFFFFF, extended))
        ids.discard((self.res_id, self.extended))
        self.daq_ids = frozenset(ids)

    def close(self) -> None:
        self._answers.close()
