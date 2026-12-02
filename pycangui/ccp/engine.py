# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""CCP over CAN, as an engine the calibration pane can select.

It implements the same interface as the XCP engine -- connect, seed and key,
read an address, write an address -- so everything above it is unchanged: the
A2L, the conversions, the polling, the plot. That interface was written for a
different implementation of XCP; that CCP fits it without alteration is a
better test of it than another XCP engine would have been.

What the pane has to know about, because CCP asks for it and XCP does not, is
the station address: one number, in one box, and nothing else differs on
screen.
"""

from __future__ import annotations

import queue
import struct
import time
from dataclasses import replace

from pycangui.ccp import (
    ACKNOWLEDGE,
    CMD_BUILD_CHKSUM,
    CMD_CLEAR_MEMORY,
    CMD_CONNECT,
    CMD_DISCONNECT,
    CMD_DNLOAD,
    CMD_DNLOAD_6,
    CMD_GET_ACTIVE_CAL_PAGE,
    CMD_GET_DAQ_SIZE,
    CMD_GET_SEED,
    CMD_MOVE,
    CMD_PROGRAM,
    CMD_PROGRAM_6,
    CMD_SELECT_CAL_PAGE,
    CMD_SET_DAQ_PTR,
    CMD_SET_MTA,
    CMD_SHORT_UP,
    CMD_START_STOP,
    CMD_START_STOP_ALL,
    CMD_UNLOCK,
    CMD_UPLOAD,
    CMD_WRITE_DAQ,
    COUNTER_WRAP,
    DAQ_PREPARE,
    DAQ_START,
    DAQ_STOP,
    DTO_BYTES,
    LAST_DTO_PID,
    MOST_DAQ_LISTS,
    MOST_PER_ELEMENT,
    MOST_PER_FRAME,
    NOT_THERE,
    PID_EVENT,
    PID_RETURN,
    RESOURCE_DAQ,
    RESOURCE_PGM,
    RETURN_CODES,
    SIX,
)
from pycangui.core.bus import BusManager, Frame
from pycangui.core.components import register_component
from pycangui.xcp import CalPage, ConnectInfo, daq
from pycangui.xcp.engine import LONG_TIMEOUT, NO_ID, AnswerTap, UnsupportedError, XcpEngine


class CcpError(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(RETURN_CODES.get(code, f"0x{code:02X}"))
        self.code = code


@register_component("xcp", "ccp-builtin", "CCP on CAN, implemented in pycangui")
class CanCcpEngine(XcpEngine):
    """CCP on CAN over the shared python-can bus.

    ``XcpEngine`` is the interface the pane speaks, not a statement about the
    protocol: the pane asks for an address and gets bytes back, and which of
    the two protocols carried them is this class's business.
    """

    protocol = "CCP"
    #: The pane shows a station address box for an engine that has this.
    needs_station = True
    pgm_resource = RESOURCE_PGM
    #: One active page, which the ECU uses and the master reads and writes.
    pages_apart = False
    #: DAQ packets go up to 0xFD; 0xFE is an event message, 0xFF an answer.
    last_dto_pid = LAST_DTO_PID
    daq_resource = RESOURCE_DAQ
    #: CONNECT says nothing of what is protected: GET_SEED is asked.
    says_protection = False

    def __init__(self, bus: BusManager, ctx=None) -> None:
        self._bus = bus
        self._responses: queue.Queue = queue.Queue()
        self.cmd_id = NO_ID
        self.res_id = NO_ID
        self.extended = False
        self.station = 0
        #: Sent with every command and echoed in the answer. Not checked
        #: against the answer: slaves in the field are careless with it, and
        #: refusing a good answer over a counter would be pedantry that costs
        #: somebody an afternoon.
        self._counter = 0
        self.info: ConnectInfo | None = None
        #: Whether the slave has DNLOAD_6 and PROGRAM_6, by command: None
        #: until one is tried, False once refused, for the rest of the connection.
        self._six: dict[int, bool | None] = {}
        #: The slave's DAQ lists, as GET_DAQ_SIZE described them on connecting.
        self._daq_lists: list[daq.StaticList] = []
        #: The DAQ events, which a CCP slave cannot be asked for: the A2L's
        #: RASTERs, given to it by the manager.
        self.known_events: tuple[daq.Event, ...] = ()
        #: The A2L's ties of lists to rasters (QP_BLOB), by list number.
        self.known_lists: dict[int, tuple[int, ...]] = {}
        #: The lists started last, to stop one by one where the slave has no
        #: START_STOP_ALL; and whether it has, None until tried.
        self._running: list[int] = []
        self._all: bool | None = None
        self._answers = AnswerTap(bus, self)

    # --- plumbing -----------------------------------------------------------
    def set_ids(self, cmd_id: int, res_id: int, extended: bool) -> None:
        self.cmd_id, self.res_id, self.extended = cmd_id, res_id, extended

    def set_station(self, station: int) -> None:
        """Which controller on these identifiers is being talked to."""
        self.station = station

    def owns_frame(self, frame: Frame) -> str | None:
        if self.cmd_id == NO_ID or frame.extended != self.extended:
            return None
        if frame.can_id == self.cmd_id:
            return "CCP cmd"
        if frame.can_id == self.res_id:
            return "CCP resp"
        return None

    def command(self, code: int, payload: bytes = b"", timeout: float = 1.0) -> bytes:
        """Send one command and return the five data bytes of its answer."""
        if self.cmd_id == NO_ID:
            raise CcpError(0x36)  # nothing has said where the slave is
        while not self._responses.empty():  # drop stale answers
            self._responses.get_nowait()
        self._counter = (self._counter + 1) % COUNTER_WRAP
        frame = bytes([code, self._counter]) + payload
        self._bus.send(self.cmd_id, frame.ljust(8, b"\x00"), extended=self.extended)
        deadline = time.monotonic() + timeout
        while True:
            try:
                data = self._responses.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty as exc:
                raise TimeoutError from exc
            if not data or data[0] != PID_EVENT:
                break  # an event message is not the answer being waited for
        if len(data) < 3 or data[0] != PID_RETURN:
            raise CcpError(0x31)  # not a command return message at all
        if data[1] != ACKNOWLEDGE:
            raise CcpError(data[1])
        return bytes(data[3:])

    # --- what the pane asks for ---------------------------------------------
    def connect(self) -> ConnectInfo:
        # The station address goes out little-endian: the one place in CCP
        # that is not Motorola order, and the standard says so explicitly.
        self.command(CMD_CONNECT, struct.pack("<H", self.station))
        # CCP reports no resources and no byte order, so there is nothing to
        # read them out of: big-endian is the protocol's own order, and what
        # is protected is discovered by being refused.
        self.info = ConnectInfo(resources=0, big_endian=True, max_cto=8, max_dto=8)
        self._six = {}  # another slave, perhaps: tried afresh
        self._daq_lists, self._running, self._all = [], [], None
        return self.info

    def disconnect(self) -> None:
        # Temporary rather than end of session: the pane's Disconnect means
        # "stop talking to it", and ending the session drops the calibration
        # unlock, which somebody reconnecting has to do again for no reason.
        self.command(CMD_DISCONNECT, bytes([0x00, 0x00]) + struct.pack("<H", self.station))
        self.info = None

    def get_seed(self, resource: int) -> bytes:
        answer = self.command(CMD_GET_SEED, bytes([resource]))
        # The first byte says whether that resource is protected at all; the
        # rest is the seed. None for one that is not: nothing to unlock.
        return answer[1:] if answer[:1] != b"\x00" else b""

    def unlock(self, key: bytes) -> None:
        self.command(CMD_UNLOCK, key[:MOST_PER_FRAME])

    def read(self, address: int, size: int, extension: int = 0) -> bytes:
        if size <= MOST_PER_FRAME:
            # SHORT_UP carries the address with it, so one frame does it.
            where = bytes([size, extension & 0xFF]) + struct.pack(">I", address)
            return self.command(CMD_SHORT_UP, where)[:size]
        self._set_mta(address, extension)
        out = b""
        while len(out) < size:
            want = min(MOST_PER_FRAME, size - len(out))
            out += self.command(CMD_UPLOAD, bytes([want]))[:want]
        return out

    def write(self, address: int, data: bytes, extension: int = 0) -> None:
        self._set_mta(address, extension)
        self._send(CMD_DNLOAD, CMD_DNLOAD_6, data)

    def _send(self, five: int, six: int, data: bytes) -> None:
        """DNLOAD (PROGRAM) from where the MTA is: six bytes a frame with
        DNLOAD_6 (PROGRAM_6) while at least six are left and the slave has
        it, five with a size byte otherwise. A slave that refuses the six is
        asked for the same bytes in fives, and not asked for six again."""
        at = 0
        while at < len(data):
            if len(data) - at >= SIX and self._six.get(six) is not False:
                try:
                    self.command(six, data[at : at + SIX])
                except CcpError as exc:
                    if exc.code not in NOT_THERE or self._six.get(six):
                        raise
                    self._six[six] = False  # refused: the MTA has not moved
                else:
                    self._six[six] = True
                    at += SIX
                    continue
            chunk = data[at : at + MOST_PER_FRAME]
            self.command(five, bytes([len(chunk)]) + chunk)
            at += len(chunk)

    # --- flashing -------------------------------------------------------------
    # CCP has no PROGRAM_START and no reset: a session is unlocked for PGM,
    # cleared, programmed, and that is all the standard says about it.
    def program_clear(self, address: int, size: int, extension: int = 0) -> None:
        self._set_mta(address, extension)
        self.command(CMD_CLEAR_MEMORY, struct.pack(">I", size), timeout=LONG_TIMEOUT)

    def program(self, address: int, data: bytes, extension: int = 0) -> None:
        self._set_mta(address, extension)
        self._send(CMD_PROGRAM, CMD_PROGRAM_6, data)

    def checksum(self, address: int, size: int, extension: int = 0) -> tuple[int | None, int, int]:
        self._set_mta(address, extension)
        answer = self.command(CMD_BUILD_CHKSUM, struct.pack(">I", size), timeout=LONG_TIMEOUT)
        # How many bytes the checksum has, then the checksum. Which algorithm
        # made it, CCP does not say: that is the ECU's own business.
        width = max(1, min(answer[0], 4))
        return None, int.from_bytes(answer[1 : 1 + width], "big"), width

    # --- calibration pages ----------------------------------------------------------
    # CCP knows a page by the address it starts at, and has no way to list
    # them: the A2L's DEFINED_PAGES does that. The active page is the one the
    # ECU works from, and the master writes whichever page's addresses it
    # writes to.
    def pages(self) -> list[CalPage]:
        if not self.known_pages:
            raise UnsupportedError(
                "a CCP slave cannot list its calibration pages, and the A2L's "
                "DEFINED_PAGES lists none"
            )
        return list(self.known_pages)

    def _page(self, number: int) -> CalPage:
        for page in self.known_pages:
            if page.number == number and page.address is not None:
                return page
        raise UnsupportedError(f"the A2L's DEFINED_PAGES has no page {number}")

    def get_page(self, segment: int = 0) -> tuple[int | None, int | None]:
        # The address extension and address of the active page's start.
        answer = self.command(CMD_GET_ACTIVE_CAL_PAGE)
        extension, address = answer[0], struct.unpack(">I", answer[1:5])[0]
        for page in self.known_pages:
            if page.address == address and page.extension == extension:
                return page.number, page.number
        return None, None

    def set_page(
        self, segment: int, page: int, ecu: bool = True, xcp: bool = True, every: bool = False
    ) -> None:
        chosen = self._page(page)
        self._set_mta(chosen.address, chosen.extension)
        self.command(CMD_SELECT_CAL_PAGE)

    def copy_page(self, segment: int, source: int, target: int) -> None:
        # MOVE copies from MTA 0 to MTA 1.
        start, end = self._page(source), self._page(target)
        self._set_mta(start.address, start.extension)
        self._set_mta(end.address, end.extension, mta=1)
        size = min(start.size, end.size)
        self.command(CMD_MOVE, struct.pack(">I", size), timeout=LONG_TIMEOUT)

    # --- DAQ lists ------------------------------------------------------------------
    # A CCP slave's lists are its own, so static: GET_DAQ_SIZE says how many
    # ODTs one has and its first PID, and clears it. An ODT holds seven bytes
    # after its PID, in elements of one, two or four. No timestamps: a value
    # is timed by when it arrives. Which event a list is on is said when it
    # is started, and what the events are only the A2L knows.
    def offers_daq(self, info: ConnectInfo) -> bool:
        return True  # CONNECT says nothing of what the slave has: it is asked

    def _dto_id(self) -> bytes:
        """The identifier the packets are to come on, bit 31 set for 29 bits."""
        return struct.pack(">I", self.res_id | (0x80000000 if self.extended else 0))

    def _daq_size(self, number: int) -> tuple[int, int]:
        """GET_DAQ_SIZE: a list's ODTs and first PID. It clears and stops it."""
        answer = self.command(CMD_GET_DAQ_SIZE, bytes([number, 0]) + self._dto_id())
        return answer[0], answer[1]

    def daq_processor(self) -> daq.Processor:
        lists = []
        for number in range(MOST_DAQ_LISTS):
            try:
                size, _first = self._daq_size(number)
            except CcpError as exc:
                if not lists:
                    raise UnsupportedError(str(exc)) from exc
                break  # past the last list, for a slave that says so this way
            if not size:
                break  # no list by that number: the standard's way of saying so
            lists.append(daq.StaticList(number, size, DTO_BYTES))
        if not lists:
            raise UnsupportedError("the slave has no DAQ lists")
        self._daq_lists = lists
        return daq.Processor(
            dynamic=False,
            max_daq=len(lists),
            id_field=daq.ID_ABSOLUTE,
            prescaler=True,
            max_entry_size=MOST_PER_ELEMENT,
        )

    def daq_lists(self, processor: daq.Processor) -> list[daq.StaticList]:
        """The slave's lists, each tied to its raster where the A2L ties it to
        just one: an ECU that runs a list at one rate refuses it on another."""
        lists = []
        for each in self._daq_lists:
            rasters = self.known_lists.get(each.number, ())
            fixed = rasters[0] if len(rasters) == 1 else None
            lists.append(replace(each, fixed_event=fixed))
        return lists

    def daq_events(self, processor: daq.Processor) -> list[daq.Event]:
        return list(self.known_events)

    def daq_start(self, plan: daq.Plan, processor: daq.Processor) -> dict[int, int]:
        """Each list cleared and its first PID read, its elements written one
        by one, then prepared on its event and all started together -- or
        started one by one, where the slave has no START_STOP_ALL."""
        self.daq_stop()
        first_pids = {}
        for each in plan.lists:
            _size, first_pids[each.number] = self._daq_size(each.number)
            for index, odt in enumerate(each.odts):
                for element, entry in enumerate(odt.entries):
                    # Set for every element: the standard does not say the
                    # pointer moves on by itself.
                    self.command(CMD_SET_DAQ_PTR, bytes([each.number, index, element]))
                    where = bytes([entry.size, entry.extension & 0xFF])
                    self.command(CMD_WRITE_DAQ, where + struct.pack(">I", entry.address))
        together = self._all is not False
        for each in plan.lists:
            self._start_stop(DAQ_PREPARE if together else DAQ_START, each)
        self._running = [each.number for each in plan.lists]
        if plan.lists and together and not self._start_stop_all(DAQ_START):
            for each in plan.lists:
                self._start_stop(DAQ_START, each)
        return first_pids

    def _start_stop(self, mode: int, each: daq.DaqList) -> None:
        """START_STOP: the list, its last ODT, its event and its prescaler."""
        last = max(len(each.odts) - 1, 0)
        every = struct.pack(">H", min(max(each.prescaler, 1), 0xFFFF))
        payload = bytes([mode, each.number, last, each.event & 0xFF]) + every
        self.command(CMD_START_STOP, payload)

    def _start_stop_all(self, mode: int) -> bool:
        """START_STOP_ALL, which is optional: False where the slave has none."""
        if self._all is False:
            return False
        try:
            self.command(CMD_START_STOP_ALL, bytes([mode]))
        except CcpError as exc:
            if exc.code not in NOT_THERE:
                raise
            self._all = False
            return False
        self._all = True
        return True

    def daq_stop(self) -> None:
        if not self._start_stop_all(DAQ_STOP):
            for number in self._running:
                self.command(CMD_START_STOP, bytes([DAQ_STOP, number, 0, 0, 0, 1]))
        self._running = []

    def _set_mta(self, address: int, extension: int = 0, mta: int = 0) -> None:
        """Point one of the slave's transfer addresses at somewhere: MTA 0, which
        everything uses, or MTA 1, which MOVE copies to."""
        self.command(CMD_SET_MTA, bytes([mta, extension & 0xFF]) + struct.pack(">I", address))

    def close(self) -> None:
        self._answers.close()
