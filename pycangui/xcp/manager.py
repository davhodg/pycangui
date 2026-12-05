# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""XCP pane logic: A2L handling, seed-and-key, read/write, measurement polling.

A measurement ticked for the plot is measured one of two ways: polled, asked
for over and over, or by DAQ, sent by the ECU itself on one of its events with
its own timestamp. Which is ``rate``: an event, or None for polled. DAQ is
used where the slave has it; what the lists cannot hold is polled instead,
and the log says why.

The protocol itself lives behind an :class:`~pycangui.xcp.engine.XcpEngine`
chosen from the component registry, so a different implementation (a Rust or C
library, or another transport) can be dropped in without touching this file or
the GUI. Commands run on a worker thread because they block on the slave.
"""

from __future__ import annotations

import math
import queue
import threading
import time
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from pycangui.ccp import engine as _ccp_engine  # noqa: F401  (registers the CCP engine)
from pycangui.core import named_values, seedkey, workspace_files
from pycangui.core.bus import BusManager, Frame
from pycangui.core.components import COMPONENTS
from pycangui.core.context import Context
from pycangui.core.hooks import Hooks
from pycangui.core.signals import SignalHub
from pycangui.uds import images
from pycangui.xcp import (
    DATATYPES,
    ERR_OUT_OF_RANGE,
    EV_DAQ_OVERLOAD,
    EV_ECU_STATE_CHANGE,
    EV_SESSION_TERMINATED,
    ID_A2L_FILE,
    ID_NAMES,
    REQUEST_CLEAR_CAL_LOST,
    REQUEST_CLEAR_DAQ_LOST,
    RESOURCE_CAL,
    RESOURCE_DAQ,
    SESSION_CAL_LOST,
    SESSION_DAQ_LOST,
    SESSION_DAQ_RUNNING,
    SESSION_RESUME,
    SESSION_STORE_CAL,
    CalPage,
    calset,
    checksum,
    decode_value,
    encode_value,
    sets,
)
from pycangui.xcp import daq as daqs
from pycangui.xcp import transfer as plans
from pycangui.xcp.a2l import MOST_AT_ONCE, A2l, Area, Parameter
from pycangui.xcp.engine import DEFAULT_TIMEOUTS, UnsupportedError, XcpEngine, XcpError

#: An engine is named "<protocol>-<implementation>", so that the list says
#: both things it has to: which protocol it speaks, and whose code speaks
#: it. An engine calling into a Rust library would be "xcp-rust" beside
#: "xcp-builtin".
DEFAULT_COMPONENT = "xcp-builtin"

#: Where each measurement's chosen rate is kept: its event, or None for polled.
RATES_KEY = "xcp.rates"
#: The DAQ lists last stored in a slave: the configuration ID, what was
#: ticked and on which events, the plan, each list's first PID, and whether
#: they start at power-up. Kept to take the lists up again on connecting.
STORED_KEY = "xcp.daq.stored"
#: The prescalers offered on each event, where the slave has them: every
#: second, fifth and tenth time. One giving another event's period is left out.
PRESCALERS = (2, 5, 10)
#: How long after a change of what is measured the DAQ lists are set up
#: again: ticking several in a row sets them up once, not once for each.
REBUILD_AFTER_MS = 300
#: How often a value measured by DAQ is shown in the pane, in seconds. Every
#: one goes to the signal hub; the pane has no use for a hundred a second.
SHOW_EVERY = 0.1
#: How far the ECU's clock may run slow of pycangui's, as a share: the
#: offset between them is let rise by this much of the time gone by.
CLOCK_DRIFT = 1e-4
#: A jump this large, in seconds, is the ECU starting its clock again.
CLOCK_RESET = 0.5

#: How a file is written to the slave: PROGRAM, for flash, or DOWNLOAD, for
#: memory that is written like RAM.
PROGRAM, DOWNLOAD = "program", "download"
#: How what was written is checked afterwards.
VERIFY_CHECKSUM, VERIFY_READ_BACK, VERIFY_NONE = "checksum", "read back", "none"


@dataclass(frozen=True)
class FlashOptions:
    """How the Transfer tab's Program button goes about it."""

    write_with: str = PROGRAM
    #: Erase each area the file has bytes for before writing any of them.
    clear: bool = True
    #: Seed and key for the resource first: PGM to program, CAL to download.
    unlock: bool = True
    verify: str = VERIFY_CHECKSUM
    #: The checksum to compare with. None takes the one an XCP slave says it
    #: used; CCP does not say, so for CCP one has to be chosen to compare.
    checksum_kind: int | None = None
    #: PROGRAM_RESET at the end, which XCP has and CCP does not.
    reset: bool = False
    #: Write the file's bytes that are in no area too.
    outside_too: bool = False
    #: Code downloaded to the slave before programming, each segment after
    #: a PROGRAM_PREPARE: a flash driver, for a slave that needs one.
    driver: images.Image | None = None
    #: PROGRAM_VERIFY once everything is written: what the slave checks
    #: (VERIFY_*), or None not to ask; and the value it checks against, or
    #: None for it to run its own check.
    slave_verify: int | None = None
    verify_value: int | None = None


class _CancelledError(Exception):
    pass


class VerifyError(Exception):
    """What was written does not read back, or sum, as the file has it."""


