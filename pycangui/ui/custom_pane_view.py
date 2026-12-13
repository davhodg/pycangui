# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A custom pane on screen: a named group of objects, laid out as a form.

The pane is thin on purpose. It builds a widget per field, points every one
of them at whatever source the pane is bound to, and gets out of the way --
the refusing, the scaling and the read-modify-write all belong to the widgets,
and where the values come from belongs to the source. What is left here is
the layout, the source selector, Read all and Write all.

**Changes are held until Write all.** Typed, chosen from a dropdown, ticked
or edited in a map, a change is tinted and stays on screen -- safe from
polling -- until Write all sends every one of them, or Read all throws them
away and reads again. Enter still writes a typed box on its own. Nothing
held is lost without a question: Read all, choosing another source and
closing all ask first.

Which source is the one thing on screen that a pane does not carry in its
file. A custom pane is a statement about a *product*, and which controller you are
pointing it at this afternoon is not. So the file names a node as a default
and the selector at the top overrides it, including with a file -- the same
pane over a DCF is how you build a configuration at a desk.
"""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pycangui.core.context import Context
from pycangui.custom_panes import model
from pycangui.custom_panes.model import CANOPEN, UDS, XCP, CustomPane, Field, key_text
from pycangui.custom_panes.polling import DEFAULT_HZ, MAX_HZ, MIN_HZ, Poller, rate_text
from pycangui.custom_panes.source import FileSource, Key, NodeSource, Source
from pycangui.custom_panes.uds_source import UdsSource
from pycangui.custom_panes.xcp_source import XcpSource
from pycangui.ui import field_widgets, folders, fonts, icons, messages, text_colours
from pycangui.ui.dialog import Dialog
from pycangui.ui.persist import remember

#: How many unanswered reads of one object to keep track of. Past this,
#: the oldest are ones whose answers are never coming.
MAX_WAITING = 8

#: Offered in the source selector, above whatever nodes are on the bus.
FILE_ENTRY = "Open a DCF or EDS..."
#: In the selector of a pane for a protocol with no source here yet.
NO_SOURCE = "Nothing to read from yet"
#: What the selector holds for the XCP pane's slave. Not a string, which is
#: what a file's path is.
XCP_ENTRY = ("xcp",)
UDS_ENTRY = ("uds",)

READ_TIP = (
    "Read every object on this pane again. Changes not yet written are\n"
    "thrown away -- after asking, if there are any."
)
WRITE_TIP = (
    "Write every change on this pane that has not been written: the tinted\n"
    "values, typed, chosen, ticked or edited in a map. Each is checked\n"
    "against its limits first, as Enter checks one."
)
EDIT_TIP = (
    "Add objects to this pane, and change their labels, their order and\n"
    "how each one is shown. Objects can also be picked in the CANopen\n"
    "pane's object dictionary, with Add to pane."
)
SOURCE_TIP = (
    "Where the values come from and go to: a node on the bus, or a DCF or\n"
    "EDS file. The same pane over a file is how a configuration is built\n"
    "at a desk and taken to the machine."
)
POLL_TIP = (
    "Read every object on this pane over and over, so the values follow\n"
    "the controller. The figure beside the box is the rate actually being\n"
    "achieved, which for SDO reads is often well below the one asked for.\n"
    "Numeric values go to Signals and Plot while this is on, so a polled\n"
    "object plots and exports like any other signal."
)
RATE_TIP = (
    "How often to read the whole pane, at most. A round only starts when\n"
    "the last one has finished, so asking for more than the bus can do gets\n"
    "you as fast as it can rather than a backlog of stale values."
)
SAVE_TIP = (
    "Write the edited values into the file, as a DCF. The rest of the file\n"
    "-- its comments included -- is kept exactly as it was."
)
SAVE_EDS_TIP = (
    "An EDS is saved under a new name, as a DCF, so the EDS itself keeps\n"
    "the defaults it came with."
)
SAVE_AS_TIP = "Write the edited values to a new DCF, and carry on editing that one."
UNSAVED = "Unsaved changes"
#: What a pane can be for, in the editor. UDS is not offered until there is a
#: source for it.
PROTOCOL_CHOICES = (("CANopen", CANOPEN), ("XCP or CCP", XCP), ("UDS", UDS))
PROTOCOL_TIP = (
    "What the pane reads from: CANopen nodes and DCF or EDS files, the slave\n"
    "the XCP pane is connected to by its A2L's names, or the ECU the UDS pane\n"
    "has open by its data identifiers."
)


class CustomPaneView(QWidget):
    """One pane, bound to one source at a time."""

    #: The pane was edited here and should be written back.
    changed = Signal()

    def __init__(
        self,
        name: str,
        pane: CustomPane,
        manager,
        ctx: Context,
        signals=None,
        now=None,
        xcp=None,
        open_table=None,
        uds=None,
    ) -> None:
        super().__init__()
        self.name = name
        self.pane = pane
        self.manager = manager
        #: The XCP manager, for a pane over the slave the XCP pane talks to.
        self.xcp = xcp
        #: name -> opens that curve or map in the XCP pane's table window.
        self._open_table = open_table
        #: The UDS manager, for a pane over the ECU the UDS pane has open.
        self.uds = uds
        self.ctx = ctx
        #: Where polled values go, so that one plots and exports like any other
        #: signal rather than being a number that only exists on this form.
        self.signals = signals
        self._now = now or time.monotonic
        self.source: Source | None = None
        self._widgets: list[field_widgets.FieldWidget] = []
        #: Per object, oldest first: True where polling asked for the read
        #: and False where a person did. See ``_request``.
        self._asked: dict[Key, list[bool]] = {}
        self.poller = Poller(self)
        self.poller.asked.connect(self._on_poll_read)
        # rate is connected once the label it writes to exists, below.

        self.heading = QLabel()
        self.heading.setStyleSheet("font-weight: bold")
        self.note = QLabel()
        self.note.setWordWrap(True)

        self.sources = QComboBox()
        self.sources.setToolTip(SOURCE_TIP)
        self.sources.setAccessibleName("Values from")
        self.sources.activated.connect(self._on_source_chosen)

        read_all = icons.beside(QPushButton("Read all"), icons.READ)
        read_all.setToolTip(READ_TIP)
        read_all.clicked.connect(self.read_all)
        self.write_all_button = icons.beside(QPushButton("Write all"), icons.WRITE)
        self.write_all_button.setToolTip(WRITE_TIP)
        self.write_all_button.clicked.connect(self.write_all)
        edit = icons.beside(QPushButton("Edit..."), icons.EDIT)
        edit.setToolTip(EDIT_TIP)
        edit.clicked.connect(self._edit)

        self.poll = QCheckBox("Poll")
        self.poll.setToolTip(POLL_TIP)
        self.poll.toggled.connect(self._on_poll_toggled)
        self.poll_hz = QDoubleSpinBox()
        self.poll_hz.setRange(MIN_HZ, MAX_HZ)
        self.poll_hz.setDecimals(2)
        self.poll_hz.setSingleStep(0.5)
        self.poll_hz.setSuffix(" Hz")
        self.poll_hz.setToolTip(RATE_TIP)
        self.poll_hz.setAccessibleName("Poll rate")
        remember(self.ctx, f"pane.{self.name}.poll_hz", self.poll_hz, DEFAULT_HZ)
        self.poll_hz.valueChanged.connect(self.poller.set_rate)
        self.poller.set_rate(self.poll_hz.value())
        #: The rate actually being managed. Shown rather than the requested
        #: one, because a value read at 12 Hz that looks like it was read at
        #: 100 is the sort of thing people build conclusions on.
        self.poll_rate = QLabel("")
        self.poll_rate.setToolTip("The rate this pane is actually being read at.")
        self.poller.rate.connect(self._on_rate)
        # Held back while pycangui's own traffic is paused, and stopped for
        # good by Stop all.
        self.poller.set_paused(ctx.pause.paused)
        ctx.pause.changed.connect(self.poller.set_paused)
        ctx.pause.stop_all_requested.connect(self.stop_polling)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Values from:"))
        bar.addWidget(self.sources, 1)
        bar.addWidget(read_all)
        bar.addWidget(self.write_all_button)
        bar.addWidget(self.poll)
        bar.addWidget(self.poll_hz)
        bar.addWidget(self.poll_rate)
        bar.addWidget(edit)

        # Only for a file: a node has nothing to save, because every write
        # has already gone to it.
        self.save_button = icons.beside(QPushButton("Save"), icons.SAVE)
        self.save_button.clicked.connect(self.save)
        self.save_as_button = icons.beside(QPushButton("Save as..."), icons.SAVE_AS)
        self.save_as_button.setToolTip(SAVE_AS_TIP)
        self.save_as_button.clicked.connect(self.save_as)
        self.unsaved_note = QLabel(UNSAVED)
        text_colours.write(self.unsaved_note, text_colours.WARNING, italic=True)
        self.file_bar = QWidget()
        file_row = QHBoxLayout(self.file_bar)
        file_row.setContentsMargins(0, 0, 0, 0)
        file_row.addWidget(self.save_button)
        file_row.addWidget(self.save_as_button)
        file_row.addWidget(self.unsaved_note)
        file_row.addStretch()

        self.form_holder = QWidget()
        self.form = QFormLayout(self.form_holder)
        self.form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(self.note)
        layout.addLayout(bar)
        layout.addWidget(self.file_bar)
        layout.addWidget(self.form_holder)
        layout.addStretch()

        self.rebuild()
        self._apply_file_controls()
        if manager is not None:
            # A bound method, not a lambda: the manager outlives this pane,
            # and Qt drops a bound method of a widget when the widget is
            # destroyed while it keeps a lambda alive to reach for widgets
            # that have gone.
            manager.node_seen.connect(self._on_node_seen)
        if self.pane.protocol != CANOPEN:
            # There is one slave or ECU to read from, so the pane is bound to it
            # from the start rather than waiting to be told.
            self.bind(self._source_for(self.pane.protocol))

    # --- the form ------------------------------------------------------------------
    def rebuild(self) -> None:
        """Build a widget per field, and say what is wrong where anything is."""
        self.heading.setText(self.pane.title or self.name)
        problems = model.problems(self.pane)
        self.note.setText("\n".join([self.pane.description, *problems]).strip())
        self.note.setVisible(bool(self.note.text()))
        text_colours.write(self.note, text_colours.ERROR if problems else "")

        while self.form.count():
            item = self.form.takeAt(0)
            if (widget := item.widget()) is not None:
                widget.deleteLater()
        self._widgets.clear()

        for item in self.pane.fields:
            display = self.source.display(item.key) if self.source else None
            widget = field_widgets.build(item, display or _no_display())
            widget.read_requested.connect(self._on_read_requested)
            widget.write_requested.connect(self._on_write_requested)
            widget.message.connect(self.ctx.warn)
            widget.pending_changed.connect(self._show_unsent)
            if isinstance(widget, field_widgets.TableWidget):
                widget.open_requested.connect(self._on_open_table)
            self.form.addRow(QLabel(widget.label_text() + ":"), widget)
            self._widgets.append(widget)
        self._apply_writable()
        self._show_unsent()
        # A table is read whole by its window, not a value at a time here.
        self.poller.set_objects(f.key for f in self.pane.fields if f.kind != "table")
        self._fill_sources()

    def refresh(self) -> None:
        for widget in self._widgets:
            widget.refresh()

    # --- read all, write all -------------------------------------------------------------
    @property
    def unsent(self) -> int:
        """How many fields hold a change that has not been written."""
        return sum(1 for widget in self._widgets if widget.pending)

    def _show_unsent(self) -> None:
        count = self.unsent
        self.write_all_button.setText(f"Write all ({count})" if count else "Write all")
        self.write_all_button.setEnabled(bool(count))

    def read_all(self) -> bool:
        """Read every object again, throwing away what has not been written.

        Asks first when there is anything to throw away. False if it was not
        read -- somebody kept the changes.
        """
        if count := self.unsent:
            answer = messages.question(
                self,
                "Throw away the changes not written?",
                f"{count} value(s) on {self.pane.title or self.name} have been changed and "
                "not written. Reading again throws them away.",
                messages.Button.Discard | messages.Button.Cancel,
                messages.Button.Cancel,
            )
            if answer != messages.Button.Discard:
                return False
            self.discard_all()
        self.refresh()
        return True

    def write_all(self) -> None:
        """Write every change held on this pane, each checked as Enter checks it."""
        if self.source is None:
            self.ctx.warn(f"{self.pane.title or self.name}: no node or file selected")
            return
        for widget in self._widgets:
            widget.write_pending()

    def discard_all(self) -> None:
        for widget in self._widgets:
            widget.discard()

    # --- where the values come from ----------------------------------------------------
    def _on_node_seen(self, _node_id: int, _state: str) -> None:
        self._fill_sources()

    def _fill_sources(self) -> None:
        """The nodes on the bus, plus a way to open a file."""
        current = self._key_of(self.source)
        if current is None:
            current = self.sources.currentData()
        self.sources.blockSignals(True)
        self.sources.clear()
        if self.pane.protocol != CANOPEN:
            # Only the sources of the pane's own protocol are offered.
            if self.pane.protocol == XCP and self.xcp is not None:
                label = self.source.label if isinstance(self.source, XcpSource) else "XCP slave"
                self.sources.addItem(label, XCP_ENTRY)
            elif self.pane.protocol == UDS and self.uds is not None:
                self.sources.addItem("UDS ECU", UDS_ENTRY)
            else:
                self.sources.addItem(NO_SOURCE, None)
            self.sources.blockSignals(False)
            return
        nodes = sorted(self.manager.nodes()) if hasattr(self.manager, "nodes") else []
        if self.pane.node is not None and self.pane.node not in nodes:
            nodes = sorted({*nodes, self.pane.node})
        for node_id in nodes:
            self.sources.addItem(f"Node {node_id}", node_id)
        if isinstance(self.source, FileSource):
            self.sources.addItem(self.source.label, str(self.source.path))
        self.sources.addItem(FILE_ENTRY, FILE_ENTRY)
        at = self.sources.findData(current if current is not None else self.pane.node)
        self.sources.setCurrentIndex(max(at, 0))
        self.sources.blockSignals(False)

    @staticmethod
    def _key_of(source: Source | None) -> int | str | tuple | None:
        """What the selector calls a source: a node id, a file's path, the slave."""
        if isinstance(source, XcpSource):
            return XCP_ENTRY
        if isinstance(source, UdsSource):
            return UDS_ENTRY
        if isinstance(source, NodeSource):
            return source.node_id
        if isinstance(source, FileSource):
            return str(source.path)
        return None

    def _on_source_chosen(self, _at: int) -> None:
        chosen = self.sources.currentData()
        if chosen != FILE_ENTRY and chosen == self._key_of(self.source):
            return  # the one already bound; opening it again would lose its edits
        if not self.may_discard():
            self._fill_sources()  # put the selector back on the file being kept
            return
        if chosen == FILE_ENTRY:
            self._choose_file()
            return
        if chosen in (XCP_ENTRY, UDS_ENTRY):
            self.bind(self._source_for(self.pane.protocol))
        elif isinstance(chosen, int):
            self.bind(NodeSource(self.manager, chosen))
        elif isinstance(chosen, str):
            self.bind(FileSource(chosen, hooks=getattr(self.manager, "_hooks", None)))

    def _choose_file(self) -> None:
        path = folders.open_file(
            self,
            self.ctx,
            folders.EDS,
            "Values from a file",
            "Device configuration (*.dcf *.eds);;All files (*)",
            self.ctx.eds_dir,
        )
        if not path:
            self._fill_sources()  # put the selector back on whatever it was
            return
        self.bind(FileSource(path, hooks=getattr(self.manager, "_hooks", None)))

    def bind(self, source: Source | None) -> None:
        """Point this pane at a node, a file, or nothing at all."""
        if self.source is not None:
            try:
                self.source.value.disconnect(self._on_value)
            except (RuntimeError, TypeError):
                pass  # never connected, or already gone
            if isinstance(self.source, FileSource):
                try:
                    self.source.modified.disconnect(self._apply_file_controls)
                except (RuntimeError, TypeError):
                    pass
            if isinstance(self.source, XcpSource | UdsSource):
                try:
                    self.source.changed.disconnect(self._on_source_changed)
                except (RuntimeError, TypeError):
                    pass
        self.source = source
        # Reads still out with the old source answer to it, not here: left
        # waiting, they would take the new source's first answers for theirs.
        self._asked.clear()
        if source is not None:
            source.value.connect(self._on_value)
        if isinstance(source, FileSource):
            source.modified.connect(self._apply_file_controls)
        if isinstance(source, XcpSource | UdsSource):
            # Another A2L, connected or opened again: the names, units and
            # limits the fields show may all have changed, and the label too.
            source.changed.connect(self._on_source_changed)
        # The display comes from the source, so the labels and the units may
        # be different ones now: rebuilt rather than patched.
        self.rebuild()
        self._apply_file_controls()
        if source is not None:
            self.refresh()

    def _on_open_table(self, key: Key) -> None:
        if self._open_table is None:
            self.ctx.warn(f"{self.pane.title or self.name}: no XCP pane to open {key} in")
            return
        self._open_table(str(key))

    def _on_source_changed(self) -> None:
        self.rebuild()
        if self.source is not None:
            self.refresh()

    # --- saving a file ---------------------------------------------------------------
    @property
    def unsaved(self) -> bool:
        return isinstance(self.source, FileSource) and self.source.unsaved

    def _apply_file_controls(self, *_args) -> None:
        is_file = isinstance(self.source, FileSource)
        self.file_bar.setVisible(is_file)
        if not is_file:
            return
        self.save_button.setEnabled(self.source.unsaved)
        self.save_button.setToolTip(SAVE_EDS_TIP if self.source.needs_new_name else SAVE_TIP)
        self.unsaved_note.setVisible(self.source.unsaved)

    def save(self) -> bool:
        """Write the edits to the file. False if they were not written."""
        if not isinstance(self.source, FileSource):
            return True
        if self.source.needs_new_name:
            return self.save_as()
        return self._save_to(None)

    def save_as(self) -> bool:
        if not isinstance(self.source, FileSource):
            return True
        path = folders.save_file(
            self,
            self.ctx,
            folders.EDS,
            "Save configuration as",
            "Device configuration (*.dcf);;All files (*)",
            self.ctx.eds_dir,
            suggested=self.source.path.stem + ".dcf",
        )
        return bool(path) and self._save_to(path)

    def _save_to(self, path: str | None) -> bool:
        try:
            written = self.source.save(path)
        except OSError as exc:
            messages.warning(self, "The configuration was not saved", str(exc))
            return False
        self.ctx.log(f"{self.pane.title or self.name}: saved {written}")
        self._fill_sources()  # saved as another file, the selector names that one
        return True

    def may_discard(self) -> bool:
        """Whether the pane's changes can go: written or saved, thrown away, or none.

        Two sorts: values changed on the form and not written, and values
        written into a file and not saved. False is Cancel -- whatever was
        about to replace them should not.
        """
        if count := self.unsent:
            answer = messages.question(
                self,
                "Write the changes?",
                f"{count} value(s) on {self.pane.title or self.name} have been changed and "
                "not written. Discard throws them away.",
                messages.Button.Save | messages.Button.Discard | messages.Button.Cancel,
                messages.Button.Save,
            )
            if answer == messages.Button.Cancel:
                return False
            if answer == messages.Button.Save:
                self.write_all()
            else:
                self.discard_all()
        if not self.unsaved:
            return True
        answer = messages.question(
            self,
            f"Save the changes to {self.source.label}?",
            f"Values edited on {self.pane.title or self.name} have not been written to the "
            "file. Discard throws them away.",
            messages.Button.Save | messages.Button.Discard | messages.Button.Cancel,
            messages.Button.Save,
        )
        if answer == messages.Button.Save:
            return self.save()
        return answer == messages.Button.Discard

    def _apply_writable(self) -> None:
        writable = bool(self.source is not None and self.source.writable)
        for widget in self._widgets:
            widget.set_writable(writable)
        self._apply_live()

    def _apply_live(self) -> None:
        """A file does not change under you, so polling one is not offered."""
        live = bool(self.source is not None and getattr(self.source, "live", False))
        for widget in (self.poll, self.poll_hz):
            widget.setEnabled(live)
        if not live and self.poller.running:
            self.poll.setChecked(False)
        self.poll.setToolTip(
            POLL_TIP if live else "Only a node changes while you watch it; a file does not."
        )

    # --- polling ------------------------------------------------------------------------
    def _on_poll_toggled(self, on: bool) -> None:
        if on and self.source is None:
            self.ctx.warn(f"{self.pane.title or self.name}: no node or file selected")
            self.poll.setChecked(False)
            return
        self.poller.start(self.poll_hz.value()) if on else self.poller.stop()

    def _on_rate(self, requested: float, achieved: float) -> None:
        self.poll_rate.setText(
            rate_text(requested, achieved, self.poller.running, self.poller.paused)
        )

    def stop_polling(self) -> None:
        """Stop all: the tick comes off, and polling waits to be asked again."""
        self.poll.setChecked(False)

    # --- and back again ------------------------------------------------------------------
    def _on_poll_read(self, key: Key) -> None:
        self._request(key, polling=True)

    def _on_read_requested(self, key: Key) -> None:
        self._request(key, polling=False)

    def _request(self, key: Key, polling: bool) -> None:
        """Ask the source for a value, and remember who wanted it.

        Who wanted it is the whole point. A source answers in the order it
        was asked, so the oldest waiting request for an object is the one this
        answer belongs to -- and a round of polling must be finished by *its
        own* answers, not by one that happened to arrive while it was waiting.
        """
        if self.source is None:
            self.ctx.warn(f"{self.pane.title or self.name}: no node or file selected")
            return
        waiting = self._asked.setdefault(key, [])
        waiting.append(polling)
        # A source that answers some reads and not others would otherwise grow
        # this list for as long as the polling runs. The oldest are the ones
        # whose answers are never coming.
        del waiting[:-MAX_WAITING]
        self.source.request(key)

    def _on_write_requested(self, key: Key, raw: Any) -> None:
        if self.source is None:
            self.ctx.warn(f"{self.pane.title or self.name}: no node or file selected")
            return
        self.source.write(key, raw)

    def _on_value(self, key: Key, raw: Any, error: Any) -> None:
        # Handed to every widget rather than routed: a map wants many
        # sub-indices of one object, and only it knows which.
        for widget in self._widgets:
            widget.set_value(key, raw, error)
        # Only if this answer is one polling asked for. Reading a pane by
        # hand while it polls used to finish whichever round was in flight,
        # and the rate then read faster than the bus was really managing --
        # which is the one thing the rate is there not to do.
        waiting = self._asked.get(key)
        if waiting and waiting.pop(0):
            self.poller.answered(key)
        if not error:
            self._to_signals(key, raw)

    def _to_signals(self, key: Key, raw: Any) -> None:
        """A polled number is a signal, so it plots and exports like one.

        Only while polling: a value read once by hand is a reading, and putting
        it in the plot as a series of one point would fill the signal list with
        things nobody is watching.
        """
        if self.signals is None or not self.poller.running:
            return
        if not isinstance(raw, int | float) or isinstance(raw, bool):
            return  # a string or a block of bytes is not a trace
        widget = next((w for w in self._widgets if w.field.key == key), None)
        if widget is None:
            return
        display = widget.display
        value = display.physical(raw) if display.scaled else raw
        group = self.source.label if self.source is not None else self.name
        self.signals.push(group, widget.label_text(), self._now(), float(value), display.unit)
        self.signals.updated.emit()

    # --- changing the pane itself ----------------------------------------------------------
    def _edit(self) -> None:
        dialog = CustomPaneEditor(self, self.pane, self.source, self._source_for)
        if dialog.exec() != QDialog.Accepted:
            return
        before = self.pane.protocol
        self.pane = dialog.result_pane()
        model.save(self.name, self.pane)
        if self.pane.protocol != before:
            # A source of the old protocol is no use to it: bound to the new
            # one's where there is one to bind to, which rebuilds it too.
            self.bind(self._source_for(self.pane.protocol))
        else:
            self.rebuild()
            if self.source is not None:
                self.refresh()
        self.changed.emit()

    def _source_for(self, protocol: str) -> Source | None:
        """Something to pick objects from for a pane of this protocol."""
        if self.source is not None and getattr(self.source, "protocol", CANOPEN) == protocol:
            return self.source
        if protocol == XCP and self.xcp is not None:
            return XcpSource(self.xcp)
        if protocol == UDS and self.uds is not None:
            return UdsSource(self.uds)
        return None

    def add_field(self, item: Field) -> None:
        """Put another object on this pane, from wherever it was picked."""
        self.pane = self.pane.with_field(item)
        model.save(self.name, self.pane)
        self.rebuild()
        if self.source is not None:
            self.refresh()
        self.changed.emit()


