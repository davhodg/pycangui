# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Bus layer: wraps python-can and delivers frames to the GUI thread.

Design notes (Python / Qt idioms used here):

* python-can's ``Notifier`` owns the receive thread. It fans every frame out
  to a list of *listeners*; the trace collector is one, and protocol stacks
  (canopen's ``Network``) add their own, so there is exactly one reader per bus.
* Qt widgets may only be touched from the main thread. The collector only
  appends to a list under a lock; a ``QTimer`` on the main thread drains it
  every 20 ms and emits one batched signal. Thousands of frames/s become
  ~50 GUI updates/s.
* ``dataclass(slots=True)`` makes a cheap record type -- the Python
  equivalent of a plain C struct.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import can
from PySide6.QtCore import QObject, QTimer, Signal, Slot

from pycangui.core import bus_error, bus_health, pcan_reads, udp_reach, usb_adapters
from pycangui.core.cyclic_retry import CyclicRetry
from pycangui.core.detect import (
    coerce_channel,
    needs_channel,
    summarise,
    takes_data_bitrate,
    takes_fd,
)
from pycangui.core.filters import Rule, as_can_filters, describe
from pycangui.core.logbridge import Repeats


def frame_bits(dlc: int, extended: bool, fd: bool) -> int:
    """Roughly how many bits a frame occupies on the wire.

    Classic CAN: 47 bits of overhead for an 11-bit id, 67 for a 29-bit one,
    plus the data. Bit stuffing adds up to a fifth more on unlucky payloads,
    so a nominal 20% is included -- bus load is an indication, not a
    measurement, and the exact figure depends on the data itself. CAN FD with
    bit rate switching sends its data faster than its header, which this does
    not model, so FD loads read high.
    """
    overhead = 67 if extended else 47
    return int((overhead + 8 * dlc) * 1.2)


@dataclass(slots=True)
class Frame:
    """One CAN frame as seen on the bus (both directions)."""

    timestamp: float  # seconds since connect
    channel: str
    can_id: int
    extended: bool
    fd: bool
    rx: bool  # True = received, False = transmitted by us
    data: bytes
    kind: str = ""  # protocol label, filled in by the trace view (hook frame_kind)
    #: An error frame rather than traffic: the controller reporting a
    #: fault on the wire. Its id carries error flags, not an identifier.
    error: bool = False
    group: str = "Other"  # filter group, from the CAN id (see core.classify)
    #: What its counter and checksum were checked for, as CAN Transmit says it,
    #: or "" for a frame nobody checks; see core.rx_checks.
    checked: str = ""
    #: What that check found wrong, or "" when it was right.
    fault: str = ""
    #: Which kind of error it reports, where the adapter says: see core.bus_error.
    error_type: str = ""

    @property
    def dlc(self) -> int:
        return len(self.data)


#: Backends that refuse to be asked for what was sent on them: python-can's
#: UDP multicast bus raises rather than open. It hands it back all the same --
#: a multicast group delivers to everyone in it, the sender too -- but marked
#: as received, so pycangui tells its own frames from the others itself.
NO_ECHO = frozenset({"udp_multicast"})
#: How long a frame sent waits to come back before it is no longer looked for.
ECHO_WAIT_S = 2.0


#: Who keeps a cyclic message's time, by the kind of task python-can made.
TIMED_HERE = "pycangui"
TIMED_BY_DRIVER = "the adapter or its driver"


@dataclass
class Cyclic:
    """One cyclic message started through ``send_periodic``, and whose it is.

    Kept by the bus manager rather than read out of python-can, whose own list
    is not part of its interface, so that what is repeating on a channel can
    always be said -- above all when the adapter is the one keeping time,
    where nothing in this process would otherwise show it.
    """

    task: object
    owner: str
    can_id: int
    data: bytes
    extended: bool
    fd: bool
    period_s: float

    @property
    def timed_by(self) -> str:
        """pycangui, on a thread of python-can's, or the adapter's own scheduler."""
        threaded = isinstance(self.task, can.broadcastmanager.ThreadBasedCyclicSendTask)
        return TIMED_HERE if threaded else TIMED_BY_DRIVER


def stop_task(task) -> str | None:
    """Stop one cyclic task; why it would not stop, or None if it did."""
    try:
        task.stop()
    except Exception as exc:  # a driver refusing, whatever it calls that
        return f"{type(exc).__name__}: {exc}"
    return None


class _Collector(can.Listener):
    """Runs on the Notifier thread; just stores frames for the GUI to drain."""

    def __init__(self, channel: str, t0: float, interface: str = "") -> None:
        self._channel = channel
        self._interface = interface  # which says how its error frames are read
        self._t0 = t0
        self._lock = threading.Lock()
        self._batch: list[Frame] = []
        #: What was sent on a backend that does not mark its echoes, oldest
        #: first, each with when: (id, extended, data, sent at).
        self._sent: deque[tuple[int, bool, bytes, float]] = deque()
        #: Counted as well as listed, so the log can say when a bus starts
        #: and stops producing them without a line per frame.
        self.errors = 0
        #: The kinds among them, in the order first seen.
        self._error_types: dict[str, None] = {}

    def expect(self, msg: can.Message) -> None:
        """A frame about to be sent, to be known for ours when it comes back."""
        with self._lock:
            self._sent.append(
                (msg.arbitration_id, msg.is_extended_id, bytes(msg.data), time.monotonic())
            )

    def _ours(self, msg: can.Message) -> bool:
        """Whether a frame received is one sent here coming back: the oldest
        still waiting, if it is the same frame. Called with the lock held."""
        now = time.monotonic()
        while self._sent and now - self._sent[0][3] > ECHO_WAIT_S:
            self._sent.popleft()
        if self._sent and self._sent[0][:3] == (
            msg.arbitration_id,
            msg.is_extended_id,
            bytes(msg.data),
        ):
            self._sent.popleft()
            return True
        return False

    def on_message_received(self, msg: can.Message) -> None:
        if self._sent and msg.is_rx:
            with self._lock:
                if self._ours(msg):
                    msg.is_rx = False
        frame = self._to_frame(msg)
        with self._lock:
            if frame.error:
                self.errors += 1
                if frame.error_type:
                    self._error_types[frame.error_type] = None
            self._batch.append(frame)

    def _to_frame(self, msg: can.Message) -> Frame:
        error = bool(msg.is_error_frame)
        data = bytes(msg.data)
        return Frame(
            timestamp=time.monotonic() - self._t0,
            channel=self._channel,
            can_id=msg.arbitration_id,
            extended=msg.is_extended_id,
            fd=msg.is_fd,
            rx=msg.is_rx,  # python-can marks our own echoed frames is_rx=False
            data=data,
            error=error,
            error_type=bus_error.error_type(self._interface, msg.arbitration_id, data)
            if error
            else "",
        )

    def drain(self) -> list[Frame]:
        with self._lock:
            batch, self._batch = self._batch, []
        return batch

    def take_errors(self) -> tuple[int, list[str]]:
        """How many error frames since last asked, and the kinds among them."""
        with self._lock:
            count, self.errors = self.errors, 0
            types, self._error_types = list(self._error_types), {}
        return count, types

    def on_error(self, exc: Exception) -> None:
        pass  # reported through Notifier.exception, see BusManager._drain


class BusManager(QObject):
    """Owns the python-can bus and its Notifier. Lives in the GUI thread.

    Signals:
        connected(str): emitted after a successful connect, with a description
        disconnected(): emitted just before the bus goes away
        frames(list): batches of Frame objects (rx and tx)
        error(str): human readable error text
    """

    connected = Signal(str)
    disconnected = Signal()
    frames = Signal(list)
    error = Signal(str)
    note = Signal(str)  # worth saying, but not a failure
    warning = Signal(str)  # what was asked for did not happen

    DRAIN_PERIOD_MS = 20
    LOAD_PERIOD_MS = 500
    #: How long a newly connected bus may stay silent before saying so. A
    #: wrong bitrate connects perfectly happily and then hears nothing, which
    #: is indistinguishable from a quiet bus unless somebody mentions it.
    QUIET_WARNING_S = 5.0
    #: How long the bus must be free of error frames before saying they stopped.
    ERROR_QUIET_S = 2.0

    def __init__(self, channel_name: str = "CAN", clock_start: float | None = None) -> None:
        super().__init__()
        self.bus: can.BusABC | None = None
        self.notifier: can.Notifier | None = None
        #: Shown in the trace's Ch column; distinguishes one adapter from another.
        self.channel_name = channel_name
        #: python-can interface name while connected, "" otherwise. Replay asks
        #: for it: putting frames onto "virtual" is harmless, onto anything else
        #: it is real traffic on a real bus.
        self.interface = ""
        #: The backend's channel while connected -- "vcan0", "can0", 0 -- as
        #: opposed to channel_name, which is what the user called this channel.
        self.channel = ""
        self.description = ""
        self.bitrate = 0
        self.fd = False
        #: Percentage of the bus's capacity used, refreshed every LOAD_PERIOD_MS.
        self.load_percent = 0.0
        self._bits = 0
        self._bits_at = time.monotonic()
        self._connected_at = 0.0
        self._seen_a_frame = False
        #: The reader's errors, said once and then counted.
        self._reader_repeats = Repeats()
        self._state = ""
        #: How the controller is doing: one of the states in core.bus_health.
        self.health = bus_health.DOWN
        #: The last state socketcan's error frames announced. They are sent
        #: when it changes, not while it lasts, so it is kept between them.
        self._frame_health: str | None = None
        #: What connect_bus was given, so recover() can open the same bus again.
        self._opened_with: dict = {}
        self._error_frames = 0
        self._erroring = False
        self._errors_at = 0.0
        self._collector: _Collector | None = None
        #: Acceptance rules handed to the driver: see core/filters.py. Empty
        #: is the normal state and means everything gets through.
        self.filters: list[Rule] = []
        #: Channels share a clock so frames from different adapters line up.
        self._t0 = time.monotonic() if clock_start is None else clock_start
        self._shared_clock = clock_start is not None
        self._timer = QTimer(self, interval=self.DRAIN_PERIOD_MS, timeout=self._drain)
        self._load_timer = QTimer(self, interval=self.LOAD_PERIOD_MS, timeout=self._update_load)
        self._load_timer.start()
        #: What send_periodic started and has not been stopped, oldest first.
        self._cyclic: list[Cyclic] = []
        self._retry = CyclicRetry()
        #: Cyclic messages are failing, and it has been said.
        self._sends_failing = False
        self._sends_lost = 0

    def now(self) -> float:
        """Seconds on the shared clock: what Frame.timestamp is measured against."""
        return time.monotonic() - self._t0

    @property
    def is_connected(self) -> bool:
        return self.bus is not None

    def connect_bus(
        self,
        interface: str,
        channel: str,
        bitrate: int,
        fd: bool,
        extra: dict | None = None,
        data_bitrate: int = 0,
    ) -> None:
        """Join a bus.

        ``extra`` is the rest of the configuration the adapter reported when
        it was detected -- an IXXAT's ``unique_hardware_id``, a Vector's
        ``serial``. Without it a channel number is ambiguous as soon as two
        of the same adapter are plugged in, since each numbers its own
        channels from zero.
        """
        if self.bus is not None:
            self.disconnect_bus()
        # The channel is coerced because the backends disagree about its type
        # and a text box can only produce a string.
        channel_value = coerce_channel(interface, channel)
        if channel_value == "" and needs_channel(interface):
            # Left to the backend, an empty box is "invalid literal for int()".
            self.error.emit(
                f"Connect failed: no {interface} channel chosen. Choose one in the "
                "Channel list, which lists the adapters found when it is opened."
            )
            return
        kwargs: dict = {"interface": interface, "channel": channel_value}
        # So the trace shows what pycangui sent -- except on a backend that
        # cannot, which echoes it here instead (see _echo_sends).
        if interface not in NO_ECHO:
            kwargs["receive_own_messages"] = True
        if interface == "udp_multicast":
            # Tools > Settings > UDP multicast: off, this computer, or the network.
            if udp_reach.reach() == udp_reach.OFF:
                self.error.emit(
                    f"Connect failed: {self.channel_name}: UDP multicast is off in "
                    "Tools > Settings > UDP multicast"
                )
                return
            kwargs["hop_limit"] = udp_reach.hop_limit()
        if interface != "virtual":
            kwargs["bitrate"] = bitrate
            # Only what the backend declares. Handing fd=True to one that does
            # not take it is swallowed by its **kwargs, and the channel opens
            # as classic CAN while everything on screen says FD.
            if fd:
                if takes_fd(interface):
                    kwargs["fd"] = True
                if data_bitrate and takes_data_bitrate(interface):
                    kwargs["data_bitrate"] = data_bitrate
                if not takes_fd(interface):
                    self.warning.emit(
                        f"{self.channel_name}: python-can's {interface} backend takes no "
                        "FD setting -- it wants a timing object, which needs the "
                        "controller's clock -- so this channel will open as classic CAN. "
                        "Set FD in the adapter's own driver."
                    )
                elif data_bitrate and not takes_data_bitrate(interface):
                    self.warning.emit(
                        f"{self.channel_name}: the {interface} backend takes no data "
                        f"bitrate, so the {data_bitrate // 1000} kbit/s asked for is not "
                        "being sent; the data phase will run at whatever the driver is "
                        "set to."
                    )
        # Ours win: bitrate and FD are the user's choice, not the adapter's.
        kwargs.update({k: v for k, v in (extra or {}).items() if k not in kwargs})
        usb_adapters.prepare(interface)
        try:
            self.bus = can.Bus(**kwargs)
        except Exception as exc:  # python-can raises a zoo of exception types
            self.error.emit(f"Connect failed: {exc}")
            return
        if interface == "pcan":
            pcan_reads.wait_when_empty(self.bus)
        if interface == "udp_multicast" and udp_reach.reach() == udp_reach.COMPUTER:
            try:
                udp_reach.keep_to_this_computer(self.bus, self._dropped_from)
            except RuntimeError as exc:
                self.bus.shutdown()
                self.bus = None
                self.error.emit(
                    f"Connect failed: {self.channel_name} cannot keep to this computer: {exc}"
                )
                return
        if not self._shared_clock:
            self._t0 = time.monotonic()
        self._retry = CyclicRetry()
        self._retry.attach(self.bus)
        self._sends_failing = False
        self._sends_lost = 0
        self._collector = _Collector(self.channel_name, self._t0, interface)
        if interface in NO_ECHO:
            self._echo_sends(self.bus)
        # Before the notifier starts, so a filtered channel never has a
        # window at the beginning where everything comes through.
        self._apply_filters()
        self.notifier = can.Notifier(self.bus, [self._collector], timeout=0.02)
        self._timer.start()
        self.bitrate = bitrate
        # The virtual bus carries whatever it is handed, FD frames included,
        # so trying UDS over FD without hardware is possible there.
        self.fd = fd and (interface == "virtual" or takes_fd(interface))
        self.interface = interface
        self.channel = str(channel_value)
        self._connected_at = time.monotonic()
        self._seen_a_frame = False
        self._error_frames = 0
        self._erroring = False
        self._state = self._read_state()
        self._frame_health = None
        self.health = bus_health.OK
        self._opened_with = {
            "interface": interface,
            "channel": channel,
            "bitrate": bitrate,
            "fd": fd,
            "extra": extra,
            "data_bitrate": data_bitrate,
        }
        self.data_bitrate = data_bitrate if fd else 0
        fd_text = ""
        if fd:
            fd_text = " FD"
            if data_bitrate and takes_data_bitrate(interface):
                fd_text += f" (data {data_bitrate // 1000} kbit/s)"
        # The identifying part of extra belongs in the description: with two
        # adapters attached, "ixxat:0" alone does not say which one.
        identity = summarise(extra or {})
        where = f"{interface}:{channel_value}" + (f" [{identity}]" if identity else "")
        self.description = f"{where} @ {bitrate} bit/s{fd_text}"
        self.connected.emit(self.description)

    # --- acceptance filtering ---------------------------------------------------
    def set_filters(self, rules: list[Rule]) -> None:
        """Accept only these identifiers, or everything where there are none.

        Kept whether or not a bus is open, so it is in force the moment one
        is: a filter that only took effect on a channel that happened to be
        connected would be off at exactly the time somebody set it.
        """
        was = self.filters
        self.filters = list(rules)
        if self.bus is None:
            return
        # Taking a filter off is worth a line of its own, and only here:
        # every connect would otherwise announce the absence of one.
        self._apply_filters(clearing=bool(was) and not self.filters)

    def _apply_filters(self, clearing: bool = False) -> None:
        """Hand them to python-can, and say out loud what is now hidden.

        Said on every connect rather than only on a change. This is the one
        setting in pycangui that makes traffic disappear, and the line in the
        log is the record of when it started -- what somebody reads when they
        ask why the node stopped answering an hour ago.
        """
        if self.bus is None:
            return
        try:
            self.bus.set_filters(as_can_filters(self.filters))
        except Exception as exc:  # a backend that will not take them
            self.warning.emit(
                f"{self.channel_name}: this adapter would not take a message filter "
                f"({exc}), so every frame is still arriving."
            )
            return
        if self.filters:
            self.warning.emit(
                f"{self.channel_name}: message filter applied -- {describe(self.filters)}. "
                "Everything else is dropped before pycangui sees it, so it is not "
                "traced, decoded, recorded or answered."
            )
        elif clearing:
            self.note.emit(f"{self.channel_name}: message filter cleared, all ids accepted")

    @Slot()
    def disconnect_bus(self) -> None:
        if self.bus is None:
            return
        # Cleared before the signal, not after: anything that listens for the
        # disconnection and then asks what the channel was would otherwise be
        # told it is still an FD channel that no longer exists.
        self.fd = False
        self.disconnected.emit()  # protocol stacks detach their listeners first
        self._stop_periodic_tasks()
        self._timer.stop()
        self.notifier.stop(timeout=1.0)
        self._drain()
        try:
            self.bus.shutdown()
        except Exception as exc:  # the driver's own failure: the channel is gone all the same
            self.error.emit(f"{self.channel_name}: the adapter did not close cleanly: {exc}")
        self.bus = self.notifier = self._collector = None
        self._cyclic.clear()
        self.description = ""
        self.interface = ""
        self.channel = ""
        self.load_percent = 0.0
        self.health = bus_health.DOWN

    @property
    def sets_bitrate(self) -> bool:
        """Whether the bitrate pycangui opens a channel at is the one it runs at.

        Not on socketcan: the kernel's interface has its bitrate from
        ``ip link``, and python-can passes the one it is given nowhere. The
        same for socketcand, whose daemon owns the interface, and for UDP
        multicast, which has no bitrate at all.
        """
        return self.interface not in ("socketcan", "socketcand", "udp_multicast")

    def reopen(self) -> bool:
        """Close the channel and open it again exactly as before."""
        if self.bus is None:
            return False
        return self.reconnect_at(self._opened_with["bitrate"])

    def _dropped_from(self, host: str) -> None:
        # From python-can's receive thread: a signal crosses to the GUI thread.
        self.note.emit(
            f"{self.channel_name}: frames from {host}, another computer, are dropped: "
            "UDP multicast is set to this computer only"
        )

    def reconnect_at(self, bitrate: int) -> bool:
        """Close the channel and open it again as before, at another bitrate.

        For following a bus that has been moved -- LinkControl, where the ECUs
        change rate and pycangui has to go with them. The rest is what the
        channel was opened with; the rate is not saved as the channel's own,
        so the next connect is at the configured one again. Everything on the
        channel sees a disconnect and a connect, as it would for a restart.
        """
        if self.bus is None:
            return False
        self.connect_bus(**dict(self._opened_with, bitrate=bitrate))
        return self.is_connected

    def add_listener(self, listener: can.Listener) -> None:
        """Let a protocol stack see every frame (canopen.Network etc.)."""
        if self.notifier is not None:
            self.notifier.add_listener(listener)

    def remove_listener(self, listener: can.Listener) -> None:
        if self.notifier is not None and listener in self.notifier.listeners:
            self.notifier.remove_listener(listener)

    def _echo_sends(self, bus) -> None:
        """Note each frame sent on ``bus``, so that it is shown as sent when the
        multicast group hands it back. On the bus object itself, so that a
        cyclic transmission and a protocol stack sending through it are
        noted as well as ``send``."""
        real = bus.send
        collector = self._collector

        def send(msg: can.Message, timeout: float | None = None) -> None:
            collector.expect(msg)  # before: it can be back before send returns
            real(msg, timeout)

        bus.send = send

    def send(
        self,
        can_id: int,
        data: bytes,
        *,
        extended: bool = False,
        fd: bool = False,
        brs: bool = False,
    ) -> None:
        """One frame; on CAN FD with ``brs``, its data at the faster rate."""
        if self.bus is None:
            self.error.emit("Not connected")
            return
        msg = can.Message(
            arbitration_id=can_id,
            data=data,
            is_extended_id=extended,
            is_fd=fd,
            bitrate_switch=fd and brs,
        )
        try:
            self.bus.send(msg)
        except can.CanError as exc:
            self.error.emit(f"Send failed: {exc}")

    def send_periodic(
        self,
        can_id: int,
        data: bytes,
        period_s: float,
        *,
        extended: bool = False,
        fd: bool = False,
        modifier: Callable[[can.Message], None] | None = None,
        owner: str = "",
    ) -> can.broadcastmanager.CyclicSendTaskABC | None:
        """Start a cyclic transmission; hardware-timed where the adapter supports it.

        ``modifier`` is handed each frame just before it is sent, to change
        it -- a counter, a checksum. It is called from python-can's sending
        thread, which then does the timing in place of the adapter.

        Returns the task (``task.modify_data(msg)`` / ``task.stop()``), or None
        if not connected. All tasks are stopped automatically on disconnect.
        ``owner`` says whose it is -- "CAN Transmit: EngineSpeed" -- for
        Help > Diagnostics, which lists what is repeating on each channel.
        """
        if self.bus is None:
            self.error.emit("Not connected")
            return None
        msg = can.Message(arbitration_id=can_id, data=data, is_extended_id=extended, is_fd=fd)
        try:
            task = self.bus.send_periodic(msg, period_s, modifier_callback=modifier)
        except can.CanError as exc:
            self.error.emit(f"Cyclic send failed: {exc}")
            return None
        entry = Cyclic(task, owner, can_id, bytes(data), extended, fd, period_s)
        self._cyclic.append(entry)
        stop = task.stop

        def forgotten_once_stopped(*args, **kwargs):
            if entry in self._cyclic:
                self._cyclic.remove(entry)
            return stop(*args, **kwargs)

        task.stop = forgotten_once_stopped
        return task

    def cyclic(self) -> list[Cyclic]:
        """The cyclic messages started here and still running, oldest first."""
        return list(self._cyclic)

    def untracked_tasks(self) -> list | None:
        """Cyclic tasks on the bus that send_periodic did not start -- the
        console's, a script's, a library's like CANopen's SYNC -- or None
        where this python-can does not say."""
        if self.bus is None:
            return []
        tasks = getattr(self.bus, "_periodic_tasks", None)
        if not isinstance(tasks, list):
            return None
        mine = {id(entry.task) for entry in self._cyclic}
        return [task for task in tasks if id(task) not in mine]

    def _stop_periodic_tasks(self) -> None:
        """Every cyclic task on the bus, one at a time, saying which would not stop.

        One at a time because python-can's own stop_all leaves the rest
        undefined once one of them raises, and an adapter that keeps time
        itself is exactly where one might: what it was not told to stop, it
        goes on sending after the channel has gone.
        """
        tasks = [*(entry.task for entry in self._cyclic), *(self.untracked_tasks() or [])]
        for task in tasks:
            if (why := stop_task(task)) is not None:
                ids = getattr(task, "messages", None) or []
                which = f"0x{ids[0].arbitration_id:X}" if ids else "a cyclic message"
                self.error.emit(
                    f"{self.channel_name}: {which} could not be stopped ({why}). An adapter "
                    "that times its cyclic messages itself may still be sending it: unplug "
                    "or reset the adapter to be sure."
                )
        known = getattr(self.bus, "_periodic_tasks", None)
        if isinstance(known, list):
            # Each has been asked once, above. Left in python-can's list, the
            # one that refused would be asked again by its shutdown, and the
            # same failure said twice more.
            known.clear()
        else:
            try:
                self.bus.stop_all_periodic_tasks()  # a python-can that does not say
            except Exception as exc:
                self.error.emit(f"{self.channel_name}: stopping cyclic messages failed: {exc}")
        self._cyclic.clear()

    # --- what the controller is doing ---------------------------------------------
    def _read_state(self) -> str:
        """The controller's state, or "" if the backend does not report one.

        Every backend answers -- python-can's base class returns ACTIVE -- so
        a backend that does not really know simply never appears to change.
        """
        if self.bus is None:
            return ""
        try:
            return str(getattr(self.bus, "state", "")).rsplit(".", 1)[-1]
        except Exception:  # reading it talks to the driver, which can fail
            return ""

    def _adapter_health(self) -> str | None:
        """What the adapter itself says about its controller, or None."""
        if self.bus is None:
            return None
        if self.interface == "pcan":
            try:
                code = self.bus.status()
            except Exception:  # a driver call, which can fail like any other
                return None
            return bus_health.from_pcan_status(int(getattr(code, "value", code)))
        return bus_health.from_state(self.interface, self._read_state())

    def _judge_health(self) -> str:
        """The worst of what the adapter reports, what socketcan's error
        frames last announced, and whether error frames are arriving at all."""
        if not self.is_connected:
            return bus_health.DOWN
        seen = bus_health.WARNING if self._erroring else None
        return bus_health.worst(self._adapter_health(), self._frame_health, seen)

    @property
    def health_detail(self) -> str:
        """The state in words, and how far it can be trusted on this adapter."""
        return bus_health.explain(self.health, self.interface)

    def _report_health(self) -> None:
        """Say when the controller goes error passive or bus off, or the adapter
        itself fails, and when it is back.

        This is the difference between a quiet bus and a broken one. An
        adapter that has gone bus off -- the wrong bitrate, a shorted line, no
        termination -- stays connected and simply hears nothing, which is
        exactly what an idle bus looks like from the outside.

        Warning on its own is not logged: on most adapters it only ever comes
        from error frames arriving, and those already say so.
        """
        health = self._judge_health()
        was, self.health = self.health, health
        if health == was or not self.is_connected:
            return
        serious = bus_health.SEVERITY[bus_health.PASSIVE]
        name = self.channel_name
        if health == bus_health.FAULT:
            self.error.emit(
                "the adapter is not working, so nothing is sent or received."
                f"{self._adapter_says()} It may have been unplugged: check it, then "
                "disconnect and connect again."
            )
        elif health == bus_health.BUS_OFF:
            # An error is said with the channel's name in front by Channels.
            self.error.emit(
                "bus off. The controller has stopped taking part in the bus "
                "and hears nothing until it is restarted. Fix the cause first -- "
                "usually the bitrate, the wiring or the termination -- then click "
                f"{name} in the status bar and choose Recover from bus off."
            )
        elif health == bus_health.PASSIVE:
            self.warning.emit(
                f"{name}: error passive. The controller has counted enough errors to "
                "stop flagging the ones it sees, and is close to going bus off; check "
                "the bitrate, the wiring and the termination."
            )
        elif bus_health.SEVERITY[was] >= serious:
            now = "error active" if health == bus_health.OK else "errors still being seen"
            self.note.emit(f"{name}: no longer {was}, {now}")

    def recover(self) -> bool:
        """Restart a controller that has gone bus off. Returns whether it was.

        The adapter's own reset where python-can has one (PCAN, Vector, NI);
        the kernel's restart on socketcan, which needs the right to configure
        the interface; otherwise the channel is closed and opened again, which
        restarts any controller but looks to the protocol panes like a
        disconnect and a reconnect.

        None of these fixes the cause, and nothing here calls it by itself: a
        controller restarted onto the wrong bitrate goes straight back to
        putting error frames on a bus with working nodes on it.
        """
        name = self.channel_name
        if self.bus is None:
            self.warning.emit(f"{name}: not connected, so there is no controller to restart")
            return False
        was = self.health
        reopened = False
        if self.interface == "socketcan":
            done = self._restart_socketcan()
        else:
            done = False
            reset = getattr(self.bus, "reset", None)
            if callable(reset):
                try:
                    done = reset() is not False
                except Exception as exc:  # the driver's own failure, whatever it is
                    self.note.emit(f"{name}: the adapter's reset failed ({exc}); reopening")
            if not done:
                self.connect_bus(**self._opened_with)
                done = reopened = self.is_connected
        if done and not reopened:
            # A restart is the driver's or the kernel's own, and what it
            # does to acceptance filtering is theirs too. Set them again
            # rather than find out. Not after a reopen: connect_bus has
            # already done it, and saying so twice reads as two filters.
            self._apply_filters()
        if done:
            self._frame_health = None
            self._erroring = False
            self.health = bus_health.OK
            self.note.emit(
                f"{name}: controller restarted (it was {was}). If it goes bus off "
                "again, whatever put it there is still there."
            )
        return done

    def _restart_socketcan(self) -> bool:
        command = ["ip", "link", "set", self.channel, "type", "can", "restart"]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            failure = str(exc)
        else:
            if result.returncode == 0:
                return True
            failure = (result.stderr or result.stdout or "").strip()
        self.warning.emit(
            f"{self.channel_name}: could not restart {self.channel} ({failure}). "
            "Restarting a socketcan interface needs the right to configure it: run "
            f"'sudo ip link set {self.channel} type can restart', or give the "
            "interface a restart-ms when bringing it up and the kernel does it itself."
        )
        return False

    def _report_error_frames(self, now: float) -> None:
        """Say when error frames start and stop, not that each one happened.

        The frames themselves go to the trace like any others, under their own
        filter group, because that is where you look at frames. The log gets
        the condition: a bus in trouble produces thousands a second, and a
        line each would bury everything else in it.
        """
        if self._collector is None:
            return
        count, types = self._collector.take_errors()
        if count:
            self._error_frames += count
            self._errors_at = now
            if not self._erroring:
                self._erroring = True
                said = f" ({', '.join(types)})" if types else ""
                self.note.emit(
                    f"{self.channel_name}: error frames on the bus{said}. The controller is "
                    "rejecting what it sees; check the bitrate, the wiring and the "
                    "termination. They are listed in the trace under Bus errors."
                )
        elif self._erroring and now - self._errors_at > self.ERROR_QUIET_S:
            self._erroring = False
            self.note.emit(
                f"{self.channel_name}: error frames stopped ({self._error_frames} in total)"
            )

    def _report_failed_sends(self, now: float) -> None:
        """Say when cyclic messages stop getting out, and when they do again.

        Once for the channel, not once a message or a period: what stops one
        stops them all, and they are all still being tried.
        """
        failing, over = self._retry.check(now)
        self._sends_lost += sum(each.lost for each in over)
        if failing and not self._sends_failing:
            self._sends_failing = True
            first = failing[0]
            which = f"0x{first.task.messages[0].arbitration_id:X}"
            if len(failing) > 1:
                which += f" and {len(failing) - 1} more"
            self.warning.emit(
                f"{self.channel_name}: cyclic messages are not being sent ({which}): "
                f"{first.why}. They are still being tried."
            )
        elif self._sends_failing and not failing:
            self._sends_failing = False
            lost, self._sends_lost = self._sends_lost, 0
            if any(not each.task.stopped for each in over):
                self.note.emit(
                    f"{self.channel_name}: cyclic messages are being sent again "
                    f"({lost} were not sent)"
                )

    def _quiet_advice(self) -> str:
        """Why a connected channel might have heard nothing, for this channel.

        A virtual channel has no bitrate, no wiring and no termination, so
        offering those as the likely causes -- which is the right answer for
        an adapter -- is worse than saying nothing. It carries only what
        pycangui itself puts on it.
        """
        seconds = f"{self.QUIET_WARNING_S:.0f} s"
        if self.interface == "virtual":
            return (
                f"connected to {self.description}, and nothing has been received in "
                f"{seconds}. A virtual channel is a loopback inside pycangui: it only "
                "carries what pycangui puts on it. Connect to the Demo device channel, "
                "replay a log onto it, or send something from the Transmit pane."
            )
        return (
            f"connected to {self.description} but nothing has been received in {seconds}. "
            "If the bus is not idle, check the bitrate, wiring or termination."
            f"{self._adapter_says()}"
        )

    def _adapter_says(self) -> str:
        """What a PCAN says of itself, good or bad: an adapter that has stopped
        working hears nothing, and otherwise looks the same as an idle bus."""
        if self.interface != "pcan":
            return ""
        try:
            code = int(self.bus.status())
            said = "no fault" if code == 0 else self.bus.status_string() or "a fault"
        except Exception as exc:  # a driver call, which can fail like any other
            return f" The adapter's status could not be read: {exc}"
        return f" The adapter reports {said} (status 0x{code:X})."

    def _update_load(self) -> None:
        now = time.monotonic()
        elapsed = now - self._bits_at
        capacity = self.bitrate * elapsed
        if self.is_connected and capacity > 0:
            self.load_percent = min(100.0, 100.0 * self._bits / capacity)
        else:
            self.load_percent = 0.0
        self._bits = 0
        # Error frames first: whether they are still arriving is part of health.
        self._report_error_frames(now)
        self._report_failed_sends(now)
        self._report_health()
        self._bits_at = now

    def _drain(self) -> None:
        if self._collector is None:
            return
        batch = self._collector.drain()
        if batch:
            if self.interface == "socketcan":
                # Only socketcan's error frames say when the controller's
                # state changes.
                for f in batch:
                    if f.error:
                        said = bus_health.from_socketcan_error(f.can_id, f.data)
                        self._frame_health = said or self._frame_health
            self._bits += sum(frame_bits(f.dlc, f.extended, f.fd) for f in batch)
            self._seen_a_frame = True
            self.frames.emit(batch)
        elif (
            not self._seen_a_frame
            and self._connected_at
            and time.monotonic() - self._connected_at > self.QUIET_WARNING_S
        ):
            # Said once: after this the flag stops the check, whether or not a
            # frame ever turns up.
            self._seen_a_frame = True
            self.note.emit(f"{self.channel_name}: {self._quiet_advice()}")
        if self.notifier is not None and self.notifier.exception is not None:
            exc, self.notifier.exception = self.notifier.exception, None
            # A frame nobody acknowledges is sent again and again by the
            # controller, and some backends raise for every one of them: said
            # once, then counted, as the libraries' own lines are.
            for text, _level in self._reader_repeats.say(
                (f"Bus reader error: {exc}", "error"), time.monotonic()
            ):
                self.error.emit(text)


def available_interfaces() -> list[str]:
    """Interfaces python-can knows about, virtual first so dev works without hardware.

    Read from python-can's live table rather than VALID_INTERFACES, which is
    a copy frozen when python-can is imported and so never includes a CAN
    interface added from your components folder afterwards.
    """
    names = sorted(can.interfaces.BACKENDS)
    names.remove("virtual")
    return ["virtual", *names]