class XcpManager(QObject):
    result = Signal(str)
    connected = Signal(bool)
    a2l_loaded = Signal(int)  # number of parameters
    value = Signal(str, float)  # parameter name, physical value
    progress = Signal(str, int, int)  # what, done, out of
    transferring = Signal(bool)  # a transfer started or finished
    transferred = Signal(bool)  # a transfer finished: True if all of it was done
    #: A curve or a map has been worked out afresh -- its number of points read
    #: from the slave -- and its values have new names: its name.
    reshaped = Signal(str)
    #: Text read from an ASCII characteristic: its name, and the text.
    text = Signal(str, str)
    #: One value asked for by ``read_value``: its name, the physical value or
    #: None, and why there is none or None. Every such read gets exactly one,
    #: a failure included -- a custom pane's polling waits on it.
    answered = Signal(str, object, object)
    #: The calibration pages, as last read: every page, and each segment's
    #: (ECU's page, master's page) by segment number. Empty for none known.
    paged = Signal(object, object)
    #: The DAQ events measurements can be put on, as a list of daq.Event;
    #: empty when the slave has no DAQ, or is not connected.
    events_known = Signal(object)
    #: A calibration set being read, written or compared: what, done, out of.
    set_step = Signal(str, int, int)
    #: A set compared with the ECU: the differences (calset.Difference), and the file.
    compared = Signal(object, str)
    #: A set job has ended, however it ended.
    set_finished = Signal()
    #: From the worker: the DAQ lists should be set up again.
    _daq_wanted = Signal()
    #: From the thread that reads the bus: the slave ended the session.
    _session_over = Signal()
    #: The slaves GET_SLAVE_ID found, as a list of FoundSlave.
    slaves_found = Signal(object)
    #: The slave's flash sectors, as areas for the Transfer tab.
    sectors_found = Signal(object)
    #: DAQ lists stored in the slave, taken up on connecting: the names they
    #: measure, for the view to tick.
    daq_resumed = Signal(object)
    #: From the worker: stored lists to take up, and what to keep of a store.
    _take_up = Signal(object)
    _keep_stored = Signal(object)
    #: Where the A2L uploaded from the slave was saved.
    a2l_fetched = Signal(str)

    def __init__(self, bus: BusManager, hooks: Hooks, signals: SignalHub, ctx: Context) -> None:
        super().__init__()
        self._bus = bus
        self._hooks = hooks
        self._signals = signals
        self._ctx = ctx
        self.a2l: A2l | None = None
        self.engine: XcpEngine | None = None
        #: What the slave said GET_ID was on connecting: its A2L's name, or "".
        self.slave_id = ""
        self.component_name = str(ctx.settings.get("components.xcp", DEFAULT_COMPONENT))
        self._connected = False
        self._polled: dict[str, Parameter] = {}
        self._jobs: queue.Queue = queue.Queue()
        #: A transfer is running; polling holds back until it is done.
        self._busy = False
        self._cancel = threading.Event()
        self._poll_timer = QTimer(self, interval=100, timeout=self._poll)
        self._worker = threading.Thread(target=self._run, name="xcp", daemon=True)
        self._worker.start()
        bus.disconnected.connect(lambda: self.set_connected(False))
        #: Measurement polling waits while pycangui's own traffic is paused.
        self._paused = False
        #: The calibration pages, and which each segment is on: see ``paged``.
        self.pages: list[CalPage] = []
        self.active: dict[int, tuple[int | None, int | None]] = {}
        # --- DAQ ---
        #: What the slave said of its DAQ, or None where it has none.
        self._processor: daqs.Processor | None = None
        self._static_lists: list[daqs.StaticList] | None = None
        #: The events the slave described, and those the A2L does.
        self._slave_events: list[daqs.Event] = []
        #: Each measurement's chosen event, or None for polled, by name.
        saved = ctx.settings.get(RATES_KEY, {})
        #: By name: an event, [event, prescaler], or None for polled.
        self._rates: dict = dict(saved) if isinstance(saved, dict) else {}
        #: What the running lists hold, and how to read their packets.
        self._decoder: daqs.Decoder | None = None
        self._daq_names: set[str] = set()
        self._daq_params: dict[str, Parameter] = {}
        self._daq_key: tuple | None = None
        #: The plan the running lists follow, and their first PIDs.
        self._daq_plan: daqs.Plan | None = None
        self._daq_first: dict[int, int] = {}
        #: Each list's offset from the ECU's clock to pycangui's, and when it was.
        self._clock: dict[int, tuple[float, float]] = {}
        self._shown_at: dict[str, float] = {}
        self._daq_timer = QTimer(self, singleShot=True, interval=REBUILD_AFTER_MS)
        self._daq_timer.timeout.connect(self._rebuild_daq)
        self._daq_wanted.connect(self._daq_timer.start)
        self._session_over.connect(self._on_session_over)
        self._take_up.connect(self._on_take_up)
        self._keep_stored.connect(self._on_keep_stored)
        #: Packets flagged after a lost DAQ cycle: how many were said, and when.
        self._overloads_said = (0, 0.0)
        #: DAQ cycles the slave said it lost with EV_DAQ_OVERLOAD.
        self._overload_events = 0
        #: The most bytes the slave sums at once, from its own refusal.
        self._sum_most: int | None = None
        if (pause := getattr(ctx, "pause", None)) is not None:
            self._paused = pause.paused
            pause.changed.connect(self.set_paused)
        self._make_engine()

    # --- component --------------------------------------------------------------
    @property
    def protocol(self) -> str:
        """What the engine in use speaks, for the log to say so."""
        return getattr(self.engine, "protocol", "XCP")

    @property
    def needs_station(self) -> bool:
        """Whether this engine wants a station address as well as ids."""
        return bool(getattr(self.engine, "needs_station", False))

    def set_station(self, station: int) -> None:
        """Which controller on these identifiers, for a protocol that asks."""
        if self.engine is not None and hasattr(self.engine, "set_station"):
            self.engine.set_station(station)

    def components(self) -> list[str]:
        return COMPONENTS.names("xcp")

    def set_component(self, name: str) -> None:
        if name == self.component_name and self.engine is not None:
            return
        self.disconnect_slave()
        self.component_name = name
        self._ctx.settings.set("components.xcp", name)
        self._make_engine()
        self.result.emit(f"Calibration engine: {name}")

    def _make_engine(self) -> None:
        if self.engine is not None:
            self.engine.close()
        if COMPONENTS.get("xcp", self.component_name) is None:
            # A name from a workspace written before an engine was renamed,
            # or one of your own components that failed to load this run. Say which
            # engine is being used instead rather than quietly using one:
            # connecting with the wrong protocol looks like a broken slave.
            was, self.component_name = self.component_name, COMPONENTS.names("xcp")[0]
            self.result.emit(f"No calibration engine {was!r}; using {self.component_name}")
        try:
            self.engine = COMPONENTS.create("xcp", self.component_name, self._bus, self._ctx)
        except Exception as exc:  # one of your own components may fail to construct
            self.engine = None
            self.result.emit(f"Calibration engine {self.component_name!r} failed: {exc}")
        self._apply_padding()
        self._apply_pages()
        if self.engine is not None:
            try:
                self.engine.on_daq = self._on_daq
            except AttributeError:
                pass  # an engine of your own with no DAQ
            try:
                self.engine.on_event = self._on_event
            except AttributeError:
                pass  # an engine of your own with no events

    def _apply_pages(self) -> None:
        """The A2L's calibration pages for this engine's protocol, given to it:
        CCP knows its pages only from them."""
        if self.engine is None:
            return
        pages = self.a2l.pages.get(self.protocol, []) if self.a2l is not None else []
        try:
            self.engine.known_pages = tuple(pages)
        except AttributeError:
            pass  # an engine of your own that keeps no such thing
        if hasattr(self.engine, "known_events"):
            # CCP's events and which list runs on which: only the A2L knows them.
            self.engine.known_events = tuple(self._a2l_events())
            self.engine.known_lists = dict(self.a2l.ccp_lists) if self.a2l else {}

    def _apply_padding(self) -> None:
        """What the A2L says about talking to the slave, given to the engine:
        whether commands are padded to 8 bytes, and the timeouts T1 to T7.
        Said in the log when a command has to be sent again."""
        if getattr(self.engine, "protocol", None) != "XCP":
            return
        ids = self.a2l.xcp_on_can if self.a2l is not None else None
        self.engine.pad = bool(ids and ids.padded)
        if hasattr(self.engine, "fd"):
            self.engine.fd = bool(ids and ids.fd)
            self.engine.max_dlc = ids.max_dlc if ids else 8
            self.engine.brs = bool(ids and ids.fd and ids.data_bitrate)
            self.engine.incremental = bool(ids and ids.incremental)
        if hasattr(self.engine, "known_daq_ids"):
            # Where the DAQ lists may come from, and what the slave's DAQ is
            # where the slave will not say.
            self.engine.known_daq_ids = ids.daq_ids if ids else ()
            self.engine.known_processor = self.a2l.daq_processor if self.a2l else None
            self.engine.known_lists = tuple(self.a2l.daq_lists) if self.a2l else ()
        if hasattr(self.engine, "timeouts"):
            times = dict(DEFAULT_TIMEOUTS)
            if self.a2l is not None:
                times.update(self.a2l.timeouts)
            self.engine.timeouts = times
        self.engine.on_recover = lambda text: self.result.emit(f"{self.protocol}: {text}")

    # --- worker ------------------------------------------------------------------
    def _run(self) -> None:
        while (job := self._jobs.get()) is not None:
            fn, label = job
            try:
                text = fn()
                if text:
                    self.result.emit(text)
            except (XcpError, UnsupportedError) as exc:
                self.result.emit(f"{label}: {exc}")
            except seedkey.SeedKeyError as exc:
                # Its own clause because XcpError is a slave's error code
                # and this is not: nothing was asked of the slave, the
                # tool could not work out what to answer with.
                self.result.emit(f"{label}: {exc}")
            except TimeoutError:
                self.result.emit(f"{label}: timeout")
            except Exception as exc:  # report any failure, keep the worker alive
                self.result.emit(f"{label}: {type(exc).__name__}: {exc}")

    def _submit(self, label: str, fn) -> None:
        if self.engine is None:
            self.result.emit(f"{label}: no XCP engine")
            return
        self._jobs.put((fn, label))

    def shutdown(self) -> None:
        self._poll_timer.stop()
        self._daq_timer.stop()
        self._decoder = None
        self._jobs.put(None)
        self._worker.join(2.0)
        if self.engine is not None:
            self.engine.close()

    # --- connection ----------------------------------------------------------------
    def set_ids(self, cmd_id: int, res_id: int, extended: bool) -> None:
        if self.engine is not None:
            self.engine.set_ids(cmd_id, res_id, extended)

    @property
    def info(self):
        return self.engine.info if self.engine else None

    def connect_slave(self) -> None:
        def fn() -> str:
            info = self.engine.connect()
            self.set_connected(True)
            self._sum_most = None
            self._overloads_said = (0, 0.0)
            self._overload_events = 0
            order = "big-endian" if info.big_endian else "little-endian"
            elements = f", {info.granularity}-byte elements" if info.granularity > 1 else ""
            elements += f", {info.blocks}" if getattr(info, "blocks", "") else ""
            locked = f", locked: {info.resource_names(info.protection)}" if info.protection else ""
            said = (
                f"{self.protocol} connected ({self.component_name}): resources "
                f"{info.resource_names(info.resources)}, maxCTO {info.max_cto}, "
                f"maxDTO {info.max_dto}, {order}{elements}{locked}"
            )
            # Connected whatever the EPK says: a read that fails is reported,
            # not taken as the connection failing.
            try:
                epk = self._check_epk()
            except (XcpError, TimeoutError, ValueError) as exc:
                epk = f"EPK not read: {exc or type(exc).__name__}"
            said += f"; {self._identify()}" if self._identify_wanted() else ""
            if (version := self.engine.get_version()) is not None:
                said += "; protocol {}.{}, transport {}.{}".format(*version)
            if getattr(self.engine, "fd", False) and not getattr(self._bus, "fd", True):
                said += "; the A2L says CAN FD, and the bus is not connected for it"
            if self.engine.can_store:
                said += "".join(f"; {part}" for part in self._settle(info.session))
            # Which page is in use, where the A2L says there are pages: a
            # slave without them is not asked, and connecting does not wait.
            if getattr(self.engine, "known_pages", ()):
                try:
                    said += f"; {self._read_pages()}"
                except (XcpError, TimeoutError, UnsupportedError) as exc:
                    said += f"; pages not read: {exc or type(exc).__name__}"
            if self.engine.offers_daq(info):
                said += f"; {self._learn_daq()}"
            return f"{said}; {epk}" if epk else said

        self._submit("CONNECT", fn)

    def disconnect_slave(self) -> None:
        if not self._connected:
            return

        def fn() -> str:
            self.engine.disconnect()
            self.set_connected(False)
            return f"{self.protocol} disconnected"

        self._submit("DISCONNECT", fn)

    def set_connected(self, on: bool) -> None:
        if on == self._connected:
            return
        self._connected = on
        if not on:
            self._poll_timer.stop()
            self._polled.clear()
            self.pages, self.active = [], {}
            self.paged.emit([], {})
            # A slave stops its lists on DISCONNECT, and one gone stops anyway.
            self._decoder = None
            self._daq_names = set()
            self._daq_key = None
            self._processor = None
            self._static_lists = None
            self._slave_events = []
            self.events_known.emit([])
        self.connected.emit(on)

    @property
    def is_connected(self) -> bool:
        return self._connected

    def unlock(self, resource: int) -> None:
        def fn() -> str:
            seed = self.engine.get_seed(resource)
            if not seed:
                return f"{self.protocol} resource 0x{resource:02X} is not locked"
            key = self._key_for(resource, bytes(seed))
            self.engine.unlock(key)
            info = self.engine.info
            still = (
                f"; still locked: {info.resource_names(info.protection)}"
                if info is not None and info.protection
                else ""
            )
            return f"{self.protocol} resource 0x{resource:02X} unlocked{still}"

        self._submit("UNLOCK", fn)

    # --- the session ---------------------------------------------------------------
    @property
    def can_store(self) -> bool:
        """Whether the slave can be asked to store its calibration."""
        return bool(getattr(self.engine, "can_store", False))

    def _settle(self, flags: int) -> list[str]:
        """What GET_STATUS's session flags say, in words, on the worker. A
        setup the slave says it lost is cleared, as XCP asks before the setup
        is made again; the caller makes it again."""
        said = []
        lost = (REQUEST_CLEAR_CAL_LOST if flags & SESSION_CAL_LOST else 0) | (
            REQUEST_CLEAR_DAQ_LOST if flags & SESSION_DAQ_LOST else 0
        )
        if lost:
            what = " and ".join(
                name
                for bit, name in (
                    (SESSION_CAL_LOST, "its calibration and page setup"),
                    (SESSION_DAQ_LOST, "its DAQ lists"),
                )
                if flags & bit
            )
            try:
                self.engine.set_request(lost)
            except (XcpError, TimeoutError, UnsupportedError) as exc:
                what += f", and would not clear the flag: {exc or type(exc).__name__}"
            said.append(f"the slave lost {what}")
        if flags & SESSION_STORE_CAL:
            said.append("the slave is still storing its calibration")
        if flags & SESSION_RESUME:
            said.append("the slave is in resume mode, sending DAQ lists stored in it")
        elif flags & SESSION_DAQ_RUNNING:
            said.append("the slave is already sending DAQ lists")
        return said

    def _on_event(self, code: int) -> None:
        """An event from the slave, on the thread that reads the bus. An ECU
        that changed state may have lost what pycangui set up: asked."""
        if code == EV_ECU_STATE_CHANGE and self._connected:
            self._submit("Status", self._recheck)
        elif code == EV_DAQ_OVERLOAD:
            self._overload_events += 1
            self._say_overloads(self._lost_cycles())
        elif code == EV_SESSION_TERMINATED:
            self._session_over.emit()

    def _on_session_over(self) -> None:
        """The slave ended the session itself: disconnected, as it now is."""
        if self._connected:
            self.set_connected(False)
            self.result.emit(f"{self.protocol}: the slave ended the session; disconnected")

    def _recheck(self) -> str:
        """GET_STATUS again, and what the slave lost set up again."""
        session = self.engine.session()
        if session is None:
            return ""
        said = self._settle(session.flags)
        if session.flags & SESSION_CAL_LOST and self.pages:
            said.append(self._read_pages())
        if session.flags & SESSION_DAQ_LOST and self._processor is not None:
            self._daq_key = None  # set up afresh
            self._daq_wanted.emit()
            said.append("DAQ lists set up again")
        return f"{self.protocol}: {'; '.join(said)}" if said else ""

    def find_slaves(self, broadcast_id: int, extended: bool) -> None:
        """GET_SLAVE_ID on ``broadcast_id``: every XCP slave on the bus says
        which identifiers it is on. Told by ``slaves_found``."""

        def fn() -> str:
            found = self.engine.find_slaves(broadcast_id, extended)
            self.slaves_found.emit(found)
            if not found:
                return f"{self.protocol}: no slave answered on 0x{broadcast_id:X}"
            listed = ", ".join(
                f"command 0x{f.command_id:X} response 0x{f.response_id:X}" for f in found
            )
            return f"{self.protocol}: {len(found)} slave(s) found: {listed}"

        self._submit("Find slaves", fn)

    def identify(self, kind: int) -> None:
        """GET_ID of one kind, said in the output."""
        name = ID_NAMES.get(kind, f"type {kind}")

        def fn() -> str:
            text = self.engine.get_id(kind)
            if not text:
                return f"{self.protocol}: GET_ID: the slave gives no {name}"
            return f"{self.protocol}: GET_ID {name}: {text}"

        self._submit("GET_ID", fn)

    def fetch_a2l(self, path: str) -> None:
        """GET_ID for the A2L file itself, uploaded and saved at ``path``.
        Told by ``a2l_fetched``."""

        def fn() -> str:
            data = self.engine.get_id_bytes(ID_A2L_FILE)
            if not data:
                return f"{self.protocol}: the slave does not hold its A2L"
            Path(path).write_bytes(data)
            self.a2l_fetched.emit(path)
            return f"{self.protocol}: the slave's A2L, {len(data)} bytes, saved as {path}"

        self._submit("GET_ID", fn)

    def read_sectors(self) -> None:
        """GET_PGM_PROCESSOR_INFO, then GET_SECTOR_INFO for each sector it
        counts: the slave's own flash layout, told by ``sectors_found``."""

        def fn() -> str:
            pgm = self.engine.pgm_processor()
            if pgm is None:
                return f"{self.protocol}: the slave does not say how it is programmed"
            sectors = [self.engine.sector(n) for n in range(pgm.max_sectors)]
            areas = [
                Area(
                    s.name,
                    s.address,
                    s.size,
                    s.clear_order,
                    s.program_order,
                    source="slave",
                    method=s.method,
                )
                for s in sectors
            ]
            if self.a2l is not None:
                areas = [self.a2l.formatted(area) for area in areas]
            self.sectors_found.emit(areas)
            return f"{self.protocol}: {len(areas)} sector(s) from the slave{self._pgm_said(pgm)}"

        self._submit("Sectors", fn)

    @staticmethod
    def _pgm_said(pgm) -> str:
        said = "" if pgm.absolute else "; it programs by block sequence only, which is not done"
        if required := pgm.required():
            said += "; its data must be " + " and ".join(required)
        return said

    def store_calibration(self) -> None:
        """Have the slave save its calibration to non-volatile memory, which it
        starts from at power-up; frozen segments save the page in use."""

        def fn() -> str:
            self.engine.store_calibration()
            return f"{self.protocol}: the slave has stored its calibration"

        self._submit("Store", fn)

    def set_freeze(self, segment: int, on: bool) -> None:
        """Freeze a segment, so storing saves the page it is on, or thaw it."""

        def fn() -> str:
            self.engine.set_freeze(segment, on)
            self._read_pages()
            return f"Page: segment {segment} {'frozen' if on else 'no longer frozen'}"

        self._submit("Freeze", fn)

    # --- calibration pages ------------------------------------------------------------
    def read_pages(self) -> None:
        """Ask which calibration pages there are and which are in use."""
        self._submit("Pages", self._read_pages)

    def _read_pages(self) -> str:
        self.pages = self.engine.pages()
        self._read_active()
        return self.pages_said()

    def _read_active(self) -> None:
        segments = sorted({page.segment for page in self.pages})
        self.active = {segment: self.engine.get_page(segment) for segment in segments}
        self.paged.emit(list(self.pages), dict(self.active))

    def page_named(self, segment: int, number: int | None) -> str:
        if number is None:
            return "a page the A2L does not list"
        for page in self.pages:
            if (page.segment, page.number) == (segment, number):
                return page.shown
        return f"page {number}"

    def pages_said(self) -> str:
        """How many pages there are and which each segment is on, in words."""
        count = len(self.pages)
        return f"{count} calibration page{'s' * (count != 1)}, {self.pages_on()}"

    def pages_on(self) -> str:
        """Which page each segment is on, in words."""
        apart = getattr(self.engine, "pages_apart", True)
        parts = []
        for segment, (ecu, xcp) in sorted(self.active.items()):
            if not apart or ecu == xcp:
                on = self.page_named(segment, ecu)
            else:
                ecu_on, xcp_on = self.page_named(segment, ecu), self.page_named(segment, xcp)
                on = f"the ECU on {ecu_on}, {self.protocol} on {xcp_on}"
            parts.append(f"segment {segment} {on}" if len(self.active) > 1 else on)
        return "; ".join(parts) or "none in use"

    def set_page(
        self, segment: int, page: int, ecu: bool = True, xcp: bool = True, every: bool = False
    ) -> None:
        """Switch a segment, or every one, to a page: for the ECU, for the
        master, or both. Values already read came from the page before."""

        def fn() -> str:
            self.engine.set_page(segment, page, ecu=ecu, xcp=xcp, every=every)
            self._read_active()
            return f"Page: {self.pages_said()}"

        self._submit("Page", fn)

    def copy_page(self, segment: int, source: int, target: int) -> None:
        """Copy one page of a segment over another: the reference page over
        the working page, usually, to start again from what shipped."""

        def fn() -> str:
            self.engine.copy_page(segment, source, target)
            return (
                f"Page: {self.page_named(segment, source)} copied over "
                f"{self.page_named(segment, target)}"
            )

        self._submit("Copy page", fn)

    def _key_for(self, resource: int, seed: bytes) -> bytes:
        """The hook first, then the seed and key DLL.

        The hook wins because it is this workspace's own answer and can be
        anything -- a device whose algorithm is three lines of Python
        should not need a compiler. The DLL is the fallback rather than
        something the hook has to reach for, because it is a standard: the
        ASAM interface is the same for every maker, so the ctypes for it
        belongs here and not copied into everybody's hooks file, where a
        fix would never reach the copies.
        """
        key = self._hooks.call("xcp", "compute_key", resource, seed)
        if key is not None:
            return bytes(key)
        dll = str(self._ctx.settings.get(seedkey.DLL_KEY, "") or "")
        if not dll:
            raise seedkey.SeedKeyError(
                "no key algorithm: choose a seed and key DLL in the XCP pane, "
                "or write hooks/xcp.py::compute_key"
            )
        other = str(self._ctx.settings.get(seedkey.PYTHON_KEY, "") or "")
        protocol = seedkey.CCP if self.protocol == "CCP" else seedkey.XCP
        return seedkey.key_for(dll, resource, seed, other, protocol)

    def _identify_wanted(self) -> bool:
        return getattr(self.engine, "protocol", None) == "XCP"

    def _identify(self) -> str:
        """GET_ID: the A2L the slave says it goes with. Run on the worker.

        Optional in XCP, so a slave that does not have it is not a problem,
        and is said to be one only in that it gives no name. A name that is
        not the A2L loaded is said, but not warned about: files are renamed
        far more often than they are wrong, and the EPK is the real check.
        """
        self.slave_id = ""
        try:
            name = self.engine.get_id()
        except (XcpError, TimeoutError, UnsupportedError):
            return "no GET_ID"
        self.slave_id = name
        if not name:
            return "GET_ID gave no name"
        loaded = Path(self.a2l.path).stem if self.a2l is not None and self.a2l.path else ""
        if loaded and Path(name).stem.lower() != loaded.lower():
            return f"the slave names its A2L {name!r}, and {loaded!r} is loaded"
        return f"its A2L is {name!r}"

    # --- A2L -------------------------------------------------------------------------
    def _check_epk(self) -> str:
        """Read the slave's EPK and compare it with the A2L's. Run on the worker.

        The A2L describes one build of the software. Loaded against another,
        every address may be wrong, and nothing else says so: values read are
        plausible nonsense, and values written land on the wrong variable.
        """
        a2l = self.a2l
        if a2l is None or a2l.epk is None or a2l.epk_address is None:
            return ""
        expected = a2l.epk.encode("latin-1", "replace")
        data = self.engine.read(a2l.epk_address, len(expected))
        found = data.decode("latin-1").rstrip("\x00 ")
        if found == a2l.epk.rstrip("\x00 "):
            return f"EPK matches the A2L: {found!r}"
        self._ctx.warn(
            f"{self.protocol}: the slave's EPK is {found!r} but the A2L was made for "
            f"{a2l.epk!r}. The addresses in this A2L may be wrong for this software."
        )
        return f"EPK differs: the slave has {found!r}, the A2L expects {a2l.epk!r}"

    def load_a2l(self, path: str, progress=None) -> None:
        """Read an A2L and make it the one in use.

        ``progress`` is told how far the reading has got, 0 to 1, and may
        raise to stop it: the A2L there was stays the one in use.
        """
        self.a2l = A2l.load(path, progress)
        # What was being polled goes on being polled where the new file still
        # has it -- the same file read again, after a build, is the usual
        # case -- and stops where it does not.
        self._polled = {
            name: found
            for name in self._polled
            if (found := self.a2l.find(name)) is not None
            and found.readable
            and not (found.is_array or found.is_table or found.is_text)
        }
        if not self._polled:
            self._poll_timer.stop()
        self._apply_pages()
        self.a2l_loaded.emit(len(self.a2l.parameters))
        self._events_changed()
        where = workspace_files.shown(path, self._ctx.workspace_dir)
        self.result.emit(
            f"A2L loaded: {where} ({len(self.a2l.measurements())} measurements, "
            f"{len(self.a2l.characteristics())} characteristics)"
        )
        # Listed, so the file is seen whole, and said to be more than is read.
        if unread := self.a2l.unreadable():
            self.result.emit(
                f"A2L: {len(unread)} of them are listed but not read -- curves, maps, "
                "arrays and text. Hover over one for why."
            )
        for protocol, info in sorted(self.a2l.checksums.items()):
            most = f", up to 0x{info.max_block:X} bytes at a time" if info.max_block else ""
            what = checksum.name(info.kind) if info.kind else f"procedure 0x{info.code:X}"
            self.result.emit(f"A2L: {protocol} checksum {what}{most}")
        if (ids := self.a2l.xcp_on_can) is not None:
            self.result.emit(
                f"A2L: it gives XCP on CAN as command 0x{ids.command_id:X}, "
                f"response 0x{ids.response_id:X}"
                + (", 29-bit" if ids.extended else "")
                + (f", {ids.bitrate} bit/s" if ids.bitrate else "")
                + (", every command padded to 8 bytes" if ids.padded else "")
            )
        if self.a2l.timeouts:
            times = ", ".join(f"{k} {v * 1000:g} ms" for k, v in sorted(self.a2l.timeouts.items()))
            self.result.emit(f"A2L: XCP timeouts {times}")
        self._apply_padding()
        if self.a2l.epk is not None:
            self.result.emit(f"A2L: made for EPK {self.a2l.epk!r}")
            if self._connected:
                self._submit("EPK", self._check_epk)

    def clear_a2l(self) -> None:
        """Forget the A2L. Polling goes with it: it is named parameters that
        are polled, and there are none left to name."""
        self.a2l = None
        self._polled.clear()
        self._apply_padding()
        self._apply_pages()
        self.a2l_loaded.emit(0)
        self._events_changed()

    def _events_changed(self) -> None:
        """The A2L's events may differ from the last one's: said, and the
        lists set up again for them."""
        if self._processor is not None:
            if hasattr(self.engine, "known_lists") and self._static_lists is not None:
                # Tied by the new file, without asking the slave again.
                self._static_lists = self.engine.daq_lists(self._processor)
            self.events_known.emit(self.events)
            self._daq_key = None
            self._daq_timer.start()

    # --- read / write ------------------------------------------------------------------
    def _big_endian(self, param: Parameter) -> bool:
        """Which way round this parameter's bytes are.

        The parameter's own BYTE_ORDER if it has one, then the file's, then
        what the slave said on connecting: the A2L describes the memory, and
        the slave's answer is only a guess at it where the file says nothing.
        """
        if param.big_endian is not None:
            return param.big_endian
        if self.a2l is not None and self.a2l.big_endian is not None:
            return self.a2l.big_endian
        return bool(self.info and self.info.big_endian)

    def _read_raw(self, param: Parameter) -> float:
        """The stored value, whole: before any bit mask or conversion."""
        size = DATATYPES[param.datatype][1]
        data = self.engine.read(param.address, size, **_space(param))
        return decode_value(data, param.datatype, self._big_endian(param))

    def _write_phys(self, param: Parameter, phys: float) -> None:
        """One value written, physical: converted back, and where it has a bit
        mask only its own bits -- the rest of the stored value is somebody
        else's, and is read first so that it can be put back."""
        raw = param.conversion.to_raw(phys) if param.conversion else phys
        if param.differences and param.element_of:
            self._write_difference(param, raw)
            return
        if (mask := _mask(param)) is not None:
            bits = (round(raw) << _shift(mask)) & mask
            # In one step on the slave, where it can: nothing else that
            # shares the value can change it between a read and a write.
            size = DATATYPES[param.datatype][1]
            if (modify := getattr(self.engine, "modify_bits", None)) is not None:
                try:
                    order = self._big_endian(param)
                    modify(param.address, size, mask, bits, order, **_space(param))
                    return
                except UnsupportedError:
                    pass
            raw = (int(self._read_raw(param)) & ~mask) | bits
        data = encode_value(raw, param.datatype, self._big_endian(param))
        self.engine.write(param.address, data, **_space(param))

    def _write_difference(self, point: Parameter, raw: float) -> None:
        """An axis point stored as a difference from the one before: its own
        difference is what it is more than that one, and the next point's is
        made up again so that it, and every point after it, stays where it was.
        Both are worked out before either is written: one that does not fit
        its type leaves the axis as it was."""
        each = self._points_of(point)
        stored = [self._read_raw(p) for p in each[: point.index + 2]]
        before = sum(stored[: point.index])
        changes = [(point, raw - before)]
        if point.index + 1 < len(each):
            after = before + stored[point.index] + stored[point.index + 1]
            changes.append((each[point.index + 1], after - raw))
        data = [encode_value(d, p.datatype, self._big_endian(p)) for p, d in changes]
        for (p, _d), bytes_ in zip(changes, data, strict=True):
            self.engine.write(p.address, bytes_, **_space(p))

    def _points_of(self, point: Parameter) -> list[Parameter]:
        """All the points of the axis one point is of, in order."""
        holder = self.a2l.find(point.element_of)
        return self.a2l.elements(holder) or [holder]

    def _read_value(self, param: Parameter) -> float:
        if param.differences and param.element_of:
            # The sum of the differences up to it, then converted: a
            # conversion with an offset would count it once for each.
            each = self._points_of(param)[: param.index + 1]
            return self._phys(param, sum(self._read_raw(p) for p in each))
        return self._phys(param, self._read_raw(param))

    def _read_values(self, holder: Parameter) -> list[tuple[Parameter, float]]:
        """Each value of a table, an axis or an array, physical, with what it
        is of: axis points stored as differences added up as they go, rather
        than each read again from the first."""
        each = self.a2l.elements(holder) or [holder]
        if not holder.differences:
            return [(p, self._read_value(p)) for p in each]
        found, total = [], 0.0
        for p in each:
            total += self._read_raw(p)
            found.append((p, self._phys(p, total)))
        return found

    def _phys(self, param: Parameter, raw: float) -> float:
        """A stored value as the A2L says to show it: masked, then converted."""
        if (mask := _mask(param)) is not None:
            raw = (int(raw) & mask) >> _shift(mask)
        if param.conversion is None:
            return raw
        return param.conversion.to_phys(raw, (param.lower, param.upper))

    def shown(self, name: str, phys: float) -> str:
        """A value as it is shown: by name where the A2L names it, *Run (1)*, and
        otherwise to the places after the point its FORMAT asks for."""
        param = self.a2l.find(name) if self.a2l else None
        named = named_values.shown(phys, param.choices) if param and param.choices else None
        if named:
            return named
        places = param.decimals if param is not None else None
        if places is not None and math.isfinite(phys):
            return f"{phys:.{places}f}"
        return f"{phys:g}"

    def read(self, name: str) -> None:
        param = self.a2l.find(name) if self.a2l else None
        if param is None:
            self.result.emit(f"read {name}: unknown parameter")
            return
        if not param.readable:
            self.result.emit(f"read {name}: {param.unreadable}")
            return
        if param.is_table:
            self._read_table(param)
            return
        if param.is_text:

            def text() -> str:
                data = self.engine.read(param.address, param.length, **_space(param))
                said = _text(data)
                self.text.emit(name, said)
                return f"{name} = {said!r}"

            self._submit(f"read {name}", text)
            return
        if param.is_array:
            if param.count > MOST_AT_ONCE:
                self.result.emit(
                    f"read {name}: it is {param.count} values, and up to {MOST_AT_ONCE} are "
                    "read in one go. Open it and read the ones wanted."
                )
                return
            self._read_array(param)
            return

        def fn() -> str:
            phys = self._read_value(param)
            self.value.emit(name, phys)
            unit = f" {param.unit}" if param.unit else ""
            return f"{name} = {self.shown(name, phys)}{unit}"

        self._submit(f"read {name}", fn)

    def read_value(self, name: str) -> None:
        """One plain value, answered on ``answered`` whether it was read or not.

        For a custom pane rather than a person: nothing goes to the Event Log
        either way, because a pane polling at 10 Hz would fill it, and the
        answer -- a failure too -- is shown on the pane, against the field.
        """
        param = self.a2l.find(name) if self.a2l else None
        why = self._why_not_plain(param)
        if why or self.engine is None:
            # Through the event loop, so even a refusal arrives the way an
            # answer does: after the request has returned.
            said = why or "no XCP engine"
            QTimer.singleShot(0, self, lambda: self.answered.emit(name, None, said))
            return

        def fn() -> str:
            try:
                self.answered.emit(name, self._read_value(param), None)
            except TimeoutError:
                self.answered.emit(name, None, "timeout")
            except Exception as exc:  # said on the pane, and the worker carries on
                self.answered.emit(name, None, str(exc) or type(exc).__name__)
            return ""

        self._jobs.put((fn, f"read {name}"))

    def write_value(self, name: str, phys: float) -> None:
        """One characteristic set to a physical value, then read back.

        Answered on ``answered`` with what the slave holds afterwards -- what
        it made of the write, which is not always what was sent -- or with why
        it was not written. The pane has already refused a value outside the
        A2L's limits, as it refuses one outside an EDS's, so nothing here
        asks. Said in the Event Log either way: a calibration change is worth
        a line, and there are few of them.
        """
        param = self.a2l.find(name) if self.a2l else None
        why = self._why_not_plain(param)
        if not why and not param.writable:
            why = "not a writable characteristic"
        if why or self.engine is None:
            said = why or "no XCP engine"
            QTimer.singleShot(0, self, lambda: self.answered.emit(name, None, said))
            return

        def fn() -> str:
            try:
                self._write_phys(param, phys)
                now = self._read_value(param)
            except TimeoutError:
                self.answered.emit(name, None, "timeout")
                return f"write {name}: timeout"
            except Exception as exc:
                said = str(exc) or type(exc).__name__
                self.answered.emit(name, None, said)
                return f"write {name}: {said}"
            self.answered.emit(name, now, None)
            return f"{name} <- {self.shown(name, now)}"

        self._jobs.put((fn, f"write {name}"))

    def _why_not_plain(self, param: Parameter | None) -> str:
        """Why this is not one value that ``read_value`` can read, or ""."""
        if self.a2l is None:
            return "no A2L loaded"
        if param is None:
            return "not in the A2L"
        if not param.readable:
            return param.unreadable
        if param.is_table or param.is_array or param.is_text:
            return "not a single value"
        if not self._connected:
            return "not connected"
        if self._busy:
            return "a transfer is running"
        return ""

    def _read_array(self, array: Parameter) -> None:
        """Every value of an array, one read each, as one job.

        One job so that the values come out together and in order, and so
        that a row of a hundred is one line in the output and not a hundred.
        """
        elements = self.a2l.elements(array)

        def fn() -> str:
            shown = []
            for element in elements:
                phys = self._read_value(element)
                self.value.emit(element.name, phys)
                shown.append(self.shown(element.name, phys))
            listed = ", ".join(shown[:ARRAY_SHOWN])
            more = f", ... ({len(shown)} values)" if len(shown) > ARRAY_SHOWN else ""
            unit = f" {array.unit}" if array.unit else ""
            return f"{array.name} = [{listed}{more}]{unit}"

        self._submit(f"read {array.name}", fn)

    def _read_table(self, table: Parameter) -> None:
        """A curve, a map or an AXIS_PTS: its axis points and its values, as one job.

        Where the number of points is kept in the slave, that is read first,
        and the table worked out again from it: the values are somewhere else
        for five points than for eight.
        """
        a2l = self.a2l

        def fn() -> str:
            resolved = self._resolved(table)
            if not resolved.readable:
                return f"read {table.name}: {resolved.unreadable}"
            for axis in resolved.axes:
                holder = a2l.find(axis.points) if axis.points else None
                if holder is not None and holder.name != resolved.name:
                    for element, phys in self._read_values(holder):
                        self.value.emit(element.name, phys)
            for element, phys in self._read_values(resolved):
                self.value.emit(element.name, phys)
            shape = " by ".join(str(size) for size in resolved.sizes)
            return f"{table.name} read: {shape} values"

        self._submit(f"read {table.name}", fn)

    def _resolved(self, table: Parameter) -> Parameter:
        """A curve, a map or an AXIS_PTS worked out as it is in the slave now:
        where the number of points is kept there, that is read first, since
        the values are somewhere else for five points than for eight."""
        a2l = self.a2l
        counts = {}
        for holder, letter, address, datatype, owner in a2l.counts_to_read(table):
            size = DATATYPES[datatype][1]
            data = self.engine.read(address, size, **_space(owner))
            counts[(holder, letter)] = int(decode_value(data, datatype, self._big_endian(owner)))
        before = a2l.find(table.name)
        resolved = a2l.resolve(table.name, counts) if counts or before.counted else before
        if counts or resolved is not before:
            self.reshaped.emit(table.name)
        return resolved

    # --- calibration sets --------------------------------------------------------------
    def set_names(self, names: list[str] | None = None) -> list[str]:
        """The characteristics a set is made of: those named, or every one the
        A2L has, that can be read -- shared axes, curves and maps included."""
        if self.a2l is None:
            return []
        wanted = names if names is not None else [p.name for p in self.a2l.characteristics()]
        return [
            n
            for n in wanted
            if (p := self.a2l.find(n)) is not None and p.kind == "CHARACTERISTIC" and p.readable
        ]

    def save_set(self, path: str, names: list[str] | None = None) -> None:
        """The characteristics read from the ECU into a DCM file."""
        chosen = self.set_names(names)
        where = workspace_files.shown(path, self._ctx.workspace_dir)

        def fn() -> str:
            found, failed = sets.read_set(self, chosen, self._set_step("Saving the set"))
            source = Path(self.a2l.path).name if self.a2l.path else "the A2L"
            Path(path).write_text(
                calset.to_dcm(found, f"Read by pycangui with {source}"), encoding="utf-8"
            )
            return f"Saved {len(found.entries)} characteristic(s) to {where}" + _not_done(
                failed, "not read"
            )

        self._set_job("save the set", fn)

    def load_set(self, path: str, beyond_limits: bool = False) -> None:
        """A DCM file's characteristics written to the ECU: those the A2L has,
        within its limits unless ``beyond_limits`` says otherwise."""
        try:
            wanted = calset.from_dcm(Path(path).read_text(encoding="utf-8", errors="replace"))
        except (OSError, calset.DcmError) as exc:
            self.result.emit(f"Load set: {exc}")
            return
        where = workspace_files.shown(path, self._ctx.workspace_dir)

        def fn() -> str:
            written, skipped = sets.write_set(
                self, wanted, self._set_step("Loading the set"), beyond_limits
            )
            skipped |= {n: f"{kind}, which is not read" for n, kind in wanted.skipped.items()}
            return f"Loaded {len(written)} characteristic(s) from {where}" + _not_done(
                skipped, "not written"
            )

        self._set_job("load the set", fn)

    def compare_set(self, path: str) -> None:
        """A DCM file against what the ECU holds now, for the characteristics in
        the file the A2L has; the differences on ``compared``."""
        try:
            theirs = calset.from_dcm(Path(path).read_text(encoding="utf-8", errors="replace"))
        except (OSError, calset.DcmError) as exc:
            self.result.emit(f"Compare set: {exc}")
            return
        where = workspace_files.shown(path, self._ctx.workspace_dir)

        def fn() -> str:
            names = self.set_names(list(theirs.entries))
            ours, failed = sets.read_set(self, names, self._set_step("Comparing the set"))
            # Only what both have: a name the A2L lacks is not this ECU's to differ.
            theirs.entries = {n: e for n, e in theirs.entries.items() if n in ours.entries}
            differences = calset.compare(ours, theirs)
            self.compared.emit(differences, path)
            return f"Compared {where} with the ECU: {len(differences)} differ" + _not_done(
                failed, "not read"
            )

        self._set_job("compare the set", fn)

    def _set_step(self, what: str):
        return lambda done, total: self.set_step.emit(what, done, total)

    def _set_job(self, label: str, fn) -> None:
        if self.a2l is None:
            self.result.emit(f"{label}: no A2L loaded")
        elif not self._connected:
            self.result.emit(f"{label}: not connected")
        elif self._busy:
            self.result.emit(f"{label}: a transfer is running")
        else:

            def job() -> str:
                try:
                    return fn()
                finally:
                    self.set_finished.emit()

            self._submit(label, job)
            return
        self.set_finished.emit()

    def beyond_limits(self, name: str, text: str) -> tuple[float, float, float] | None:
        """A value that is outside the limits the A2L gives its characteristic.

        As ``(value, lower, upper)``, or None for one that is within them, or
        that the file gives no usable limits for, or that is not a number --
        which the write itself will say.
        """
        param = self.a2l.find(name) if self.a2l else None
        if param is None or param.lower is None or param.upper is None:
            return None
        if param.lower >= param.upper:
            return None  # 0 and 0: a generator that had nothing to say
        try:
            phys = float(named_values.plain(text, param.choices))
        except ValueError:
            return None
        if param.lower <= phys <= param.upper:
            return None
        return phys, param.lower, param.upper

    def write(self, name: str, text: str, beyond_limits: bool = False) -> None:
        """Write a characteristic. A value outside the A2L's limits is refused
        unless ``beyond_limits`` says it is meant: the pane asks first, and a
        script has to say so in as many words."""
        param = self.a2l.find(name) if self.a2l else None
        if param is None or not param.writable:
            why = param.unreadable if param is not None and param.unreadable else ""
            self.result.emit(f"write {name}: {why or 'not a writable characteristic'}")
            return
        if param.is_text:
            self._write_text(param, text)
            return
        if not beyond_limits and (outside := self.beyond_limits(name, text)) is not None:
            value, lower, upper = outside
            self.result.emit(
                f"write {name}: {value:g} is outside the A2L's limits, {lower:g} to {upper:g} "
                "-- not written"
            )
            return

        def fn() -> str:
            # A name, a number, or both as they are shown: Run, 1, Run (1).
            phys = float(named_values.plain(text, param.choices))
            self._write_phys(param, phys)
            return f"{name} <- {self.shown(name, phys)}"

        self._submit(f"write {name}", fn)

    def _write_text(self, param: Parameter, text: str) -> None:
        """Text into an ASCII characteristic: as Latin-1, with NULs after it to fill
        the space, and refused where it is longer than the space."""
        try:
            data = text.encode("latin-1")
        except UnicodeEncodeError:
            self.result.emit(
                f"write {param.name}: only Latin-1 characters fit in it -- not written"
            )
            return
        if len(data) > param.length:
            self.result.emit(
                f"write {param.name}: {len(data)} characters, and it holds {param.length} "
                "-- not written"
            )
            return

        def fn() -> str:
            self.engine.write(param.address, data.ljust(param.length, b"\x00"), **_space(param))
            self.text.emit(param.name, text)
            return f"{param.name} <- {text!r}"

        self._submit(f"write {param.name}", fn)

    # --- polling ---------------------------------------------------------------------
    @property
    def polled(self) -> list[str]:
        """The names being polled into the signal hub."""
        return list(self._polled)

    def set_polled(self, name: str, on: bool) -> None:
        param = self.a2l.find(name) if self.a2l else None
        if param is None or not param.readable or param.is_array or param.is_table or param.is_text:
            return  # one of an array's values is plotted, not the row of them
        if param.differences:
            return  # an axis point stored as a difference is not a value on its own
        if on:
            self._polled[name] = param
            if self._connected and not self._poll_timer.isActive():
                self._poll_timer.start()
        else:
            self._polled.pop(name, None)
            if not self._polled:
                self._poll_timer.stop()
        if self._processor is not None:
            self._daq_timer.start()

    def set_paused(self, on: bool) -> None:
        """Hold measurement polling back, or let it go on: see core/pause.py.

        What is ticked stays ticked, and a read or a write asked for by hand
        still goes out.
        """
        self._paused = on
        if self._processor is not None:
            self._daq_timer.start()  # the ECU's sending is pycangui's doing too

    @property
    def paused(self) -> bool:
        return self._paused

    def _poll(self) -> None:
        if not self._connected or not self._polled or self._paused or self._busy:
            return
        for name, param in list(self._polled.items()):
            if name in self._daq_names:
                continue  # the ECU sends it

            def fn(p=param, n=name) -> str:
                phys = self._read_value(p)
                self.value.emit(n, phys)
                self._signals.push("XCP", n, self._bus.now(), phys, p.unit)
                if p.choices:
                    self._signals.set_choices(f"XCP/{n}", p.choices)
                return ""

            self._submit(f"poll {name}", fn)

    # --- DAQ lists ----------------------------------------------------------------------------
    @property
    def events(self) -> list[daqs.Event]:
        """The events measurements can be put on: the A2L's where it lists
        them, the slave's otherwise; none for a slave without DAQ."""
        if self._processor is None:
            return []
        return self._a2l_events() or list(self._slave_events)

    def _a2l_events(self) -> list[daqs.Event]:
        """The A2L's events for this protocol: XCP's DAQ block, CCP's RASTERs."""
        if self.a2l is None:
            return []
        return list(self.a2l.daq_events if self.protocol == "XCP" else self.a2l.ccp_events)

    def _a2l_choice(self, param) -> tuple[tuple[int, ...], bool]:
        """A measurement's events from the A2L, and whether they are the only
        ones allowed. XCP's numbering: CCP's A2L ties no measurement to one."""
        if param is None or not self.protocol == "XCP":
            return (), False
        return param.daq_events, param.daq_fixed

    def events_for(self, name: str) -> list[daqs.Event]:
        """The events this one may be put on: all of them, or the A2L's fixed list."""
        param = self.a2l.find(name) if self.a2l else None
        events = self.events
        own, fixed = self._a2l_choice(param)
        if fixed:
            return [e for e in events if e.channel in own]
        return events

    def _chosen(self, name: str) -> tuple[int | None, int]:
        """The event a measurement is measured on, or None for polled, and its
        prescaler.

        What was chosen for it, if that is still one of the events; then the
        first of the A2L's events for it; then the fastest event there is.
        """
        allowed = {e.channel for e in self.events_for(name)}
        if not allowed:
            return None, 1
        if name in self._rates:
            stored = self._rates[name]
            event, every = stored if isinstance(stored, (list, tuple)) else (stored, 1)
            if event is None:
                return None, 1
            if event in allowed:
                prescaled = self._processor is not None and self._processor.prescaler
                return event, max(1, int(every)) if prescaled else 1
        param = self.a2l.find(name) if self.a2l else None
        for channel in self._a2l_choice(param)[0]:
            if channel in allowed:
                return channel, 1
        if param is not None and param.refresh:
            # As often as the ECU changes it, and no more: the quickest rate
            # not faster than that, or the slowest there is.
            timed = [o for o in self._offered(name) if o[0] > 0]
            fits = [o for o in timed if o[0] >= param.refresh * (1 - 1e-9)]
            if fits or timed:
                _period, event, every = fits[0] if fits else timed[-1]
                return event, every
        timed = [e for e in self.events_for(name) if e.period > 0]
        fastest = min(timed, key=lambda e: e.period) if timed else self.events_for(name)[0]
        return fastest.channel, 1

    def rate(self, name: str) -> int | None:
        """Which event a measurement is measured on, or None for polled."""
        return self._chosen(name)[0]

    def prescaler(self, name: str) -> int:
        """Every how many times its event happens a measurement is sent."""
        return self._chosen(name)[1]

    def rate_label(self, name: str) -> str:
        """Its rate as the pane shows it; "" for polled."""
        event, every = self._chosen(name)
        return "" if event is None else self._label(event, every)

    def _label(self, event: int, every: int) -> str:
        """An event, or every so many times it happens, by name: 10 ms (10 ms),
        or 50 ms: 10 ms, 1 in 5."""
        known = {e.channel: e for e in self.events}
        found = known.get(event)
        if found is None:
            name = f"event {event}"
            return name if every == 1 else f"{name}, 1 in {every}"
        if every == 1:
            return found.shown
        name = found.name or f"event {event}"
        if not found.period:
            return f"{name}, 1 in {every}"
        return f"{daqs.period_text(found.period * every)}: {name}, 1 in {every}"

    def rates_for(self, name: str) -> list[tuple[str, int, int]]:
        """What this one may be measured at, quickest first: each of its events,
        and where the slave has prescalers, each of them every so many times --
        leaving out a period one of its events already has. Each is (label,
        event, prescaler)."""
        return [
            (self._label(event, every), event, every) for _p, event, every in self._offered(name)
        ]

    def _offered(self, name: str) -> list[tuple[float, int, int]]:
        """The rates of :meth:`rates_for` as (period, event, prescaler)."""
        events = self.events_for(name)
        found = [(e.period, e.channel, 1) for e in events]
        if self._processor is not None and self._processor.prescaler:
            periods = {round(e.period, 9) for e in events if e.period}
            for event in events:
                for every in PRESCALERS if event.period else ():
                    period = round(event.period * every, 9)
                    if period not in periods:
                        periods.add(period)
                        found.append((event.period * every, event.channel, every))
        found.sort(key=lambda f: (f[0] == 0, f[0]))  # no fixed rate last
        return found

    def set_rate(self, name: str, event: int | None, prescaler: int = 1) -> None:
        """Measure on ``event``, every ``prescaler`` times it happens, or polled
        for None; kept for next time."""
        self._rates[name] = event if event is None or prescaler <= 1 else [event, prescaler]
        self._ctx.settings.set(RATES_KEY, dict(self._rates))
        if self._processor is not None:
            self._daq_timer.start()

    def measured_by_daq(self, name: str) -> bool:
        """Whether the ECU is sending this one now, rather than it being polled."""
        return name in self._daq_names

    def _learn_daq(self) -> str:
        """Ask the slave what DAQ it has, on connecting: on the worker."""
        try:
            unlocked = self._unlock_daq()
            processor = self.engine.daq_processor()
            static = None if processor.dynamic else self.engine.daq_lists(processor)
            events = self.engine.daq_events(processor)
        except Exception as exc:  # a missing key algorithm too; connecting goes on
            return f"DAQ not available: {exc or type(exc).__name__}"
        self._processor, self._static_lists, self._slave_events = processor, static, events
        self.events_known.emit(self.events)
        kind = "dynamic" if processor.dynamic else f"static, {processor.max_daq} lists"
        said = f"DAQ {kind}, {len(self.events)} events{unlocked}"
        if self.engine.can_store:
            try:
                stored = self._stored_lists()
            except (XcpError, TimeoutError, UnsupportedError) as exc:
                stored = f"stored DAQ lists not taken up: {exc or type(exc).__name__}"
            said += f"; {stored}" if stored else ""
        # After the lists are taken up, so that what is ticked matches them.
        self._daq_wanted.emit()
        return said

    def _stored_lists(self) -> str:
        """DAQ lists stored in the slave, on the worker: those pycangui
        stored, by their configuration ID, taken up as they are; started
        where the slave has not started them itself."""
        session = self.engine.session()
        if session is None or not session.config_id:
            return ""
        saved = self._ctx.settings.get(STORED_KEY)
        if not isinstance(saved, dict) or saved.get("id") != session.config_id:
            return f"the slave holds DAQ lists stored elsewhere (ID 0x{session.config_id:04X})"
        plan = daqs.plan_from_dict(saved["plan"])
        running = bool(session.flags & SESSION_DAQ_RUNNING)
        first = self.engine.daq_start_stored(plan, start=not running)
        if first is None:
            first = {int(k): int(v) for k, v in saved["first"].items()}
        self._take_up.emit((saved, plan, first))
        names = {key for d in plan.lists for o in d.odts for key, *_ in o.slots}
        how = "sent since power-up" if running else "started"
        return f"DAQ lists stored in the slave taken up, {how}: {len(names)} measured"

    def _on_take_up(self, found) -> None:
        """Stored lists the slave is now sending, on the GUI thread: what they
        measure ticked, on the events they are on, so that nothing is set up
        afresh, and their packets read."""
        saved, plan, first = found
        if not self._connected or self.a2l is None or self._processor is None:
            return
        params = {}
        for name, event, every in saved["key"]:
            param = self.a2l.find(name)
            if param is None:
                return  # another A2L: left for the lists to be set up afresh
            params[name] = param
            self._rates[name] = event if every <= 1 else [event, every]
        self._ctx.settings.set(RATES_KEY, dict(self._rates))
        self._polled.update(params)
        if not self._poll_timer.isActive():
            self._poll_timer.start()
        self._daq_key = tuple(tuple(k) for k in saved["key"])
        self._daq_plan, self._daq_first = plan, first
        self._daq_params = params
        self._clock = {}
        self._daq_names = {key for d in plan.lists for o in d.odts for key, *_ in o.slots}
        self._decoder = daqs.Decoder(plan, self._processor, self.info.big_endian, first)
        self.daq_resumed.emit(sorted(params))

    @property
    def can_resume(self) -> bool:
        """Whether the slave can start stored DAQ lists itself at power-up."""
        return self._processor is not None and self._processor.resume

    @property
    def daq_running(self) -> bool:
        """Whether the ECU is sending lists pycangui set up."""
        return bool(self._daq_names) and self._daq_plan is not None

    def store_daq(self, resume: bool) -> None:
        """Have the slave store the DAQ lists it is sending, with a
        configuration ID made from them; with ``resume`` it starts them itself
        at power-up. Connecting again takes them up."""

        def fn() -> str:
            plan, key, first = self._daq_plan, self._daq_key, dict(self._daq_first)
            if not self.daq_running or plan is None or not key:
                return f"{self.protocol}: no DAQ lists running to store"
            config = daqs.config_id(plan)
            self.engine.store_daq([d.number for d in plan.lists], resume, config)
            self._keep_stored.emit(
                {
                    "id": config,
                    "key": [list(k) for k in key],
                    "plan": daqs.plan_to_dict(plan),
                    "first": {str(k): v for k, v in first.items()},
                    "resume": resume,
                }
            )
            when = ", started by it at power-up" if resume else ""
            return f"{self.protocol}: the slave has stored its DAQ lists{when} (ID 0x{config:04X})"

        self._submit("Store DAQ", fn)

    def clear_stored_daq(self) -> None:
        """Have the slave clear the DAQ lists stored in it."""

        def fn() -> str:
            self.engine.clear_stored_daq()
            self._keep_stored.emit(None)
            return f"{self.protocol}: the slave has cleared its stored DAQ lists"

        self._submit("Clear DAQ", fn)

    def _on_keep_stored(self, stored) -> None:
        if stored is None:
            self._ctx.settings.remove(STORED_KEY)
        else:
            self._ctx.settings.set(STORED_KEY, stored)

    def _unlock_daq(self) -> str:
        """Seed and key for DAQ, where the slave protects it, as a transfer
        unlocks PGM: with the same hook or DLL, and before anything is asked,
        since a locked slave refuses every DAQ command. XCP says on connecting
        whether DAQ is protected; a CCP slave is asked for a seed, and gives
        none for a resource it does not protect."""
        engine = self.engine
        resource = getattr(engine, "daq_resource", RESOURCE_DAQ)
        info = engine.info
        if getattr(engine, "says_protection", True) and not (
            info is not None and info.protection & resource
        ):
            return ""
        seed = bytes(engine.get_seed(resource))
        if not seed:
            return ""
        engine.unlock(self._key_for(resource, seed))
        return ", unlocked"

    def _rebuild_daq(self) -> None:
        """Set the lists up for what is ticked and on an event, or stop them
        when nothing is. Asked for a little after each change."""
        if self._processor is None or not self._connected or self._busy:
            return  # a transfer asks again when it has finished
        wanted = {}
        if not self._paused:
            for name, param in self._polled.items():
                event, every = self._chosen(name)
                if event is not None:
                    wanted[name] = (param, event, every)
        key = tuple(sorted((name, e, n) for name, (_p, e, n) in wanted.items()))
        if key == self._daq_key:
            return
        self._daq_key = key
        processor, static = self._processor, self._static_lists
        if not wanted:

            def stop() -> str:
                was = bool(self._daq_names)
                self._decoder, self._daq_names = None, set()
                self.engine.daq_stop()
                return "DAQ stopped" if was else ""

            self._submit("DAQ", stop)
            return
        measured = [
            daqs.Measured(name, p.address, DATATYPES[p.datatype][1], event, p.extension, every)
            for name, (p, event, every) in wanted.items()
        ]
        # How many lists each event takes: the slave's word first, since it
        # may say an event takes none just now.
        limits = list(self._slave_events) or self._a2l_events()
        # What is in the slave's predefined lists is the A2L's XCP DAQ block to say.
        own = self.a2l.daq_lists if self.a2l is not None and self.protocol == "XCP" else None
        plan = daqs.plan(
            measured,
            processor,
            self.info.max_dto,
            static_lists=static,
            events=limits,
            predefined=own,
        )
        params = {name: p for name, (p, _e, _n) in wanted.items()}

        def start() -> str:
            self._decoder = None  # the old lists' packets are not this plan's
            try:
                first = self.engine.daq_start(plan, processor)
            except Exception:
                self._daq_key, self._daq_names = None, set()
                raise
            self._daq_params = params
            self._daq_plan, self._daq_first = plan, first
            self._clock = {}
            self._daq_names = {key for d in plan.lists for o in d.odts for key, *_ in o.slots}
            self._decoder = daqs.Decoder(plan, processor, self.info.big_endian, first)
            for name in self._daq_names:
                if params[name].choices:
                    self._signals.set_choices(f"XCP/{name}", params[name].choices)
            on = "; ".join(sorted({self._label(d.event, d.prescaler) for d in plan.lists}))
            said = f"DAQ: {len(self._daq_names)} measured by the ECU, on {on}"
            if ready := [str(d.number) for d in plan.lists if d.predefined]:
                said += f"; predefined list(s) {', '.join(ready)} used as they are"
            for name, why in plan.refused:
                said += f"; {name} polled instead: {why}"
            return said

        self._submit("DAQ", start)

    def _lost_cycles(self) -> int:
        """The DAQ cycles the slave has said it lost, either way it says it."""
        decoder = self._decoder
        return self._overload_events + (decoder.overloads if decoder is not None else 0)

    def _say_overloads(self, count: int) -> None:
        """That the slave lost DAQ cycles, no more than once a second."""
        _said, when = self._overloads_said
        now = time.monotonic()
        if now - when >= 1.0:
            self._overloads_said = (count, now)
            self.result.emit(f"{self.protocol}: the slave lost DAQ cycles, {count} so far")

    def _on_daq(self, data: bytes, at: float) -> None:
        """One DAQ packet, on the thread that reads the bus: its values to the
        signal hub, at the ECU's time put onto pycangui's clock."""
        decoder = self._decoder
        if decoder is None:
            return
        sample = decoder.decode(data)
        if (lost := self._lost_cycles()) != self._overloads_said[0]:
            self._say_overloads(lost)
        if sample is None:
            return
        when = at
        if sample.time is not None:
            # The packet arrives some time after the ECU stamped it, never
            # before: the least gap seen is the nearest to the truth. Let rise
            # a little with time, for an ECU clock running slow.
            gap = at - sample.time
            known = self._clock.get(sample.daq)
            if known is None or abs(gap - known[0]) > CLOCK_RESET:
                offset = gap
            else:
                offset = min(gap, known[0] + (at - known[1]) * CLOCK_DRIFT)
            self._clock[sample.daq] = (offset, at)
            when = sample.time + offset
        for name, raw in sample.values.items():
            param = self._daq_params.get(name)
            if param is None:
                continue
            try:
                phys = self._phys(param, decode_value(raw, param.datatype, self._big_endian(param)))
            except (ValueError, ZeroDivisionError, OverflowError):
                continue
            self._signals.push("XCP", name, when, phys, param.unit)
            if when - self._shown_at.get(name, -SHOW_EVERY) >= SHOW_EVERY:
                self._shown_at[name] = when
                self.value.emit(name, phys)

    # --- transfers: the Transfer tab ------------------------------------------------------
    @property
    def is_transferring(self) -> bool:
        return self._busy

    def cancel_transfer(self) -> None:
        """Stop after the piece being sent now, never part way through a command."""
        if self._busy:
            self._cancel.set()
            self.result.emit("Transfer: stopping after this piece")

    def _transfer(self, label: str, fn) -> None:
        """Run a transfer on the worker: minutes rather than one answer, with
        progress, a Cancel, and polling held back meanwhile."""
        if self.engine is None:
            self.result.emit(f"{label}: no XCP engine")
            return
        if self._busy:
            self.result.emit(f"{label}: a transfer is already running")
            return
        if not self._connected:
            self.result.emit(f"{label}: not connected")
            return
        self._busy = True
        self._cancel.clear()
        self.transferring.emit(True)

        def job() -> str:
            done = False
            try:
                self._daq_hold()
                text = fn()
                done = True
                return text
            except _CancelledError:
                return f"{label}: cancelled"
            except (UnsupportedError, VerifyError, images.ImageError) as exc:
                return f"{label}: {exc}"
            finally:
                self._busy = False
                self.transferring.emit(False)
                self.transferred.emit(done)
                if self._processor is not None:
                    self._daq_key = None  # set up afresh: a reset loses the lists
                    self._daq_wanted.emit()

        self._jobs.put((job, label))

    def _daq_hold(self) -> None:
        """Stop the DAQ lists for a transfer, as polling is held back: a slave
        may refuse to program while it sends them, and they take the bus the
        transfer wants. Started again when it has finished."""
        if not self._daq_names:
            return
        self._decoder, self._daq_names = None, set()
        try:
            self.engine.daq_stop()
        except Exception as exc:  # CCP's errors too; the transfer goes ahead
            self.result.emit(f"DAQ not stopped: {exc or type(exc).__name__}")
        else:
            self.result.emit("DAQ stopped while the transfer runs")

    def _step(self) -> None:
        if self._cancel.is_set():
            raise _CancelledError

    def _unlock_now(self, resource: int) -> str:
        """Seed and key on the worker, as one step of a transfer."""
        seed = bytes(self.engine.get_seed(resource))
        if not seed:
            return f"resource 0x{resource:02X} is not protected"
        self.engine.unlock(self._key_for(resource, seed))
        return f"resource 0x{resource:02X} unlocked"

    def plan(self, image: images.Image, areas: list[Area], outside_too: bool = False):
        return plans.make(image.segments, areas, outside_too)

    def flash(self, image: images.Image, areas: list[Area], options: FlashOptions) -> None:
        """Write a file to the slave, area by area, in the order the areas give."""
        plan = self.plan(image, areas, options.outside_too)
        label = "Program" if options.write_with == PROGRAM else "Download"
        if not plan.runs:
            self.result.emit(f"{label}: nothing in the file is inside the areas ticked")
            return

        def fn() -> str:
            engine = self.engine
            said = self.result.emit
            for address, size in plan.outside:
                said(f"{label}: 0x{address:X}+0x{size:X} is in no area, and is left out")
            if options.write_with == PROGRAM:
                if options.unlock:
                    said(f"{label}: {self._unlock_now(engine.pgm_resource)}")
                self._check_pgm(label)
                if options.driver is not None:
                    self._prepare(label, options.driver)
                engine.program_start()
                if options.clear:
                    for n, area in enumerate(plan.clears):
                        self._step()
                        self.progress.emit(f"Erasing {area.name}", n, len(plan.clears))
                        engine.program_clear(area.address, area.size, **_space(area))
                        said(f"{label}: erased {area.name}, 0x{area.address:X}+0x{area.size:X}")
                write = engine.program
            else:
                if options.unlock:
                    said(f"{label}: {self._unlock_now(RESOURCE_CAL)}")
                write = engine.write
            done, total = 0, plan.size
            by_name = {area.name: area for area in plan.clears}
            for name, runs in groupby(plan.runs, key=lambda r: r.area):
                written = 0
                if options.write_with == PROGRAM:
                    # Formatted as its own area says, or plain.
                    area = by_name.get(name)
                    engine.set_program_format(area.format if area is not None else None)
                for run in runs:
                    for piece in plans.chunks(run):
                        self._step()
                        write(piece.address, piece.data, **_space(piece))
                        done += len(piece.data)
                        written += len(piece.data)
                        self.progress.emit(f"Writing {name}", done, total)
                if options.write_with == PROGRAM:
                    engine.program_end()
                said(f"{label}: wrote {written} bytes to {name}")
            if options.write_with == PROGRAM:
                engine.set_program_format(None)
                if options.slave_verify is not None:
                    self._step()
                    engine.program_verify(options.slave_verify, options.verify_value)
                    said(f"{label}: PROGRAM_VERIFY -- the slave says it is good")
            runs = plan.runs
            if options.write_with == PROGRAM:
                # Compressed or encrypted data is not what ends up in memory.
                formatted = {name for name, area in by_name.items() if not area.format.plain}
                runs = [r for r in plan.runs if r.area not in formatted]
                if len(runs) < len(plan.runs) and options.verify != VERIFY_NONE:
                    said(f"{label}: areas sent compressed or encrypted are not verified")
            verified = self._verify(runs, options) if options.verify != VERIFY_NONE and runs else ""
            if options.reset and options.write_with == PROGRAM:
                engine.program_reset()
                self.set_connected(False)
                said(f"{label}: PROGRAM_RESET -- the slave restarts, and is disconnected")
            return f"{label}: {done} bytes in {len(plan.clears)} area(s){verified}"

        self._transfer(label, fn)

    def _check_pgm(self, label: str) -> None:
        """What the slave, or else the A2L, says of programming: one that
        programs only by block sequence is not programmed at all."""
        pgm = self.engine.pgm_processor()
        if pgm is None and self.a2l is not None and self.protocol == "XCP":
            pgm = self.a2l.pgm_processor  # XCP's IF_DATA, nothing to CCP
        if pgm is None:
            return
        if not pgm.absolute:
            raise UnsupportedError(
                "the slave programs by block sequence only (functional mode), which is not done"
            )
        if required := pgm.required():
            self.result.emit(f"{label}: the slave says its data must be {' and '.join(required)}")

    def _prepare(self, label: str, driver: images.Image) -> None:
        """PROGRAM_PREPARE and DOWNLOAD for each segment of a flash driver."""
        for segment in driver.segments:
            self._step()
            self.engine.program_prepare(segment.address, len(segment.data))
            self.engine.write(segment.address, segment.data)
            self.result.emit(
                f"{label}: flash driver, 0x{segment.address:X}+0x{len(segment.data):X}, downloaded"
            )

    def _verify(self, runs, options: FlashOptions) -> str:
        if options.verify == VERIFY_READ_BACK:
            total, done = sum(len(r.data) for r in runs), 0
            for run in runs:
                for piece in plans.chunks(run):
                    self._step()
                    got = self.engine.read(piece.address, len(piece.data), **_space(piece))
                    if got != piece.data:
                        at = _first_difference(got, piece.data)
                        raise VerifyError(
                            f"reading back, 0x{piece.address + at:X} in {run.area} "
                            "is not what was written"
                        )
                    done += len(piece.data)
                    self.progress.emit("Reading back", done, total)
            return ", read back and the same"
        for run in runs:
            for address, data, (kind, value, width) in self._summed(
                run.address, run.data, _space(run)
            ):
                line, same = self._compare(kind, value, width, data, options.checksum_kind)
                self.result.emit(f"Checksum {run.area} 0x{address:X}+0x{len(data):X}: {line}")
                if same is False:
                    raise VerifyError(f"the checksum of {run.area} is not the file's")
        return ", checksums checked"

    def a2l_checksum(self):
        """What the A2L says about this protocol's checksum, if anything."""
        return self.a2l.checksums.get(self.protocol) if self.a2l is not None else None

    def _summed(self, address: int, data, space: dict):
        """BUILD_CHECKSUM over a stretch, in blocks no bigger than the A2L
        allows, nor than the slave says it sums when it refuses a bigger one:
        each block's address, its bytes (or size), and the checksum."""
        size = data if isinstance(data, int) else len(data)
        info = self.a2l_checksum()
        g = self.info.granularity if self.info else 1
        at = 0
        while at < size:
            most = min(m for m in (info and info.max_block, self._sum_most, size) if m)
            part = min(most, size - at)
            self._step()
            try:
                found = self.engine.checksum(address + at, part, **space)
            except XcpError as exc:
                smaller = (exc.max_block or 0) * g
                if exc.code != ERR_OUT_OF_RANGE or not 0 < smaller < part:
                    raise
                self._sum_most = smaller
                self.result.emit(f"Checksum: the slave sums 0x{smaller:X} bytes at a time")
                continue
            yield address + at, (part if isinstance(data, int) else data[at : at + part]), found
            at += part

    def _compare(self, kind, value, width, data, chosen) -> tuple[str, bool | None]:
        """What the slave said, and whether it is the file's: None where it
        cannot be said, for a checksum nobody here knows how to make."""
        digits = 2 * width
        line = f"0x{value:0{digits}X}"
        # Chosen in the tab, then what the slave says it used, then the A2L.
        info = self.a2l_checksum()
        use = next((k for k in (chosen, kind, info and info.kind) if k is not None), None)
        if kind is not None:
            line += f" ({checksum.name(kind)})"
        if data is None:
            return line, None
        if use is None and info is not None:
            return (
                line + f", not compared: the A2L's procedure 0x{info.code:X} is the maker's own",
                None,
            )
        big_endian = bool(self.info and self.info.big_endian)
        expected = checksum.compute(use, data, big_endian) if use is not None else None
        if expected is None:
            return line + ", not compared: no algorithm here to compare it with", None
        expected &= (1 << (8 * width)) - 1
        if expected == value:
            return line + ", the same as the file", True
        return line + f", the file's is 0x{expected:0{digits}X} by {checksum.name(use)}", False

    def upload(self, path: str, areas: list[Area]) -> None:
        """Read the areas out of the slave into one file."""

        def fn() -> str:
            total, done, segments = sum(a.size for a in areas), 0, []
            for area in areas:
                data = bytearray()
                for at in range(0, area.size, plans.CHUNK):
                    self._step()
                    size = min(plans.CHUNK, area.size - at)
                    data += self.engine.read(area.address + at, size, **_space(area))
                    done += size
                    self.progress.emit(f"Reading {area.name}", done, total)
                segments.append(images.Segment(area.address, bytes(data)))
            fmt = images.write_segments(path, segments)
            where = workspace_files.shown(path, self._ctx.workspace_dir)
            return f"Upload: {done} bytes from {len(areas)} area(s) to {where}, {fmt}"

        if not areas:
            self.result.emit("Upload: no areas ticked to read")
            return
        self._transfer("Upload", fn)

    def build_checksums(
        self, areas: list[Area], image: images.Image | None = None, kind: int | None = None
    ) -> None:
        """BUILD_CHECKSUM over each area, or with a file, over the file's
        bytes in each area, so that there is something to compare it with."""
        if image is not None:
            runs = self.plan(image, areas).runs
            ranges = [
                (Area(r.area, r.address, len(r.data), extension=r.extension), r.data) for r in runs
            ]
        else:
            ranges = [(area, None) for area in areas]

        def fn() -> str:
            differ = []
            for n, (area, data) in enumerate(ranges):
                self.progress.emit(f"Checksum {area.name}", n, len(ranges))
                for address, part, (found, value, width) in self._summed(
                    area.address, area.size if data is None else data, _space(area)
                ):
                    size = part if isinstance(part, int) else len(part)
                    sent = None if isinstance(part, int) else part
                    line, same = self._compare(found, value, width, sent, kind)
                    self.result.emit(f"Checksum {area.name} 0x{address:X}+0x{size:X}: {line}")
                    if same is False and area.name not in differ:
                        differ.append(area.name)
            if differ:
                raise VerifyError(f"not the file's in {', '.join(differ)}")
            return ""

        if not ranges:
            self.result.emit("Checksum: nothing to sum -- no areas ticked, or none the file is in")
            return
        self._transfer("Checksum", fn)

    # --- trace labelling ---------------------------------------------------------------
    def classify(self, frame: Frame) -> str | None:
        return self.engine.owns_frame(frame) if self.engine else None