def _no_display():
    from pycangui.canopen.display import Display

    return Display()


class CustomPaneEditor(Dialog):
    """The objects on a pane, what they are called, and how each is shown.

    Objects are usually picked in the CANopen pane's object dictionary, which
    is where they can be searched for and where their names already are. Add
    is here as well because that route needs a node on the bus with an EDS
    loaded, and the two cases it does not cover are ordinary ones: building a
    pane at a desk against a DCF, and adding an object whose index you
    already have in front of you.
    """

    COLUMNS = ("Object", "Label", "Shown as")

    def __init__(
        self, parent: QWidget | None, pane: CustomPane, source=None, source_for=None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit pane")
        self.resize(560, 460)
        self.source = source
        #: protocol -> something to pick from, for a pane changed to another.
        self._source_for = source_for
        self._fields = list(pane.fields)
        self._protocol = pane.protocol

        self.protocol = QComboBox()
        for label, value in PROTOCOL_CHOICES:
            self.protocol.addItem(label, value)
        if self.protocol.findData(pane.protocol) < 0:
            self.protocol.addItem(pane.protocol, pane.protocol)  # as the file says
        self.protocol.setCurrentIndex(self.protocol.findData(pane.protocol))
        self.protocol.currentIndexChanged.connect(self._on_protocol)

        self.title = QLineEdit(pane.title)
        self.description = QLineEdit(pane.description)
        self.node = QLineEdit("" if pane.node is None else str(pane.node))
        self.node.setToolTip(
            "The node this pane usually opens against. Only a default -- the\n"
            "selector on the pane itself decides where the values come from."
        )

        details = QFormLayout()
        details.addRow("Title:", self.title)
        details.addRow("Note:", self.description)
        details.addRow("Values from:", self.protocol)
        details.addRow("Usual node:", self.node)

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setTabKeyNavigation(False)  # Tab leaves it; the arrows move in it
        self.table.setAccessibleName("Objects on the pane")
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)

        add = icons.beside(QPushButton("Add..."), icons.ADD)
        add.setToolTip(
            "Add objects to this pane. Pick them from whatever it is bound\n"
            "to -- a node's dictionary or an EDS -- or type an index."
        )
        add.clicked.connect(self._add)
        up = icons.beside(QPushButton("Move up"), icons.UP)
        up.clicked.connect(lambda: self._move(-1))
        down = icons.beside(QPushButton("Move down"), icons.DOWN)
        down.clicked.connect(lambda: self._move(1))
        remove = icons.beside(QPushButton("Remove"), icons.REMOVE)
        remove.clicked.connect(self._remove)
        buttons = QHBoxLayout()
        for button in (add, up, down, remove):
            buttons.addWidget(button)
        buttons.addStretch()

        closer = icons.on_buttons(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel))
        closer.accepted.connect(self._accept)
        closer.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(details)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        note = QLabel(
            "Anything this dialog does not cover -- named bits, map axes -- "
            "is in the pane's file, which is JSON and meant to be edited."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addWidget(closer)
        self._fill()

    def _on_protocol(self, _at: int) -> None:
        self._protocol = self.protocol.currentData()
        self._apply_protocol()

    def _apply_protocol(self) -> None:
        # Fields are addressed the way their pane's protocol addresses things,
        # so it is chosen before there are any, and fixed once there are.
        empty = not self._fields
        self.protocol.setEnabled(empty)
        self.protocol.setToolTip(
            PROTOCOL_TIP if empty else PROTOCOL_TIP + "\nRemove the objects to change it."
        )
        self.node.setEnabled(self._protocol == CANOPEN)

    def _fill(self) -> None:
        self._apply_protocol()
        self.table.setRowCount(len(self._fields))
        last = self.table
        last = self.table
        for row, item in enumerate(self._fields):
            where = QTableWidgetItem(key_text(item.key))
            where.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.table.setItem(row, 0, where)
            self.table.setItem(row, 1, QTableWidgetItem(item.label))
            kinds = QComboBox()
            kinds.addItems(model.KINDS)
            kinds.setCurrentText(item.kind)
            kinds.setAccessibleName(f"{item.label or key_text(item.key)}: shown as")
            self.table.setCellWidget(row, 2, kinds)
            QWidget.setTabOrder(last, kinds)
            last = kinds
            QWidget.setTabOrder(last, kinds)
            last = kinds
        self.table.resizeRowsToContents()

    def _add(self) -> None:
        source = self.source
        if source is None or getattr(source, "protocol", CANOPEN) != self._protocol:
            source = self._source_for(self._protocol) if self._source_for else None
        chosen = AddObjects(self, source, self._protocol).chosen_fields()
        if not chosen:
            return
        self._collect()
        self._fields.extend(chosen)
        self._fill()
        self.table.setCurrentCell(len(self._fields) - 1, 1)

    def _current(self) -> int:
        return self.table.currentRow()

    def _move(self, by: int) -> None:
        row = self._current()
        if row < 0 or not 0 <= row + by < len(self._fields):
            return
        self._collect()
        self._fields[row], self._fields[row + by] = self._fields[row + by], self._fields[row]
        self._fill()
        self.table.setCurrentCell(row + by, 0)

    def _remove(self) -> None:
        row = self._current()
        if row < 0:
            return
        self._collect()
        del self._fields[row]
        self._fill()

    def _collect(self) -> None:
        """Take what is typed in the table back into the fields."""
        from dataclasses import replace

        for row, item in enumerate(self._fields):
            label = self.table.item(row, 1)
            kinds = self.table.cellWidget(row, 2)
            self._fields[row] = replace(
                item,
                label=label.text().strip() if label else item.label,
                kind=kinds.currentText() if kinds else item.kind,
            )

    def _accept(self) -> None:
        self._collect()
        if not self.title.text().strip():
            messages.warning(self, "The pane needs a title", "It is what names its window.")
            return
        self.accept()

    def result_pane(self) -> CustomPane:
        node = self.node.text().strip()
        return CustomPane(
            title=self.title.text().strip(),
            description=self.description.text().strip(),
            fields=list(self._fields),
            node=int(node, 0) if node.isdigit() or node.lower().startswith("0x") else None,
            protocol=self._protocol,
        )


class AddObjects(Dialog):
    """Pick objects out of whatever the pane is bound to, or type an index.

    Both, rather than either. A list to search is how somebody who does not
    know the index finds it, and typing one is how somebody who does gets on
    with it -- and there is no list at all when the pane is bound to a node
    that has no EDS, which must not be a dead end. On an XCP pane what is
    typed is an A2L name rather than an index.
    """

    def __init__(self, parent: QWidget | None, source, protocol: str = CANOPEN) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add objects")
        self.resize(520, 480)
        self.protocol = protocol
        self._entries: list[tuple[Key, str, str]] = []
        if source is not None:
            self._entries = list(source.objects())

        self.search = QLineEdit()
        self.search.setPlaceholderText("filter by index or name...")
        self.search.setAccessibleName("Filter the objects")
        self.search.setToolTip("Several words must all match, as in the object dictionary.")
        self.search.textChanged.connect(self._filter)

        self.list = QListWidget()
        self.list.setAccessibleName("Objects")
        self.list.setFont(fonts.mono())
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        for key, name, access in self._entries:
            shown = name if key == name else f"{_listed_key(key)}  {name}"
            self.list.addItem(f"{shown}  ({access or '?'})")

        self.index = QLineEdit()
        self.index.setPlaceholderText("2001")
        self.index.setToolTip("In hex, as an index is always written. 0x2001 works too.")
        self.index.setAccessibleName(
            "Name" if protocol == XCP else "Data identifier" if protocol == UDS else "Index"
        )
        self.sub = QLineEdit()
        self.sub.setAccessibleName("Sub-index")
        self.sub.setPlaceholderText("0")
        self.sub.setToolTip("Sub-index, in hex. Blank means 0.")
        typed = QHBoxLayout()
        named = protocol == XCP
        by_did = protocol == UDS
        typed.addWidget(QLabel("or name:" if named else "or DID:" if by_did else "or index:"))
        typed.addWidget(self.index, 1)
        if named:
            self.index.setPlaceholderText("EngineSpeed")
            self.index.setToolTip("A measurement's name, as the A2L spells it.")
            self.sub.hide()
        elif by_did:
            self.index.setPlaceholderText("F190")
            self.index.setToolTip("A data identifier, in hex. 0xF190 works too.")
            self.sub.hide()
        else:
            typed.addWidget(QLabel("sub:"))
            typed.addWidget(self.sub)

        buttons = icons.on_buttons(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        if self._entries:
            layout.addWidget(self.search)
            layout.addWidget(self.list, 1)
        else:
            missing = QLabel(
                "Nothing to pick from: no A2L is loaded in the XCP pane. Type a name instead."
                if named
                else "Nothing named in hooks/uds.py's did_choices. Type a DID instead."
                if by_did
                else "Nothing to pick from: this pane is not bound to a node with an "
                "EDS loaded, or to a file. Type an index instead."
            )
            missing.setWordWrap(True)
            layout.addWidget(missing)
            self.list.hide()
            self.search.hide()
        layout.addLayout(typed)
        layout.addWidget(buttons)

    def _filter(self, text: str) -> None:
        needles = text.lower().split()
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setHidden(not all(n in item.text().lower() for n in needles))

    def chosen_fields(self) -> list[Field]:
        """What was picked, as fields. Empty if the dialog was cancelled."""
        if self.exec() != QDialog.Accepted:
            return []
        out = [self._as_field(*self._entries[self.list.row(i)]) for i in self.list.selectedItems()]
        if (typed := self._typed()) is not None:
            out.append(typed)
        return out

    def _typed(self) -> Field | None:
        text = self.index.text().strip()
        if not text:
            return None
        if self.protocol == XCP:
            for entry in self._entries:
                if entry[0] == text:
                    return self._as_field(*entry)
            return Field(name=text, kind="value")
        if self.protocol == UDS:
            try:
                did = int(text, 16 if not text.lower().startswith("0x") else 0)
            except ValueError:
                messages.warning(self.parent(), "Not a DID", f"{text!r} is not a hex identifier.")
                return None
            for entry in self._entries:
                if entry[0] == did:
                    return self._as_field(*entry)
            return Field(did=did, kind="text")
        try:
            index = int(text, 16 if not text.lower().startswith("0x") else 0)
            sub_text = self.sub.text().strip() or "0"
            sub_index = int(sub_text, 16 if not sub_text.lower().startswith("0x") else 0)
        except ValueError:
            messages.warning(self.parent(), "Not an index", f"{text!r} is not a hex object index.")
            return None
        # Whatever the source says about it, where it knows: a typed index that
        # happens to be in the dictionary should arrive named, like a picked one.
        for entry in self._entries:
            if entry[0] == (index, sub_index):
                return self._as_field(*entry)
        return Field(index=index, sub=sub_index, kind="number")

    @staticmethod
    def _as_field(key: Key, name: str, access: str) -> Field:
        """A writable object is one to type into, a read-only one a reading."""
        if access == "table":
            return Field(name=str(key), kind="table")
        kind = "number" if "w" in (access or "").lower() else "value"
        if isinstance(key, tuple):
            return Field(index=key[0], sub=key[1], kind=kind, label=name)
        if isinstance(key, int):
            # A DID's value is usually text -- a VIN, a part number -- so a
            # writable one is a box that takes text, not a number.
            return Field(did=key, kind="text" if kind == "number" else kind, label=name)
        return Field(name=str(key), kind=kind, label="" if name == key else name)


def _listed_key(key: Key) -> str:
    """A key in the picking list: as the object dictionary writes it, for CANopen."""
    if isinstance(key, tuple):
        return f"{key[0]:04X}:{key[1]:02X}"
    return key_text(key)
