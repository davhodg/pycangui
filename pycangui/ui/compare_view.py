# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Two CANopen configurations side by side: file against file, or file against device.

The pane is two source pickers and a table, and almost all of it is the two
pickers. Which is right: comparing is the easy half, and *deciding what to
compare against what* is the half people get wrong.

Each side is a DCF or EDS file, or a node on the bus. A file is read
immediately; a node is read in the background, and only for the objects the
other side names -- which is what makes comparing against a device take
seconds rather than minutes, and what lets it work on a device nobody has an
EDS for.

Two nodes can be compared as well, and then something still has to say which
objects: the EDS loaded against one of them. With neither a file nor an EDS
in sight the pane refuses and says why, rather than reading a guessed-at range
of indices and calling the result a comparison.

Nothing here writes. Comparing tells you what is different; putting it right
is the [Apply DCF] button in the CANopen pane, deliberately, because "write
these seventeen selected differences into the device in front of me" is a
bigger thing than this pane and deserves its own question.

Part of pycangui, and opened from the CANopen pane's *Compare...*, which
starts it with the node or file selected there on the left. It is a window
of that pane's -- there while a comparison is wanted, and not a pane of its
own to be found in a menu and arranged. It was a plugin
to begin with, on the argument that comparing is a workflow built on
CANopen rather than part of speaking it. The argument was sound and the
result was wrong: a commissioning tool that can save a DCF and apply one
and has nothing to say about what is in between is missing the part people
look for first, and a plugin somebody has to know to install is one they
do not find.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pycangui.canopen import compare as comparison
from pycangui.ui import folders, fonts, icons, messages
from pycangui.ui.dialog import Dialog

#: What a side can be. Kept as text because it is what the combo box holds
#: and what gets written into the settings.
FILE, NODE = "File", "Node"

#: What its settings are kept under, its title, and what its one pane was
#: called while it was a plugin.
KIND = "compare"
TITLE = "CANopen DCF compare"
WAS_PLUGIN_PANE = "dcf_compare:main"

#: How big the window opens: two pickers and a table want width.
WINDOW_SIZE = (980, 620)

EDS_FILTER = "Device files (*.dcf *.eds);;All files (*)"

HEADINGS = ("Index", "Sub", "Object", "Left", "Right", "")
#: The widest a column is made by itself, in pixels.
WIDEST_COLUMN = 360

#: What the access filter offers. Read-only objects are measurements and
#: nameplate -- a speed, a temperature, a serial number -- so two readings
#: of them differ because the machine was doing something at the time,
#: which is not what "what is configured differently" is asking.
ALL_ACCESS = "RO + RW"
WRITABLE_ONLY = "RW only"
ACCESS_TIP = (
    "Which objects to list. RW only leaves out the read-only ones, which\n"
    "are measurements and nameplate: they differ between two readings\n"
    "because the machine was running, not because anybody configured it.\n"
    "Access comes from an EDS or DCF, so an object neither side has a file\n"
    "for is listed either way rather than hidden on a guess."
)

NOTHING_TO_READ = (
    "Neither side names any objects, so there is nothing to compare. A DCF "
    "says which objects matter; comparing two nodes needs an EDS loaded "
    "against one of them to say the same thing."
)