#: How many of an array's values the output line lists before it counts the rest.
ARRAY_SHOWN = 16


def _first_difference(got: bytes, wanted: bytes) -> int:
    """Where two runs of bytes first differ, or where the shorter one ends."""
    for at, (a, b) in enumerate(zip(got, wanted, strict=False)):
        if a != b:
            return at
    return min(len(got), len(wanted))


def _not_done(why: dict[str, str], said: str, most: int = 5) -> str:
    """``; 2 not written: A (why), B (why)`` -- the first few, and how many."""
    if not why:
        return ""
    listed = ", ".join(f"{name} ({reason})" for name, reason in list(why.items())[:most])
    more = f", and {len(why) - most} more" if len(why) > most else ""
    return f"; {len(why)} {said}: {listed}{more}"


def _text(data: bytes) -> str:
    """An ASCII characteristic's bytes as text: up to the first NUL, as Latin-1."""
    return data.split(b"\x00", 1)[0].decode("latin-1")


def _space(param) -> dict:
    """The address extension, as a keyword and only when there is one: an
    engine written before extensions takes an address and nothing else.
    For a parameter, an area or a run of a file alike."""
    return {"extension": param.extension} if param.extension else {}


def _mask(param: Parameter) -> int | None:
    """A parameter's bit mask, where it has one that means anything.

    Not for a float: a mask over the bits of one is not a number.
    """
    if not param.bit_mask or DATATYPES[param.datatype][0] in "efd":
        return None
    return param.bit_mask


def _shift(mask: int) -> int:
    """How far down a masked value is moved: to its own lowest bit."""
    return (mask & -mask).bit_length() - 1
