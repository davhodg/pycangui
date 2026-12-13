# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Toolbar for the channels: pick one, configure it, connect it.

The selected channel is also the one the protocol panes (CANopen, UDS, J1939,
XCP) work with, so there is a single notion of "the channel I am on". The
trace, the recorder and the decoders always see every connected channel.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QInputDialog,
    QLabel,
    QPushButton,
    QToolBar,
    QToolButton,
)

from pycangui.core.bus import available_interfaces
from pycangui.core.channels import Channels
from pycangui.core.context import Context
from pycangui.core.detect import (
    Channel,
    channels_for,
    has_bitrate,
    takes_a_channel,
)
from pycangui.core.filters import describe
from pycangui.core.worker import Worker
from pycangui.ui import fonts, icons, message_filter, text_colours
from pycangui.ui.message_filter import (
    FILTER_LABEL,
    FILTER_TIP,
    FILTERED_LABEL,
)

#: Arbitration bitrates, slowest first. 50 and 100 kbit/s are ordinary on
#: machinery and marine buses, where a long backbone costs more than speed.
BITRATES = (50_000, 100_000, 125_000, 250_000, 500_000, 1_000_000)
DEFAULT_BITRATE = 500_000

#: Data phase rates for CAN FD. The data phase is the point of FD: the
#: arbitration phase still runs at the bitrate above, so both are chosen.
DATA_BITRATES = (
    500_000,
    1_000_000,
    2_000_000,
    4_000_000,
    5_000_000,
    8_000_000,
    10_000_000,
)
DEFAULT_DATA_BITRATE = 2_000_000
#: Detecting while the list opens blocks the window, so it is capped well
#: below the background timeout.
EXPAND_TIMEOUT_S = 2.0
ROLE_EXTRA = 0x0100  # Qt.UserRole: the rest of a detected adapter's configuration


BITRATE_TIP = (
    "The arbitration bitrate, which every node on the bus has to agree\n"
    "on. Getting it wrong is the usual reason a bus looks idle."
)
NO_BITRATE_TIP = (
    "{interface} has no bitrate: it carries frames between programs, on this\n"
    "computer and on the local network, and there is no wire to time."
)


class ChannelBox(QComboBox):
    """The channel drop-down, which looks for adapters when it is opened.

    Detection normally runs in the background when the interface changes, so
    opening this is usually instant. Where it has not run for the interface
    in question -- the first open after starting up -- it runs here and
    briefly blocks, which beats showing a list that is out of date.
    """

    expanded = Signal()

    def showPopup(self) -> None:
        self.expanded.emit()
        super().showPopup()