class Side(QWidget):
    """One half of the comparison: a file, or a node."""

    def __init__(self, label: str, canopen_manager, ctx) -> None:
        super().__init__()
        self.canopen = canopen_manager
        self.ctx = ctx

        self.kind = QComboBox()
        self.kind.addItems([FILE, NODE])
        self.kind.currentTextChanged.connect(self._show_kind)

        self.path = QLineEdit()
        self.path.setPlaceholderText("a .dcf or .eds file...")
        self.browse = icons.beside(QPushButton("Browse..."), icons.BROWSE)
        self.browse.clicked.connect(self._choose)

        self.node = QComboBox()
        self.node.setToolTip("A node on the bus. It is read when you press Compare.")

        self.kind.setAccessibleName(f"{label}: file or node")
        self.path.setAccessibleName(f"{label}: file")
        self.browse.setAccessibleName(f"{label}: browse")
        self.node.setAccessibleName(f"{label}: node")

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(label))
        row.addWidget(self.kind)
        row.addWidget(self.path, 1)
        row.addWidget(self.browse)
        row.addWidget(self.node, 1)
        self._show_kind(self.kind.currentText())

    def _show_kind(self, kind: str) -> None:
        for widget in (self.path, self.browse):
            widget.setVisible(kind == FILE)
        self.node.setVisible(kind == NODE)

    def _choose(self) -> None:
        path = folders.open_file(
            self, self.ctx, folders.EDS, "Open a device file", EDS_FILTER, self.ctx.eds_dir
        )
        if path:
            self.path.setText(path)

    def fill_nodes(self) -> None:
        chosen = self.node.currentData()
        self.node.clear()
        for node_id in self.canopen.nodes():
            self.node.addItem(f"Node {node_id}", node_id)
        at = self.node.findData(chosen)
        self.node.setCurrentIndex(max(at, 0))

    # --- what this side is ------------------------------------------------------------
    @property
    def is_node(self) -> bool:
        return self.kind.currentText() == NODE

    @property
    def node_id(self) -> int | None:
        return self.node.currentData() if self.is_node else None

    def file_reading(self) -> comparison.Reading | None:
        """The file this side names, read, or None with the reason reported."""
        path = self.path.text().strip()
        if not path:
            not_compared(self, self.ctx, "Pick a file for both sides, or a node.")
            return None
        try:
            return comparison.read_file(path)
        except Exception as exc:  # a file that is not one, or that will not parse
            not_compared(self, self.ctx, f"{path} could not be read: {exc}")
            return None

    def state(self) -> dict:
        return {
            "kind": self.kind.currentText(),
            "path": self.path.text(),
            "node": self.node.currentData(),
        }

    def restore(self, state: dict) -> None:
        self.kind.setCurrentText(str(state.get("kind", FILE)))
        self.path.setText(str(state.get("path", "")))
        if (node_id := state.get("node")) is not None:
            at = self.node.findData(node_id)
            if at >= 0:
                self.node.setCurrentIndex(at)


def not_compared(parent: QWidget, ctx, why: str) -> None:
    """Say that Compare did nothing, and why, where it will be seen.

    In a box as well as in the Event Log. The log may be behind this window
    or put away, and a button that is pressed and changes nothing on screen
    reads as a button that does not work.
    """
    ctx.warn(why)
    messages.warning(parent, "Not compared", why)


class CompareWindow(Dialog):
    """The compare view in a window of the CANopen pane's.

    Not modal: a comparison against a node reads the node while it is up,
    and somebody will want to look something up in the object dictionary
    with the differences still in front of them. Closing it puts it away
    and keeps it, so that opening it again shows the comparison still there.
    """

    def __init__(self, canopen_manager, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.resize(*WINDOW_SIZE)
        self.view = CompareView(canopen_manager, ctx)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)

    def closeEvent(self, event) -> None:
        self.view.save()  # what the two sides were, for next time
        super().closeEvent(event)