class ConnectBar(QToolBar):
    # interface, channel, bitrate, fd, data bitrate, extra (the rest of a
    # detected adapter's configuration -- an IXXAT's unique_hardware_id, a
    # Vector's serial)
    connect_requested = Signal(str, str, int, bool, int, object)
    disconnect_requested = Signal()

    def __init__(self, channels: Channels, ctx: Context) -> None:
        super().__init__("Connection")
        self.setObjectName("connect_bar")  # needed for saveState/restoreState
        self.setMovable(False)
        # A toolbar shows an action with an icon as the icon alone; the word stays.
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        # And the size of a button's, which is the text's (theme.icon_sheet): a
        # toolbar's own size made Record and Replay larger than Connect.
        size = fonts.text_height()
        self.setIconSize(QSize(size, size))
        self.channels = channels
        self.ctx = ctx
        self._loading = False
        self._worker = Worker(self)  # detection talks to drivers; keep it off the GUI thread
        self._detecting = False
        self._detected_for = ""  # the interface the list was last built for
        self._blink_on = False  # the status bar's clock, not one of ours

        self.selector = QComboBox()
        self.selector.setAccessibleName("Channel")
        self.selector.setToolTip("The channel the protocol panes work with")
        self.selector.currentTextChanged.connect(self._on_selected)
        # A sign on the button, for its width; words for a screen reader,
        # which would otherwise say "plus" and nothing about what it does.
        add = QPushButton("+")
        add.setAccessibleName("Add channel")
        add.setToolTip("Add another channel (a second port, or a second adapter)")
        add.setFixedWidth(fonts.width_for(add, "+"))
        add.clicked.connect(self._add_channel)
        remove = QPushButton("-")
        remove.setAccessibleName("Remove channel")
        remove.setToolTip("Remove this channel")
        remove.setFixedWidth(fonts.width_for(remove, "+"))
        remove.clicked.connect(self._remove_channel)

        self.interface = QComboBox()
        self.interface.setAccessibleName("Interface")
        self.interface.addItems(available_interfaces())
        self.interface.currentTextChanged.connect(self._on_interface_changed)
        # Editable: detection covers most adapters, but not every backend can
        # enumerate, and a channel can always be typed in.
        self.channel = ChannelBox()
        self.channel.setAccessibleName("Port")
        self.channel.setEditable(True)
        self.channel.setMinimumWidth(170)
        self.channel.setToolTip(
            "Which of the interface's adapters or ports: pick one, or type it.\n"
            "Opening this looks again."
        )
        self.channel.currentTextChanged.connect(lambda _t: self._save_settings())
        self.channel.expanded.connect(self._on_channel_expanded)
        self.bitrate = QComboBox()
        self.bitrate.setAccessibleName("Bitrate")
        self.bitrate.setToolTip(BITRATE_TIP)
        #: The channel's own rate while it runs at another, to put back.
        self._own_bitrate: int | None = None
        for b in BITRATES:
            self.bitrate.addItem(f"{b // 1000} kbit/s", b)
        self.bitrate.setCurrentIndex(self.bitrate.findData(DEFAULT_BITRATE))
        self.bitrate.currentIndexChanged.connect(lambda _i: self._save_settings())
        self.data_bitrate = QComboBox()
        self.data_bitrate.setAccessibleName("Data bitrate")
        self.data_bitrate.setToolTip(
            "The rate the data phase of an FD frame runs at, once the\n"
            "arbitration phase above has settled who is talking.\n"
            "python-can can only be told this for some adapters; where it\n"
            "cannot, the Event Log says so rather than letting it look set."
        )
        for b in DATA_BITRATES:
            self.data_bitrate.addItem(f"{b // 1000} kbit/s", b)
        self.data_bitrate.setCurrentIndex(self.data_bitrate.findData(DEFAULT_DATA_BITRATE))
        self.data_bitrate.currentIndexChanged.connect(lambda _i: self._save_settings())
        self.fd = QCheckBox("FD")
        self.fd.setToolTip(
            "Open the channel as CAN FD. The adapter and every node on the\n"
            "bus have to agree; a classic controller treats an FD frame as an\n"
            "error."
        )
        self.fd.toggled.connect(self._on_fd_toggled)
        self.button = icons.beside(QPushButton("Connect"), icons.CONNECT)
        self.button.setCheckable(True)
        self.button.toggled.connect(self._on_toggled)
        # Beside Connect, because it belongs to the channel this bar is
        # configuring rather than to any one pane, and because the status
        # bar is at the other end of the window from where a channel is
        # set up.
        self.filter_button = icons.beside(QPushButton(FILTER_LABEL), icons.FILTER)
        self.filter_button.setToolTip(FILTER_TIP)
        self.filter_button.clicked.connect(self._filter)

        self.addWidget(QLabel(" Channel: "))
        self.addWidget(self.selector)
        self.addWidget(add)
        self.addWidget(remove)
        self.addSeparator()
        for label, widget in (
            ("Interface", self.interface),
            # Port, not Channel: that word is the one on the left, pycangui's
            # own CAN 1 and CAN 2, and two boxes in one row both labelled
            # Channel were two different things. This is the adapter's --
            # what python-can calls its channel.
            ("Port", self.channel),
        ):
            self.addWidget(QLabel(f" {label}: "))
            self.addWidget(widget)
        self.addWidget(QLabel(" Bitrate: "))
        self.addWidget(self.bitrate)
        self.addWidget(self.fd)
        # Shown only when FD is asked for: a data rate on a classic channel is
        # a control with nothing to do, and the toolbar is short of room.
        self._data_widgets = (self.addWidget(QLabel(" Data: ")), self.addWidget(self.data_bitrate))
        self._on_fd_toggled(self.fd.isChecked())
        self.addSeparator()
        self.addWidget(self.button)
        self.addWidget(self.filter_button)

        # The arrow that opens what does not fit, which at large text is
        # Connect and all after it. Qt leaves it to the mouse, and unnamed.
        more = self.findChild(QToolButton, "qt_toolbar_ext_button")
        if more is not None:
            more.setFocusPolicy(Qt.TabFocus)
            more.setAccessibleName("More of the connection bar")
            more.setToolTip("Show the controls there is no room for, Connect among them.")

        channels.channel_added.connect(self._refresh_selector)
        channels.channel_removed.connect(self._refresh_selector)
        channels.state_changed.connect(self._on_state_changed)
        self._refresh_selector()
        self.refresh_filter()

    # --- the message filter ---------------------------------------------------------
    def _filter(self) -> None:
        """The same dialog the status bar opens, on the channel selected here."""
        name = self.selector.currentText()
        bus = self.channels.get(name)
        if bus is None:
            return
        rules = message_filter.ask(name, bus.filters, self.parentWidget())
        if rules is None:
            return
        bus.set_filters(rules)
        message_filter.remember(self.ctx, name, rules)
        self.refresh_filter()

    def refresh_filter(self, blink_on: bool | None = None) -> None:
        """Say whether the selected channel is filtered, and blink if it is.

        Driven by the status bar's clock rather than one of its own: two
        things blinking out of step read as two different problems. Called
        without a phase -- on a channel change, or after the dialog -- it
        keeps whichever half of the blink is showing, so answering "is this
        one filtered" does not also jog the blink out of step.
        """
        if blink_on is None:
            blink_on = self._blink_on
        else:
            self._blink_on = blink_on
        bus = self.channels.get(self.selector.currentText())
        filters = bus.filters if bus is not None else []
        if not filters:
            self.filter_button.setText(FILTER_LABEL)
            self.filter_button.setStyleSheet("")
            self.filter_button.setToolTip(FILTER_TIP)
            return
        self.filter_button.setText(FILTERED_LABEL)
        purple = text_colours.colour(text_colours.FILTERED, self.palette()).name()
        colour = purple if blink_on else "palette(button-text)"
        self.filter_button.setStyleSheet(f"color: {colour}; font-weight: bold;")
        self.filter_button.setToolTip(
            f"Message filter on {self.selector.currentText()}: {describe(filters)}.\n"
            "Everything else is dropped before pycangui sees it: not traced,\n"
            "not decoded, not recorded, and not answered.\n\n"
            "Click to change it."
        )

    # --- channels -----------------------------------------------------------------
    def _refresh_selector(self, _name: str = "") -> None:
        self._loading = True
        self.selector.clear()
        self.selector.addItems(self.channels.names())
        if self.channels.active:
            self.selector.setCurrentText(self.channels.active)
        self._loading = False
        self._load_settings()

    def _add_channel(self) -> None:
        suggestion = f"CAN {len(self.channels.names()) + 1}"
        name, ok = QInputDialog.getText(self, "Add channel", "Name:", text=suggestion)
        if ok and name.strip():
            self.channels.add(name.strip())
            self.channels.set_active(name.strip())

    def _remove_channel(self) -> None:
        if len(self.channels.names()) <= 1:
            self.ctx.log("Channels: at least one channel is needed")
            return
        self.channels.remove(self.selector.currentText())

    @Slot(str)
    def _on_selected(self, name: str) -> None:
        if self._loading or not name:
            return
        self.channels.set_active(name)
        self._load_settings()
        self.refresh_filter()  # another channel is another filter

    # --- detection --------------------------------------------------------------------
    @Slot(str)
    def _on_interface_changed(self, _text: str) -> None:
        self._save_settings()
        if self._loading:
            return
        self._detected_for = ""
        # A channel belongs to its interface -- "can0" means nothing to an
        # IXXAT -- so the old one goes, and nothing takes its place until the
        # list is opened. Filling it in advance meant showing invented names
        # as though they had been found: an IXXAT was offered channels 0 to 3
        # whether or not any of them existed.
        interface = self.interface.currentText()
        self._fill_channels([])
        self._set_channel_enabled(interface)

    def _on_channel_expanded(self) -> None:
        """Fill the list as it opens. Nothing else fills it.

        Opening the list is the moment somebody wants to know what is
        attached, so that is where the looking belongs -- not on a button of
        its own, and not in advance, which meant offering invented names as
        though they had been found. It is done once per interface; the list
        stays as it was until the interface changes.
        """
        interface = self.interface.currentText()
        if self._detected_for == interface or self._detecting:
            return
        self._detected_for = interface
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            found = channels_for(interface, timeout=EXPAND_TIMEOUT_S)
        except Exception as exc:  # a driver that objects must not stop the popup
            self._detected_for = ""
            self.ctx.warn(f"Looking for {interface} adapters failed: {exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._merge(found, typed=self._typed_text())

    def detect_channels(self, announce: bool = False, keep_typed: bool = True) -> None:
        """Ask the interface what is attached, off the GUI thread."""
        if self._detecting:
            return
        interface = self.interface.currentText()
        self._detecting = True
        self._detected_for = interface
        typed = self.channel.currentText() if keep_typed else ""
        self._worker.submit(
            lambda: channels_for(interface),
            lambda found, error: self._on_detected(interface, found, error, announce, typed),
        )

    def _typed_text(self) -> str:
        """Text somebody entered, as opposed to an item they picked."""
        current = self.channel.currentText().strip()
        return current if current and self.channel.findText(current) < 0 else ""

    def _merge(self, found, typed: str) -> None:
        entries = list(found or [])
        # Keeping what was typed means detection cannot discard a channel the
        # backend was unable to enumerate but which works perfectly well.
        if typed and typed not in {entry.text for entry in entries}:
            entries.insert(0, Channel(config={"channel": typed}, label=typed))
        self._fill_channels(entries, select=typed)

    def _on_detected(
        self, interface: str, found, error: str | None, announce: bool, typed: str
    ) -> None:
        self._detecting = False
        if error is not None:
            self._detected_for = ""  # let opening the list try again
            self.ctx.warn(f"Looking for {interface} adapters failed: {error}")
            return
        # Whatever was typed into the box while detection was out also counts:
        # it runs in the background, and someone who started typing a channel
        # must not have it wiped when the answer arrives. Text that matches an
        # item is a selection, not typing -- often one pycangui suggested
        # itself -- and detection is free to replace it.
        self._merge(found, typed=typed or self._typed_text())
        if not found and announce:
            self.ctx.log(
                f"Detect: {interface} reported no adapters. Either none is attached, "
                "its driver is not installed, or this backend cannot enumerate -- "
                "type the channel in and connect anyway."
            )
        elif announce:
            self.ctx.log(f"Detect: {interface} reported {len(found)} channel(s)")

    def _set_channel_enabled(self, interface: str) -> None:
        """Blank and disable the box for a backend that has no channel.

        Nothing in python-can needs this today -- every backend takes a
        channel, most with a default -- but a box you can type into whose
        value is discarded is worse than one that says it is not used.
        """
        usable = takes_a_channel(interface)
        self.channel.setEnabled(usable and not self.button.isChecked())
        if not usable:
            was_loading, self._loading = self._loading, True
            self.channel.clear()
            self.channel.setCurrentText("")
            self._loading = was_loading
        self.channel.setToolTip(
            "Pick a detected adapter, or type a channel"
            if usable
            else f"{interface} does not use a channel"
        )
        # Greyed rather than left to be set and ignored: a multicast group
        # carries frames between programs, and there is no wire to time.
        wire = has_bitrate(interface)
        for box in (self.bitrate, self.data_bitrate):
            box.setEnabled(wire and not self.button.isChecked())
        self.bitrate.setToolTip(BITRATE_TIP if wire else NO_BITRATE_TIP.format(interface=interface))

    def _fill_channels(self, entries, select: str = "") -> None:
        """Put entries in the channel box and select one by its channel.

        Duplicates are judged by the *label*, not by the channel: two IXXAT
        dongles both offer channel 0, and collapsing those would throw away
        the second adapter -- which is the whole thing this is here to fix.

        ``select`` is a channel rather than a label, because the caller knows
        what it wants to be on, not how this list happens to describe it --
        "vcan0" and "vcan0  (Demo device)" are the same channel.
        """
        was_loading = self._loading
        self._loading = True
        self.channel.clear()
        seen = set()
        for entry in entries:
            if entry.label in seen:
                continue
            seen.add(entry.label)
            self.channel.addItem(entry.label, entry.config)
        chosen = next((e.label for e in entries if select and e.text == select), "")
        self.channel.setCurrentText(chosen or select or (entries[0].label if entries else ""))
        self._loading = was_loading

    def current_extra(self) -> dict:
        """The configuration of the selected adapter, beyond its channel name.

        Empty when the channel was typed rather than detected: there is then
        nothing to say about which device is meant, and the backend picks.
        """
        index = self.channel.findText(self.channel.currentText())
        if index < 0:
            return {}
        config = self.channel.itemData(index) or {}
        return {key: value for key, value in config.items() if key != "channel"}

    def current_channel(self) -> str:
        """The channel itself, as the backend names it."""
        index = self.channel.findText(self.channel.currentText())
        if index >= 0 and (config := self.channel.itemData(index)):
            return str(config.get("channel", self.channel.currentText()))
        return self.channel.currentText().strip()

    def shutdown(self) -> None:
        self._worker.stop()

    # --- per-channel settings ---------------------------------------------------------
    def _save_settings(self) -> None:
        if self._loading or not self.selector.currentText():
            return
        self.ctx.settings.set(
            f"channels.{self.selector.currentText()}",
            {
                "interface": self.interface.currentText(),
                "channel": self.current_channel(),
                # Saved as well as the channel, so reconnecting picks the same
                # adapter rather than whichever the driver enumerates first.
                "extra": self.current_extra(),
                "bitrate": self.bitrate.currentData(),
                "fd": self.fd.isChecked(),
                "data_bitrate": self.data_bitrate.currentData(),
            },
        )

    def _load_settings(self) -> None:
        name = self.selector.currentText()
        if not name:
            return
        saved = self.ctx.settings.get(f"channels.{name}", {})
        self._own_bitrate = None  # another channel's own rate is in its settings
        self._loading = True
        self.interface.setCurrentText(saved.get("interface", "virtual"))
        channel = saved.get("channel", "vcan0")
        interface = saved.get("interface", "virtual")
        # Only what was last used. What else is available is a question for
        # the drop-down, which answers it by looking when it is opened.
        remembered = Channel(config={"channel": channel, **saved.get("extra", {})}, label=channel)
        self._fill_channels([remembered] if channel else [], select=channel)
        self._set_channel_enabled(interface)
        index = self.bitrate.findData(saved.get("bitrate", DEFAULT_BITRATE))
        if index < 0:
            index = self.bitrate.findData(DEFAULT_BITRATE)
        self.bitrate.setCurrentIndex(index)
        data = self.data_bitrate.findData(saved.get("data_bitrate", DEFAULT_DATA_BITRATE))
        if data >= 0:
            self.data_bitrate.setCurrentIndex(data)
        self.fd.setChecked(bool(saved.get("fd", False)))
        self._on_fd_toggled(self.fd.isChecked())
        self._loading = False
        bus = self.channels.get(name)
        self.set_connected(bool(bus and bus.is_connected))

    # --- connecting -------------------------------------------------------------------
    @Slot(bool)
    def _on_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        if checked:
            self._save_settings()
            self.connect_requested.emit(
                self.interface.currentText(),
                self.current_channel(),
                self.bitrate.currentData(),
                self.fd.isChecked(),
                self.data_bitrate.currentData() if self.fd.isChecked() else 0,
                self.current_extra(),
            )
        else:
            self.disconnect_requested.emit()

    @Slot(bool)
    def _on_fd_toggled(self, on: bool) -> None:
        for action in self._data_widgets:
            action.setVisible(on)
        if not self._loading:
            self._save_settings()

    @Slot(str, bool)
    def _on_state_changed(self, name: str, connected: bool) -> None:
        if name == self.selector.currentText():
            self.set_connected(connected)

    def _show_running_rate(self, connected: bool) -> None:
        """The rate the channel is running at, while that is not its own.

        After a UDS baud rate change the channel runs at the ECUs' new rate
        for this connection only. The box saying the configured one, greyed
        while connected, read as the rate in use, which it was not. So it
        shows the running rate, says so, and goes back on disconnect.
        Called with saving held off, so the running rate is never saved.
        """
        bus = self.channels.get(self.selector.currentText())
        running = bus.bitrate if connected and bus is not None and bus.is_connected else None
        own = self._own_bitrate if self._own_bitrate is not None else self.bitrate.currentData()
        if running is None or running == own:
            if self._own_bitrate is not None:
                self.bitrate.setCurrentIndex(self.bitrate.findData(self._own_bitrate))
                self._own_bitrate = None
            self.bitrate.setToolTip(BITRATE_TIP)
            return
        self._own_bitrate = own
        if self.bitrate.findData(running) < 0:
            self.bitrate.addItem(f"{running // 1000} kbit/s", running)
        self.bitrate.setCurrentIndex(self.bitrate.findData(running))
        self.bitrate.setToolTip(
            f"Running at {running // 1000} kbit/s, which the ECUs were moved to. The\n"
            f"channel's own rate is {own // 1000} kbit/s, and the next connect is at that."
        )

    def set_connected(self, connected: bool) -> None:
        # Block our own handler so syncing the button does not re-trigger it
        was_loading = self._loading
        self._loading = True
        self.button.setChecked(connected)
        self.button.setText("Disconnect" if connected else "Connect")
        icons.beside(self.button, icons.DISCONNECT if connected else icons.CONNECT)
        self._show_running_rate(connected)
        for w in (self.interface, self.channel, self.bitrate, self.fd, self.data_bitrate):
            w.setEnabled(not connected)
        if not connected:
            self._set_channel_enabled(self.interface.currentText())
        self._loading = was_loading