class CompareView(QWidget):
    def __init__(self, canopen_manager, ctx, key: str = "compare") -> None:
        super().__init__()
        self.canopen = canopen_manager
        self.ctx = ctx
        self.key = key
        self.rows: list[comparison.Row] = []
        self._readings: dict[str, comparison.Reading] = {}
        self._busy = False

        self.left = Side("Left", canopen_manager, ctx)
        self.right = Side("Right", canopen_manager, ctx)

        self.compare_button = icons.beside(QPushButton("Compare"), icons.COMPARE)
        self.compare_button.clicked.connect(self.run)
        self.differences_only = QCheckBox("Differences only")
        self.differences_only.setChecked(True)
        self.differences_only.setToolTip(
            "An object held on one side and not the other is not a difference:\n"
            "a file carries only what it was given, and a device answers only\n"
            "what it implements. Those are listed separately."
        )
        self.differences_only.toggled.connect(self._show_rows)
        self.access = QComboBox()
        for label, writable_only in ((ALL_ACCESS, False), (WRITABLE_ONLY, True)):
            self.access.addItem(label, writable_only)
        self.access.setToolTip(ACCESS_TIP)
        self.access.setAccessibleName("Objects to show")
        self.access.currentIndexChanged.connect(lambda _i: self._show_rows())
        copy = icons.beside(QPushButton("Copy"), icons.COPY)
        copy.setToolTip("The comparison as text, for a note or a build record.")
        copy.clicked.connect(self._copy)

        buttons = QHBoxLayout()
        buttons.addWidget(self.compare_button)
        buttons.addWidget(self.differences_only)
        buttons.addWidget(QLabel("Show:"))
        buttons.addWidget(self.access)
        buttons.addStretch()
        buttons.addWidget(copy)

        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setEnabled(False)
        self.progress = QProgressBar()
        self.progress.setVisible(False)

        self.table = QTreeWidget()
        self.table.setAccessibleName("Objects compared")
        self.table.setColumnCount(len(HEADINGS))
        self.table.setHeaderLabels(list(HEADINGS))
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setUniformRowHeights(True)
        self.table.setFont(fonts.mono())
        # Every column can be dragged: a stretched one cannot, and with a
        # wide value beside it there was no making the table readable.
        self.table.header().setSectionResizeMode(QHeaderView.Interactive)
        self.table.header().setStretchLastSection(True)

        sides = QGridLayout()
        sides.addWidget(self.left, 0, 0)
        sides.addWidget(self.right, 1, 0)

        layout = QVBoxLayout(self)
        layout.addLayout(sides)
        layout.addLayout(buttons)
        layout.addWidget(self.summary)
        layout.addWidget(self.note)
        layout.addWidget(self.progress)
        layout.addWidget(self.table, 1)

        self.fill_nodes()
        # A bound method, not a lambda: the manager outlives this pane, and
        # Qt drops a bound method of a widget when the widget is destroyed
        # while it keeps a lambda alive to reach for widgets that have gone.
        canopen_manager.node_seen.connect(self._on_node_seen)
        canopen_manager.dcf_progress.connect(self._on_progress)
        self.restore()

    def _on_node_seen(self, _node_id: int, _state: str) -> None:
        self.fill_nodes()

    def fill_nodes(self) -> None:
        self.left.fill_nodes()
        self.right.fill_nodes()

    # --- doing it ---------------------------------------------------------------------
    def run(self) -> None:
        """Read whichever sides need reading, then compare.

        A file first, always, so that a node has a list of objects to be asked
        for. Two nodes fall back to the EDS loaded against the left one, and
        with neither the pane says so rather than inventing a range to read.
        """
        if self._busy:
            return
        self._readings = {}
        for name, side in (("left", self.left), ("right", self.right)):
            if not side.is_node:
                reading = side.file_reading()
                if reading is None:
                    return
                self._readings[name] = reading
        wanted = comparison.objects_to_read(*self._readings.values())
        if not wanted:
            wanted = self._objects_from_eds()
        if not wanted:
            not_compared(self, self.ctx, NOTHING_TO_READ)
            self.summary.setText(NOTHING_TO_READ)
            return
        self._read_nodes(wanted)

    def _objects_from_eds(self) -> list[tuple[int, int]]:
        """Two nodes and no file: the EDS loaded against one of them says what."""
        from pycangui.canopen.manager import _all_variables

        for side in (self.left, self.right):
            node = self.canopen.node(side.node_id) if side.is_node else None
            od = getattr(node, "object_dictionary", None)
            if od is not None and len(od):
                return [
                    (var.index, var.subindex)
                    for var in _all_variables(od)
                    if var.index >= comparison.FIRST_INDEX and var.readable
                ]
        return []

    def _access_of(self, node_id: int) -> dict[tuple[int, int], str]:
        """What the EDS loaded against this node says each object allows.

        An SDO read says nothing about access -- the device answers with a
        value or an abort, and neither is "this one is read-only" -- so a
        node with no EDS contributes nothing here, and the other side or
        the filter's own rule has to cope with that.
        """
        from pycangui.canopen.manager import _all_variables

        node = self.canopen.node(node_id)
        od = getattr(node, "object_dictionary", None)
        if not od:
            return {}
        return {
            (var.index, var.subindex): getattr(var, "access_type", "") or ""
            for var in _all_variables(od)
        }

    def _read_nodes(self, wanted: list[tuple[int, int]]) -> None:
        """Read the node sides, one after the other, then show the result."""
        outstanding = [
            (name, side)
            for name, side in (("left", self.left), ("right", self.right))
            if side.is_node
        ]
        if not outstanding:
            self._finish()
            return
        if any(side.node_id is None for _name, side in outstanding):
            not_compared(self, self.ctx, "No node selected, or it is not on the bus.")
            return

        self._busy = True
        self.compare_button.setEnabled(False)
        self.progress.setVisible(True)

        def next_one() -> None:
            if not outstanding:
                self._busy = False
                self.compare_button.setEnabled(True)
                self.progress.setVisible(False)
                self._finish()
                return
            name, side = outstanding.pop(0)
            node_id = side.node_id
            self.summary.setText(f"Reading node {node_id}...")

            def done(values, error) -> None:
                if error:
                    self._busy = False
                    self.compare_button.setEnabled(True)
                    self.progress.setVisible(False)
                    not_compared(self, self.ctx, f"Node {node_id} could not be read: {error}")
                    self.summary.setText(f"Node {node_id} could not be read.")
                    return
                self._readings[name] = comparison.Reading(
                    label=f"Node {node_id}",
                    values=values,
                    access=self._access_of(node_id),
                    node_id=node_id,
                )
                next_one()

            self.canopen.read_objects(node_id, wanted, done)

        next_one()

    def _finish(self) -> None:
        left = self._readings.get("left")
        right = self._readings.get("right")
        if left is None or right is None:
            return
        self.rows = comparison.compare(left, right)
        how = comparison.summarise(self.rows)
        self.summary.setText(f"{left.label} against {right.label}: {how}")
        self.note.setText(comparison.node_id_warning(left, right))
        self.table.setHeaderLabels(["Index", "Sub", "Object", left.label, right.label, ""])
        self._show_rows()
        self.save()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)

    # --- showing it -------------------------------------------------------------------
    def _show_rows(self) -> None:
        only = self.differences_only.isChecked()
        writable_only = bool(self.access.currentData())
        self.table.clear()
        for row in self.rows:
            if only and row.state == comparison.SAME:
                continue
            if writable_only and not row.writable:
                continue
            item = QTreeWidgetItem(
                [
                    f"0x{row.index:04X}",
                    str(row.sub),
                    row.name,
                    comparison.shown(row.left),
                    comparison.shown(row.right),
                    "" if row.state == comparison.SAME else row.state,
                ]
            )
            item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            for column in (2, 3, 4):  # for a column narrower than what is in it
                item.setToolTip(column, item.text(column))
            self.table.addTopLevelItem(item)
        # Sized to what is in them, up to a limit: past that a value is
        # read in its tooltip, or by widening the column.
        for column in range(len(HEADINGS) - 1):
            self.table.resizeColumnToContents(column)
            if self.table.columnWidth(column) > WIDEST_COLUMN:
                self.table.setColumnWidth(column, WIDEST_COLUMN)

    def _copy(self) -> None:
        if not self.rows:
            self.ctx.warn("Nothing has been compared yet.")
            return
        left = self._readings["left"].label
        right = self._readings["right"].label
        QGuiApplication.clipboard().setText(
            comparison.as_text(self.rows, left, right, self.differences_only.isChecked())
        )
        self.ctx.log("Comparison copied to the clipboard")

    # --- what it was set to last time ----------------------------------------------------
    def save(self) -> None:
        self.ctx.settings.set(
            f"compare.{self.key}",
            {
                "left": self.left.state(),
                "right": self.right.state(),
                "differences_only": self.differences_only.isChecked(),
                "writable_only": bool(self.access.currentData()),
            },
        )

    def start_with(self, node_id: int | None = None, path: str = "") -> None:
        """Put a node or a file on the left, as whoever asked to compare it means.

        The right is left as it was: what to compare it *against* is the
        question the pane is there to ask.
        """
        self.fill_nodes()
        if path:
            self.left.restore({"kind": FILE, "path": path})
        elif node_id is not None:
            self.left.restore({"kind": NODE, "node": node_id})

    def restore(self) -> None:
        stored = self.ctx.settings.get(f"compare.{self.key}")
        if stored is None and self.key == KIND:
            # What the plugin's one pane was set to, for a workspace that had it.
            stored = self.ctx.settings.get(f"compare.{WAS_PLUGIN_PANE}", {})
        if not isinstance(stored, dict):
            return
        self.left.restore(stored.get("left", {}))
        self.right.restore(stored.get("right", {}))
        self.differences_only.setChecked(bool(stored.get("differences_only", True)))
        at = self.access.findData(bool(stored.get("writable_only", False)))
        self.access.setCurrentIndex(max(at, 0))
