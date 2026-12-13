# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Transmit pane: messages to send once or cyclically.

One list holds both kinds of message, so everything being transmitted is
visible at a glance (tabs or two lists would hide half of it -- easy to leave
something cycling unnoticed):

* a **raw** row: you type the id and the data bytes;
* a **DBC** row: picked from a loaded database, its id and length come from the
  database and its data is *encoded from signal values*. Expand the row and
  edit signals in physical units; the encoded bytes update, and if the message
  is cycling the running transmission is updated too.
* a **CANopen RPDO** row: the same idea using a node's RPDO mapping, so a node's
  process data can be driven without hand-packing bytes.

The list is saved in settings.json ("tx.messages") and restored on start.
There can be more than one transmit pane -- a list of background traffic left
running and a scratch list to fiddle with is the case -- and each keeps its own
messages. What is *not* per pane is Stop all: the button says all, and
a big red stop that stopped half of what was going onto a live bus would be the
worst kind of wrong.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import can
from PySide6.QtCore import (
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QStyle,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pycangui.canopen.manager import CanopenManager
from pycangui.core import tx_fields
from pycangui.core.bus import BusManager, stop_task
from pycangui.core.context import Context
from pycangui.core.dbc import DbcDecoder
from pycangui.core.named_values import named, number_in, with_its_name
from pycangui.core.tx_fields import Checksum, Counter
from pycangui.ui import explain, fonts, icons, theme
from pycangui.ui.column_widths import ColumnWidths
from pycangui.ui.confirm import Confirmations, is_real
from pycangui.ui.dialog import Dialog
from pycangui.ui.tick_cells import TickCells
from pycangui.ui.tx_fields_dialog import TxFieldsDialog

COL_NAME, COL_ID, COL_FD, COL_DATA, COL_PERIOD, COL_CYCLIC, COL_UNIT, COL_FIELDS = range(8)
HEADERS = (
    "Message / Signal",
    "ID",
    "FD",
    "Data / Value",
    "Period ms",
    "Cyclic",
    "Unit",
    "Counter / checksum",
)
ROLE_KIND = Qt.UserRole  # "raw" | "dbc" | "rpdo" on message rows, "signal" on children
ROLE_MESSAGE = Qt.UserRole + 1  # DBC message name
ROLE_NODE = Qt.UserRole + 2  # CANopen node id
ROLE_PDO = Qt.UserRole + 3  # CANopen RPDO number
ROLE_COUNTER = Qt.UserRole + 4  # the counter configuration, as a dict
ROLE_CHECKSUM = Qt.UserRole + 5  # the checksum configuration, as a dict
ROLE_DATABASE = Qt.UserRole + 6  # the file a DBC row's message came from
#: On a signal's value cell: its named values, as [(number, name), ...], for a
#: signal the database gives a VAL_ table.
ROLE_CHOICES = Qt.UserRole + 8
#: On the Data cell: (counter mask, checksum mask), each the payload's length,
#: saying which of its bits are computed as the frame is sent.
ROLE_MARKS = Qt.UserRole + 7

#: The tint behind the hex digits a counter or a checksum will overwrite, so
#: that it shows on the message itself which bytes are not there to be set.
#: Translucent, to sit over a light or a dark theme and a selected row alike.
#: Underlined as well, once for a counter and twice for a checksum: two
#: tints are told apart by somebody who can tell blue from green.
COUNTER_COLOUR = QColor(70, 130, 230, 90)
CHECKSUM_COLOUR = QColor(60, 180, 90, 90)
CHOICES_TIP = (
    "This signal has named values. Double-click to pick one from the list,\n"
    "or type a number or a name: a number the list does not have is sent as\n"
    "that number."
)
HEX_DIGITS = "0123456789abcdefABCDEF"
MARKS_TIP = (
    "Marked digits are worked out as each frame is sent:\n"
    "blue, underlined once, is the counter; green, underlined\n"
    "twice, is the checksum.\n"
    "What is typed there is replaced. See Counter / checksum..."
)

#: A message's period where nothing says otherwise.
DEFAULT_PERIOD_MS = 100

#: The largest 11-bit identifier. Above it, a frame can only be 29-bit.
MAX_11_BIT = 0x7FF
#: How many hex digits a 29-bit id is written with, here and in the trace.
WIDE_DIGITS = 8
ID_TIP = (
    "The identifier, in hex. Whether it is 11-bit or 29-bit is in how it is\n"
    "written: anything above 7FF is 29-bit, and so is an id written out in\n"
    "eight digits -- 00000123 is the 29-bit id 123, and 123 is the 11-bit one."
)


def is_extended(typed: str) -> bool:
    """Whether an id, as it is written, is a 29-bit one.

    The rule the ASCII Log's id box has, in place of a tick box in a column
    of its own: only a number of 0x7FF or less is ambiguous, and writing it
    out in eight digits says which is meant. Not a number is not extended;
    sending it says what is wrong with it.
    """
    typed = typed.strip()
    try:
        return int(typed, 16) > MAX_11_BIT or len(typed) == WIDE_DIGITS
    except ValueError:
        return False


def id_text(can_id: int, extended: bool) -> str:
    """An id as it is shown: eight digits for a 29-bit one, three otherwise."""
    return f"{can_id:08X}" if extended else f"{can_id:03X}"


def editable_columns(item: QTreeWidgetItem) -> tuple[int, ...]:
    """Which cells of a message row can be typed into.

    All of a raw message is the user's. A message from a database, or a
    node's RPDO, takes its name, id and data from there and is edited through
    its signals -- but its period is still the sender's to choose.
    """
    if item.data(0, ROLE_KIND) in ("dbc", "rpdo"):
        return (COL_PERIOD,)
    return (COL_NAME, COL_ID, COL_DATA, COL_PERIOD)


#: How often to look again for the mouse button to be let go.
RELEASE_POLL_MS = 20
#: The last entry in a named value's menu, for a number the table has no name for.
TYPE_A_VALUE = "Type a value..."


def _when_released(context: QWidget, then) -> None:
    """Call ``then`` once no mouse button is held.

    The names are offered on the second press of a double-click, and a menu
    opened while that button is still down takes the release for a choice.
    """
    if QApplication.mouseButtons() != Qt.NoButton:
        QTimer.singleShot(RELEASE_POLL_MS, context, lambda: _when_released(context, then))
        return
    then()


class _OnlyWhatIsTheRows(TickCells):
    """Opens an editor only on the cells ``editable_columns`` allows.

    Qt's editable flag is for a whole row, and these rows are editable in one
    cell and not the rest.
    """

    #: A named value's menu has closed, chosen from or not.
    closed_menu = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        #: A named value's menu is open over its row.
        self.choosing = False

    def createEditor(self, parent, option, index):
        tree = self.parent()
        item = tree.itemFromIndex(index)
        if item is not None and item.parent() is None:
            if index.column() not in editable_columns(item):
                return None
        choices = index.data(ROLE_CHOICES) if index.column() == COL_DATA else None
        if not choices:
            return super().createEditor(parent, option, index)
        # The names to pick from, and still a box to type in: a number the
        # table does not name is a value the signal can perfectly well take.
        box = QComboBox(parent)
        box.setEditable(True)
        box.setInsertPolicy(QComboBox.NoInsert)
        box.addItems([named(number, name) for number, name in choices])
        theme.paint_own_background(box)
        # Picking one is the whole edit, so it is taken at once rather than
        # waiting for Return. The list is not opened for you: this box is
        # for typing (F2, or Type a value...); a double-click offers a menu.
        box.activated.connect(lambda _index: self._picked(box))
        return box

    def editorEvent(self, event, model, option, index):
        """A double-click on a named value offers its names as a menu.

        It was the editor's own list, opened for you, and on Windows it shut
        as it opened: Qt moved the focus back to the transmit list the moment
        the list appeared, and the editor closed on losing it, keeping the
        value it had. Seen with the mouse itself, in the Windows 11 style and
        in Fusion. A menu has no editor to close, and is the plainer thing to
        choose from anyway.
        """
        if (
            event.type() == QEvent.MouseButtonDblClick
            and index.column() == COL_DATA
            and index.data(ROLE_CHOICES)
        ):
            cell = QPersistentModelIndex(index)
            _when_released(self.parent(), lambda: self.choose_from_menu(cell))
            return True
        return super().editorEvent(event, model, option, index)

    def choose_from_menu(self, cell: QPersistentModelIndex) -> None:
        """The cell's names as a menu below it, the one it has ticked."""
        if not cell.isValid():
            return
        tree = self.parent()
        index = QModelIndex(cell)
        menu = QMenu(tree)
        current = index.data()
        for number, name in index.data(ROLE_CHOICES):
            action = menu.addAction(named(number, name))
            action.setCheckable(True)
            action.setChecked(action.text() == current)
        menu.addSeparator()
        typing = menu.addAction(TYPE_A_VALUE)
        self.choosing = True
        try:
            chosen = menu.exec(tree.viewport().mapToGlobal(tree.visualRect(index).bottomLeft()))
        finally:
            self.choosing = False
            QTimer.singleShot(0, tree, self.closed_menu.emit)
        if chosen is None or not cell.isValid():
            return
        index = QModelIndex(cell)
        if chosen is typing:
            tree.setCurrentIndex(index)
            tree.edit(index)
            return
        tree.model().setData(index, chosen.text())

    def _picked(self, box) -> None:
        self.commitData.emit(box)
        self.closeEditor.emit(box)

    def setEditorData(self, editor, index):
        if isinstance(editor, QComboBox):
            editor.setCurrentText(index.data() or "")
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText())
        else:
            super().setModelData(editor, model, index)

    def paint(self, painter, option, index):
        """The cell as usual, then a tint over the digits that are computed."""
        super().paint(painter, option, index)
        marks = index.data(ROLE_MARKS) if index.column() == COL_DATA else None
        if not marks:
            return
        view = QStyleOptionViewItem(option)
        self.initStyleOption(view, index)
        style = view.widget.style() if view.widget is not None else QApplication.style()
        text_rect = style.subElementRect(QStyle.SE_ItemViewItemText, view, view.widget)
        left = text_rect.left() + style.pixelMetric(QStyle.PM_FocusFrameHMargin) + 1
        metrics = view.fontMetrics
        painter.save()
        painter.setClipRect(text_rect)
        for start, end, colour in tinted_runs(view.text, *marks):
            x = left + metrics.horizontalAdvance(view.text[:start])
            width = metrics.horizontalAdvance(view.text[start:end])
            painter.fillRect(x, text_rect.top() + 1, width, text_rect.height() - 2, colour)
            pen = view.palette.color(QPalette.Text)
            for line in range(2 if colour is CHECKSUM_COLOUR else 1):
                painter.fillRect(x, text_rect.bottom() - 1 - 3 * line, width, 1, pen)
        painter.restore()


def tinted_runs(text: str, counter: bytes, checksum: bytes) -> list[tuple[int, int, QColor]]:
    """Which stretches of a hex string to tint: (first character, one past the
    last, colour).

    By hex digit rather than by position in the text, so it does not matter
    how the bytes were spaced when they were typed; a nibble is one digit.
    """
    runs: list[tuple[int, int, QColor]] = []
    digit = 0
    for at, char in enumerate(text):
        if char not in HEX_DIGITS:
            continue
        byte, part = digit // 2, 0xF0 if digit % 2 == 0 else 0x0F
        digit += 1
        colour = None
        if byte < len(checksum) and checksum[byte] & part:
            colour = CHECKSUM_COLOUR
        elif byte < len(counter) and counter[byte] & part:
            colour = COUNTER_COLOUR
        if colour is None:
            continue
        if runs and runs[-1][1] == at and runs[-1][2] is colour:
            runs[-1] = (runs[-1][0], at + 1, colour)
        else:
            runs.append((at, at + 1, colour))
    return runs


DATABASE_TIP = "The database this message and its signals come from:\n{path}"
DATABASE_GONE_TIP = (
    "This row was made from a database that is not loaded now, so it cannot\n"
    "be encoded or sent. File > Load DBC... with:\n{path}"
)
FIELDS_TIP = (
    "What is worked out as each frame is sent: a counter, a checksum, or both.\n"
    "A field that is a signal of the database is shown by where it is, as\n"
    "start bit:length in bits -- count 52:4. Hover for its name, or expand the\n"
    "message: the signal is marked there."
)
COMPUTED_TIP = (
    "Worked out as each frame is sent, so whatever is here is ignored.\n"
    "Change it in the Fields dialog, or stop computing it there."
)
DEFAULT_RAW = {"kind": "raw", "id": "123", "data": "00 11 22 33", "period": 100, "name": ""}


def parse_hex_bytes(text: str) -> bytes:
    return bytes.fromhex(text.replace(",", " ").replace("0x", ""))


class MessagePicker(Dialog):
    """Pick a message from the loaded databases."""

    def __init__(self, dbc: DbcDecoder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add message from database")
        self.resize(420, 460)
        self.search = QLineEdit()
        self.search.setPlaceholderText("filter...")
        self.search.setAccessibleName("Filter the messages")
        self.search.textChanged.connect(self._filter)
        self.list = QListWidget()
        self.list.setFont(fonts.mono())
        self.list.setAccessibleName("Messages")
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        # Which file, once there is more than one to have come from.
        several = len(dbc.databases) > 1
        for msg in dbc.messages():
            ident = f"{msg.frame_id:08X}" if msg.is_extended_frame else f"{msg.frame_id:03X}"
            where = f"  {Path(dbc.source_of(msg.name)).name}" if several else ""
            self.list.addItem(f"{msg.name}  [{ident}]  {len(msg.signals)} signals{where}")
        if not self.list.count():
            # Said here rather than in the Event Log. A button that opens
            # nothing and writes a line into a pane you may have closed looks
            # from the outside exactly like a button that does not work.
            self.list.addItem("No database loaded.")
            self.list.addItem("File > Load DBC... to load one, then try again.")
            self.list.setEnabled(False)
            self.search.setEnabled(False)
        buttons = icons.on_buttons(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.search)
        layout.addWidget(self.list)
        layout.addWidget(buttons)

    def _filter(self, text: str) -> None:
        needle = text.lower()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(needle not in item.text().lower())

    def chosen(self) -> str | None:
        if not self.list.isEnabled():  # the list is holding an explanation
            return None
        item = self.list.currentItem()
        return item.text().split(" ")[0] if item is not None else None


class RpdoPicker(Dialog):
    """Pick an RPDO of a CANopen node whose configuration has been read."""

    def __init__(self, canopen: CanopenManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add CANopen RPDO")
        self.resize(440, 360)
        self.list = QListWidget()
        self.list.setFont(fonts.mono())
        self.list.setAccessibleName("RPDOs")
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        self.choices: list[tuple[int, int]] = []
        network = canopen.network
        for node_id in sorted(network.nodes) if network is not None else []:
            for number, name, variables in canopen.rpdos(node_id):
                self.choices.append((node_id, number))
                self.list.addItem(f"node {node_id}  {name}  ({', '.join(variables) or 'unmapped'})")
        if not self.choices:
            self.list.addItem("No RPDOs known.")
            self.list.addItem("Select the node in the CANopen pane and load its EDS;")
            self.list.addItem("use 'Read PDO config' there if the node was remapped.")
            self.list.setEnabled(False)
        buttons = icons.on_buttons(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        note = QLabel("A node receives its RPDOs, so pycangui transmits them.")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addWidget(self.list)
        layout.addWidget(buttons)

    def chosen(self) -> tuple[int, int] | None:
        row = self.list.currentRow()
        return self.choices[row] if 0 <= row < len(self.choices) else None


class _Rows(QTreeWidget):
    """The list, its rows moved by dragging them: whole messages, between messages.

    The drop is told rather than done. Left to Qt, a message dropped onto
    another one would become one of its signals, and a signal could be dragged
    out of its message on its own.
    """

    #: Rows were dropped here: where the row at this position now is (the
    #: number of rows for the end).
    dropped = Signal(int)

    def dropEvent(self, event) -> None:
        if event.source() is not self:
            event.ignore()
            return
        at = event.position().toPoint()
        target = self.itemAt(at)
        if target is None:
            row = self.topLevelItemCount()
        else:
            top = target if target.parent() is None else target.parent()
            row = self.indexOfTopLevelItem(top)
            # Below the middle of a message, or onto one of its signals: after it.
            if target is not top or at.y() > self.visualItemRect(top).center().y():
                row += 1
        # Not a move to Qt, or it would remove the rows it thinks it has copied.
        event.setDropAction(Qt.IgnoreAction)
        event.accept()
        self.dropped.emit(row)


class TxView(QWidget):
    #: Stop all was pressed here. Emitted rather than acted on across
    #: panes, because a transmit list has no business knowing that there are
    #: other transmit lists -- the window does.
    stop_all_requested = Signal()

    def __init__(
        self,
        bus: BusManager,
        ctx: Context,
        dbc: DbcDecoder,
        canopen: CanopenManager,
        confirm: Confirmations | None = None,
        key: str = "tx",
        hooks=None,
    ) -> None:
        super().__init__()
        self.bus = bus
        self.ctx = ctx
        #: Where this list is kept. There can be two transmit panes, and the
        #: second one holding the first one's messages would be one list shown
        #: twice rather than a second list.
        self.key = key
        self.confirm = confirm if confirm is not None else Confirmations()
        self.dbc = dbc
        self.canopen = canopen
        #: Where a bespoke checksum comes from. Optional: a transmit pane
        #: built by a plugin or stood up in a test has no hooks, and every
        #: checksum in the list then comes from the named algorithms.
        self.hooks = hooks
        #: Each repeating message's periodic task, by its row's item: the
        #: item rather than its number, so a row moved or one above it removed
        #: keeps sending, with no restart.
        self._tasks: dict[QTreeWidgetItem, object] = {}
        #: How many frames each row has sent, which is what the counter counts.
        #: Counted from python-can's sending thread as well as from here.
        self._sent: dict[QTreeWidgetItem, int] = {}
        self._counting = threading.Lock()
        self._loading = False

        self.tree = _Rows()
        self.tree.setAccessibleName("Messages to transmit")
        self.tree.setDragDropMode(QAbstractItemView.InternalMove)
        self.tree.dropped.connect(lambda to: self.move_rows(self._selected_rows(), to))
        self.tree.setHeaderLabels(HEADERS)
        self.tree.headerItem().setToolTip(COL_ID, ID_TIP)
        self.tree.headerItem().setToolTip(COL_FIELDS, FIELDS_TIP)
        self.tree.setFont(fonts.mono())
        self.tree.setRootIsDecorated(True)
        self.widths = ColumnWidths(self.tree, ctx.settings, "tx", stretch=COL_DATA)
        # Send selected and Remove selected were always written to work on
        # several rows; the tree was left on single selection, so they never
        # could. Ticking Cyclic in bulk is the same selection, one key.
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.installEventFilter(self)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_clicked)
        self._delegate = _OnlyWhatIsTheRows(self.tree)
        self._delegate.closed_menu.connect(self._refresh_if_waiting)
        self.tree.setItemDelegate(self._delegate)
        #: A rebuild that came while a named value's menu was open, done when it closes.
        self._refresh_waiting = False
        self.tree.setToolTip(
            "Double-click a message to send it once.\n"
            "Tick Cyclic to send it over and over at its period.\n"
            "Select several rows and press space to tick or untick them together;\n"
            "Ctrl+A selects the lot.\n"
            "Drag rows, or press Alt+Up / Alt+Down, to put them in order.\n"
            "Expand a DBC or RPDO row to edit its signals in physical units."
        )

        # Send and Stop all are the two buttons that put something on the bus
        # or take it off again; the rest only edit the list, so they follow.
        send = icons.beside(QPushButton("Send selected"), icons.SEND)
        send.clicked.connect(self.send_selected)
        stop_all = icons.beside(QPushButton("Stop all"), icons.STOP)
        stop_all.setToolTip("Stop every repeating transmission at once, in every transmit pane.")
        stop_all.clicked.connect(self._on_stop_all_pressed)
        # Three buttons that differed only in where the message came from are
        # one button and a menu: the choice is which source, not which button.
        add = icons.beside(QPushButton("Add"), icons.ADD)
        add.setToolTip("Add a message: raw bytes, one from the DBC, or a CANopen RPDO")
        self.add_menu = QMenu(add)
        explain.in_menu(self.add_menu)
        raw_action = self.add_menu.addAction("Raw message")
        raw_action.triggered.connect(lambda _=False: self.add_message(dict(DEFAULT_RAW)))
        dbc_action = self.add_menu.addAction("From DBC...")
        dbc_action.setToolTip("Pick a message from the loaded database and edit it by signal")
        dbc_action.triggered.connect(lambda _=False: self._add_from_dbc())
        rpdo_action = self.add_menu.addAction("CANopen RPDO...")
        rpdo_action.setToolTip(
            "Send a node's receive PDO, filling in its mapped objects by name.\n"
            "The node's PDO configuration has to be known first: load its EDS,\n"
            "or press Read from node in the CANopen pane."
        )
        rpdo_action.triggered.connect(lambda _=False: self._add_rpdo())
        add.setMenu(self.add_menu)
        fields = icons.beside(QPushButton("Counter / checksum..."), icons.CALCULATE)
        fields.setToolTip(
            "Give the selected message a rolling counter, a checksum over\n"
            "its own bytes, or both -- computed fresh for every frame sent.\n"
            "Without them a receiver that checks either one rejects the lot."
        )
        fields.clicked.connect(self.edit_fields_selected)
        remove = icons.beside(QPushButton("Remove selected"), icons.REMOVE)
        remove.clicked.connect(self.remove_selected)
        bar = QHBoxLayout()
        for b in (send, stop_all, add, fields, remove):
            bar.addWidget(b)
        bar.addStretch()
        #: What acts on the selected message, and so has nothing to act on
        #: until one is selected. Greyed rather than pressable and silent.
        self.selection_buttons = (send, fields, remove)
        self.tree.itemSelectionChanged.connect(self._offer_selection_buttons)
        self._offer_selection_buttons()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.addLayout(bar)
        layout.addWidget(self.tree)

        bus.disconnected.connect(self._on_disconnected)
        self._load()

    def _offer_selection_buttons(self) -> None:
        selected = bool(self.tree.selectedItems())
        for button in self.selection_buttons:
            button.setEnabled(selected)

    # --- rows -------------------------------------------------------------------
    def message_count(self) -> int:
        return self.tree.topLevelItemCount()

    def item(self, row: int) -> QTreeWidgetItem:
        return self.tree.topLevelItem(row)

    def add_message(self, spec: dict) -> int:
        self._loading = True
        kind = spec.get("kind", "raw")
        item = QTreeWidgetItem(
            [
                spec.get("name", ""),
                self._id_as_written(spec),
                "",
                spec.get("data", ""),
                str(spec.get("period", 100)),
                "",
                "",
            ]
        )
        item.setData(0, ROLE_KIND, kind)
        item.setData(0, ROLE_COUNTER, spec.get("counter"))
        item.setData(0, ROLE_CHECKSUM, spec.get("checksum"))
        flags = item.flags() | Qt.ItemIsEditable
        item.setFlags(flags)
        # On the cell as well as the heading: it is the cell that is typed in.
        item.setToolTip(COL_ID, ID_TIP)
        item.setCheckState(COL_FD, Qt.Checked if spec.get("fd") else Qt.Unchecked)
        item.setCheckState(COL_CYCLIC, Qt.Unchecked)
        self.tree.addTopLevelItem(item)

        if kind == "dbc":
            name = spec.get("message", "")
            item.setData(0, ROLE_MESSAGE, name)
            item.setText(COL_NAME, name)
            msg = self.dbc.message_by_name(name)
            # Kept with the row, so that it can still be named once the
            # database is removed -- and told apart while several are loaded.
            database = self.dbc.source_of(name) or spec.get("database", "")
            item.setData(0, ROLE_DATABASE, database)
            # Which database is in the tooltip and not in a column: a file
            # name on every row made the pane wide to say what is rarely
            # asked. That it is missing is said, since the row cannot be sent.
            if msg is None:
                item.setText(COL_UNIT, "not loaded")
                gone = DATABASE_GONE_TIP.format(path=database or "not known")
                item.setToolTip(COL_NAME, gone)
                item.setToolTip(COL_UNIT, gone)
            else:
                item.setToolTip(COL_NAME, DATABASE_TIP.format(path=database))
                item.setText(COL_ID, id_text(msg.frame_id, msg.is_extended_frame))
                stored = spec.get("signals", {})
                for signal in msg.signals:
                    value = stored.get(signal.name, _default_value(signal))
                    choices = _choices(signal)
                    child = QTreeWidgetItem(
                        [
                            signal.name,
                            "",
                            "",
                            with_its_name(_format(value), choices),
                            "",
                            "",
                            signal.unit or "",
                        ]
                    )
                    child.setData(0, ROLE_KIND, "signal")
                    child.setFlags(child.flags() | Qt.ItemIsEditable)
                    if choices:
                        child.setData(COL_DATA, ROLE_CHOICES, choices)
                        child.setToolTip(COL_DATA, CHOICES_TIP)
                    item.addChild(child)
                item.setExpanded(bool(spec.get("expanded", False)))
            # A row driven by a database is not edited directly -- its
            # id and data come from the database -- but how often it is sent
            # is nobody's to decide but the sender's: see _OnlyWhatIsTheRows.
        elif kind == "rpdo":
            node_id = int(spec.get("node", 0))
            number = int(spec.get("pdo", 1))
            item.setData(0, ROLE_NODE, node_id)
            item.setData(0, ROLE_PDO, number)
            entry = next((r for r in self.canopen.rpdos(node_id) if r[0] == number), None)
            label = entry[1] if entry else f"RPDO{number}"
            item.setText(COL_NAME, f"node {node_id} {label}")
            if entry is None:
                item.setText(COL_UNIT, "node not configured")
            else:
                stored = spec.get("signals", {})
                # The names an EDS or a hook gives an object's values, as a
                # database gives a signal's: picked from a list the same way.
                tables = self.canopen.rpdo_choices(node_id, number)
                for variable in entry[2]:
                    choices = sorted(tables.get(variable, {}).items())
                    value = with_its_name(_format(stored.get(variable, 0)), choices)
                    child = QTreeWidgetItem([variable, "", "", value, "", "", ""])
                    child.setData(0, ROLE_KIND, "signal")
                    child.setFlags(child.flags() | Qt.ItemIsEditable)
                    if choices:
                        child.setData(COL_DATA, ROLE_CHOICES, choices)
                        child.setToolTip(COL_DATA, CHOICES_TIP)
                    item.addChild(child)
                item.setExpanded(bool(spec.get("expanded", False)))
        self._describe_fields(self.tree.indexOfTopLevelItem(item))
        self._loading = False
        if kind in ("dbc", "rpdo"):
            self._mark_computed(self.tree.indexOfTopLevelItem(item))
            self._encode_row(self.tree.indexOfTopLevelItem(item))
        self._mark_bytes(self.tree.indexOfTopLevelItem(item))
        self._save()
        return self.tree.indexOfTopLevelItem(item)

    def _add_from_dbc(self) -> None:
        dialog = MessagePicker(self.dbc, self)
        if dialog.exec() == QDialog.Accepted and (name := dialog.chosen()):
            self.add_dbc_message(name)

    def add_dbc_message(self, name: str) -> None:
        """A row for a database's message, by name: from the picker here, and
        from the Database pane."""
        # What the database says the message's cycle is, where it says.
        msg = self.dbc.message_by_name(name)
        period = getattr(msg, "cycle_time", None) or DEFAULT_PERIOD_MS
        self.add_message({"kind": "dbc", "message": name, "period": period, "expanded": True})

    def _add_rpdo(self) -> None:
        dialog = RpdoPicker(self.canopen, self)
        if dialog.exec() == QDialog.Accepted and (choice := dialog.chosen()):
            node_id, number = choice
            self.add_message(
                {"kind": "rpdo", "node": node_id, "pdo": number, "period": 100, "expanded": True}
            )

    def remove_selected(self) -> None:
        rows = sorted({self._row_of(i) for i in self.tree.selectedItems()}, reverse=True)
        for row in rows:
            if row is not None:
                self._stop_row(row)
                with self._counting:
                    self._sent.pop(self.tree.takeTopLevelItem(row), None)
        self._save()

    def _selected_rows(self) -> list[int]:
        """The rows with something selected in them, a message or its signals."""
        return sorted({r for i in self.tree.selectedItems() if (r := self._row_of(i)) is not None})

    def move_rows(self, rows, to: int) -> None:
        """Rows moved, in the order they were, to where row ``to`` is now
        (the number of rows for the end).

        Each goes on doing what it did. Repeating and a counter's count belong
        to the row, so a message moved goes on sending, counting on from where
        it was.
        """
        moving = set(rows)
        staying = [self.item(r) for r in range(self.message_count()) if r not in moving]
        at = sum(1 for r in range(min(to, self.message_count())) if r not in moving)
        self._arrange(staying[:at] + [self.item(r) for r in sorted(moving)] + staying[at:])

    def move_selected(self, step: int) -> None:
        """Alt+Up and Alt+Down: each selected row one place up (-1) or down (1),
        past the unselected row beside it. A row already at the end stays there,
        and so do the ones selected with it that it holds up."""
        order = [self.item(r) for r in range(self.message_count())]
        picked = {order[r] for r in self._selected_rows()}
        places = range(1, len(order)) if step < 0 else range(len(order) - 2, -1, -1)
        for i in places:
            if order[i] in picked and order[i + step] not in picked:
                order[i], order[i + step] = order[i + step], order[i]
        self._arrange(order)

    def _arrange(self, order: list[QTreeWidgetItem]) -> None:
        """The rows put in this order: the same items, so their state goes with them."""
        if order == [self.item(r) for r in range(self.message_count())]:
            return
        expanded = {item: item.isExpanded() for item in order}
        selected = self.tree.selectedItems()
        current, column = self.tree.currentItem(), self.tree.currentColumn()
        while self.tree.topLevelItemCount():
            self.tree.takeTopLevelItem(0)
        self.tree.addTopLevelItems(order)
        for item in order:
            item.setExpanded(expanded[item])
        if current is not None:
            self.tree.setCurrentItem(current, column, QItemSelectionModel.NoUpdate)
            self.tree.scrollToItem(current)
        for item in selected:
            item.setSelected(True)
        self._save()

    def _row_of(self, item: QTreeWidgetItem) -> int | None:
        top = item if item.parent() is None else item.parent()
        row = self.tree.indexOfTopLevelItem(top)
        return None if row < 0 else row

    # --- specs and encoding ---------------------------------------------------------
    @staticmethod
    def _id_as_written(spec: dict) -> str:
        """A saved row's id, written so that it says how wide it is.

        A row saved while there was an Ext column could be a short id with
        the box ticked; that one is written out in eight digits, which is
        what the tick meant.
        """
        typed = str(spec.get("id", ""))
        if spec.get("ext") and not is_extended(typed):
            try:
                return id_text(int(typed, 16), True)
            except ValueError:
                pass
        return typed

    def _spec(self, row: int) -> dict:
        item = self.item(row)
        spec = {
            "kind": item.data(0, ROLE_KIND),
            "id": item.text(COL_ID),
            # Kept in what is saved, for a pycangui from before the column went.
            "ext": is_extended(item.text(COL_ID)),
            "fd": item.checkState(COL_FD) == Qt.Checked,
            "data": item.text(COL_DATA),
            "period": item.text(COL_PERIOD),
            "name": item.text(COL_NAME),
            "counter": item.data(0, ROLE_COUNTER),
            "checksum": item.data(0, ROLE_CHECKSUM),
        }
        if spec["kind"] in ("dbc", "rpdo"):
            spec["expanded"] = item.isExpanded()
            spec["signals"] = {
                item.child(i).text(COL_NAME): item.child(i).text(COL_DATA)
                for i in range(item.childCount())
            }
        if spec["kind"] == "dbc":
            spec["message"] = item.data(0, ROLE_MESSAGE)
            spec["database"] = item.data(0, ROLE_DATABASE) or ""
        elif spec["kind"] == "rpdo":
            spec["node"] = item.data(0, ROLE_NODE)
            spec["pdo"] = item.data(0, ROLE_PDO)
        return spec

    def _child_values(self, item: QTreeWidgetItem, names: bool = False) -> dict[str, object]:
        """The signal values as typed.

        With ``names``, text that is not a number is passed through as text:
        a DBC signal with a VAL_ table takes "Run" as readily as 1, and
        cantools maps it back. A name that is not in the table then fails the
        encode and says so, which beats the alternative -- this used to
        substitute 0.0 for anything it could not parse, so a typo in a signal
        value silently transmitted zero.
        """
        values: dict[str, object] = {}
        for i in range(item.childCount()):
            child = item.child(i)
            text = child.text(COL_DATA).strip()
            if (number := number_in(text)) is not None:
                text = str(number)  # "Run (1)": the number is what is sent
            try:
                values[child.text(COL_NAME)] = float(text)
            except ValueError:
                values[child.text(COL_NAME)] = text if names else 0.0
        return values

    def _encode_row(self, row: int) -> None:
        """Rebuild a row's data (and for an RPDO its id) from the child values."""
        item = self.item(row)
        kind = item.data(0, ROLE_KIND)
        can_id = None
        if kind == "dbc":
            msg = self.dbc.message_by_name(item.data(0, ROLE_MESSAGE) or "")
            if msg is None:
                return
            try:
                # padding=False: unused bits stay 0 so the hex matches what was typed
                values = self._child_values(item, names=True)
                data = msg.encode(values, padding=False, strict=False)
            except Exception as exc:  # cantools raises for out-of-range / bad signals
                self.ctx.warn(f"TX {msg.name}: encode failed: {exc}")
                return
        elif kind == "rpdo":
            encoded = self.canopen.encode_rpdo(
                item.data(0, ROLE_NODE), item.data(0, ROLE_PDO), self._child_values(item)
            )
            if encoded is None:
                return
            can_id, data = encoded
        else:
            return
        self._loading = True
        item.setText(COL_DATA, data.hex(" ").upper())
        if can_id is not None:
            item.setText(COL_ID, id_text(can_id, can_id > MAX_11_BIT))
        self._loading = False

    def _message(self, row: int) -> tuple[int, bytes, bool, bool, float]:
        """Parse a row; raises ValueError with a readable message."""
        spec = self._spec(row)
        label = spec.get("message") or f"row {row + 1}"
        try:
            can_id = int(spec["id"], 16)
            data = parse_hex_bytes(spec["data"])
            period = float(spec["period"] or 0) / 1000
        except ValueError as exc:
            raise ValueError(f"{label}: {exc}") from exc
        if len(data) > (64 if spec["fd"] else 8):
            raise ValueError(f"{label}: {len(data)} data bytes is too many")
        return can_id, data, spec["ext"], spec["fd"], period

    def _may_transmit(self) -> bool:
        """Ask before the first frame goes onto a real bus this session.

        The gate is on transmitting rather than on adding a row: a row that is
        sitting in the list has done nothing yet, and asking when it is built
        would train the answer out of the user before it mattered. Keyed on
        the connection, so pointing the channel at a different bus asks again.
        """
        if not is_real(self.bus.interface):
            return True
        return self.confirm.ask(
            self,
            f"transmit:{self.bus.channel_name}:{self.bus.description}",
            "Transmit onto a real CAN bus?",
            f"{self.bus.channel_name} is connected to {self.bus.description}.\n\n"
            "Sending puts these frames onto that bus, and the devices on it will "
            "act on them.\n\n"
            "Transmit on this channel?",
        )

    # --- counters and checksums -----------------------------------------------------
    def fields(self, row: int) -> tuple[Counter | None, Checksum | None]:
        """What this row computes for itself, if anything."""
        item = self.item(row)
        return (
            tx_fields.counter_from_dict(item.data(0, ROLE_COUNTER)),
            tx_fields.checksum_from_dict(item.data(0, ROLE_CHECKSUM)),
        )

    def computes(self, row: int) -> bool:
        return any(self.fields(row))

    def _payload(self, row: int, data: bytes, can_id: int) -> bytes:
        """The bytes for this row's next frame, counter and checksum included."""
        return self._frames(row, data, can_id)()

    def _next_count(self, item: QTreeWidgetItem) -> int:
        with self._counting:
            sent = self._sent.get(item, 0)
            self._sent[item] = sent + 1
        return sent

    def _frames(self, row: int, data: bytes, can_id: int) -> Callable[[], bytes]:
        """What makes this row's frames: one frame per call.

        Every call advances the counter, because every call is a frame going
        out. A one-shot send of a counted message counts too -- a receiver
        does not know or care which button sent it, and a manual send that
        repeated the last value would be rejected like any other repeat.

        Everything it needs is taken from the row now, so that it can be
        called from python-can's sending thread, where the list must not be
        touched. An edit to the row restarts its task with a new one.
        """
        counter, checksum = self.fields(row)
        if counter is None and checksum is None:
            return lambda: data
        item = self.item(row)
        hook = None
        if checksum is not None and self.hooks is not None:
            name = item.text(COL_NAME) or item.data(0, ROLE_MESSAGE) or ""
            hooks = self.hooks
            # A maker's checksum is nobody's standard: the hook decides the
            # arithmetic, and the configuration still decides where it goes.
            hook = lambda frame: hooks.call("transmit", "checksum", name, can_id, frame)  # noqa: E731
        if (counter and counter.signal) or (checksum and checksum.signal):
            return self._frames_by_signal(row, data, counter, checksum, hook)

        def frame() -> bytes:
            # In two passes, so the hook is handed the same bytes the built-in
            # algorithms would see: the counter goes in first, and only then is
            # anybody asked what the checksum over them should be. Handing over
            # the payload as typed would be the very trap the ordering exists
            # to avoid, one layer further out.
            counted = tx_fields.apply(data, counter, None, sent=self._next_count(item))
            computed = hook(counted) if hook is not None else None
            return tx_fields.apply(counted, None, checksum, computed=computed)

        return frame

    def _frames_by_signal(
        self,
        row: int,
        data: bytes,
        counter: Counter | None,
        checksum: Checksum | None,
        hook: Callable[[bytes], int | None] | None,
    ) -> Callable[[], bytes]:
        """The frames for a row whose fields are named database signals.

        Re-encoded rather than patched. A signal is not necessarily
        byte-aligned -- it may be three bits straddling a byte boundary, and
        in either of the two bit-numbering conventions -- so there is no byte
        to poke. The database knows where the bits go; asking it twice is
        cheaper than reimplementing it once.

        Where the message is not in the database any more, or will not
        encode, the bytes already on the row are sent rather than nothing,
        and that is said once rather than once a frame.
        """
        item = self.item(row)
        message = self.dbc.message_by_name(item.data(0, ROLE_MESSAGE) or "")
        if message is None:
            self.ctx.warn(f"TX row {row + 1}: its message is not in the loaded database")
            return lambda: data
        values = self._child_values(item, names=True)
        counter_bits = _signal_bits(message, counter.signal) if counter else None
        checksum_bits = _signal_bits(message, checksum.signal) if checksum else None
        warned = False

        def frame() -> bytes:
            nonlocal warned
            try:
                return tx_fields.apply_signals(
                    lambda v: message.encode(v, padding=False, strict=False),
                    values,
                    counter,
                    checksum,
                    sent=self._next_count(item),
                    counter_bits=counter_bits,
                    hook=hook,
                    checksum_bits=checksum_bits,
                )
            except Exception as exc:  # a renamed signal, or one out of range
                if not warned:
                    warned = True
                    self.ctx.warn(f"TX {message.name}: {exc}")
                return data

        return frame

    def _mark_bytes(self, row: int) -> None:
        """Say on the message itself which of its bytes are computed.

        The Counter / checksum column says there is one; this shows where,
        on the bytes, which is where somebody is looking when they wonder why
        what they typed did not go out.
        """
        item = self.item(row)
        counter, checksum = self.fields(row)
        marks = None
        if counter is not None or checksum is not None:
            length = (sum(c in HEX_DIGITS for c in item.text(COL_DATA)) + 1) // 2
            by_signal = {}
            if item.data(0, ROLE_KIND) == "dbc":
                message = self.dbc.message_by_name(item.data(0, ROLE_MESSAGE) or "")
                if message is not None:
                    by_signal = {
                        "encode": lambda v: message.encode(v, padding=False, strict=False),
                        "values": self._child_values(item, names=True),
                        "bits": {s.name: s.length for s in message.signals},
                    }
            found = tx_fields.field_masks(length, counter, checksum, **by_signal)
            marks = found if any(any(mask) for mask in found) else None
        was_loading, self._loading = self._loading, True  # not an edit: nothing to save or resend
        item.setData(COL_DATA, ROLE_MARKS, marks)
        if item.data(0, ROLE_KIND) == "raw" or marks:
            item.setToolTip(COL_DATA, MARKS_TIP if marks else "")
        self._loading = was_loading

    def _mark_computed(self, row: int) -> None:
        """Grey out the signals a counter or checksum is going to overwrite.

        An expanded database row lists every signal as an editable value, and
        two of them may not be values at all: whatever is typed there is
        replaced as the frame is sent. A box that takes an edit and ignores
        it is a box that has lied, so these stop taking edits and say in the
        Counter / checksum column what they are instead.
        """
        item = self.item(row)
        counter, checksum = self.fields(row)
        computed = {}
        if counter is not None and counter.signal:
            computed[counter.signal] = "counter"
        if checksum is not None and checksum.signal:
            computed[checksum.signal] = checksum.algorithm
        message = (
            self.dbc.message_by_name(item.data(0, ROLE_MESSAGE) or "")
            if item.data(0, ROLE_KIND) == "dbc"
            else None
        )
        grey = self.palette().brush(QPalette.Disabled, QPalette.Text)
        for i in range(item.childCount()):
            child = item.child(i)
            label = computed.get(child.text(COL_NAME))
            child.setText(COL_FIELDS, label or "")
            if label:
                child.setFlags(child.flags() & ~Qt.ItemIsEditable)
                child.setForeground(COL_DATA, grey)
                child.setToolTip(COL_DATA, COMPUTED_TIP)
            else:
                child.setFlags(child.flags() | Qt.ItemIsEditable)
                child.setData(COL_DATA, Qt.ForegroundRole, None)
                child.setToolTip(COL_DATA, _choices_tip(message, child.text(COL_NAME)))

    def _clash(self, row: int) -> str | None:
        """Whether this row's counter and checksum would overwrite each other.

        Checked before sending as well as in the dialog, because a settings
        file written before the dialog refused this -- or edited by hand --
        should not quietly send frames with the counter stamped out of them.
        """
        return tx_fields.conflict(*self.fields(row))

    def _describe_fields(self, row: int) -> None:
        """Say on the message's row what is computed, briefly; in full on hover.

        Briefly is by position. A database signal's name on every message row
        made this the widest column in the pane; the name is in the tooltip,
        and on the signal's own row once the message is expanded.
        """
        item = self.item(row)
        counter, checksum = self.fields(row)
        message = (
            self.dbc.message_by_name(item.data(0, ROLE_MESSAGE) or "")
            if item.data(0, ROLE_KIND) == "dbc"
            else None
        )
        places = {s.name: (s.start, s.length) for s in message.signals} if message else {}
        was_loading, self._loading = self._loading, True  # not an edit
        item.setText(COL_FIELDS, tx_fields.describe(counter, checksum, places))
        item.setToolTip(COL_FIELDS, tx_fields.describe(counter, checksum))
        self._loading = was_loading

    def edit_fields(self, row: int) -> bool:
        """The dialog, for one row. True if something was changed."""
        try:
            can_id, data, _ext, _fd, _period = self._message(row)
        except ValueError:
            can_id, data = 0, b"\x00" * 8
        counter, checksum = self.fields(row)
        item = self.item(row)
        message = (
            self.dbc.message_by_name(item.data(0, ROLE_MESSAGE) or "")
            if item.data(0, ROLE_KIND) == "dbc"
            else None
        )
        extra = {}
        if message is not None:
            # Offered by name, and previewed through the database, so the
            # bytes on screen are the bytes the database will pack.
            extra = {
                "signals": [s.name for s in message.signals],
                "encode": lambda v: message.encode(v, padding=False, strict=False),
                "values": self._child_values(item, names=True),
                "bits": {s.name: s.length for s in message.signals},
            }
        dialog = TxFieldsDialog(
            self,
            data,
            counter,
            checksum,
            label=item.text(COL_NAME) or (message.name if message else f"{can_id:X}"),
            **extra,
        )
        if dialog.exec() != QDialog.Accepted:
            return False
        item.setData(0, ROLE_COUNTER, tx_fields.counter_to_dict(dialog.counter()))
        item.setData(0, ROLE_CHECKSUM, tx_fields.checksum_to_dict(dialog.checksum()))
        self._describe_fields(row)
        self._mark_computed(row)
        self._mark_bytes(row)
        # Restart it if it was running: which timer it belongs on has just
        # changed, and so has the payload.
        if self.item(row) in self._tasks:
            self._stop_row(row)
            self._start_row(row)
        self._save()
        return True

    @Slot()
    def edit_fields_selected(self) -> None:
        rows = sorted({r for i in self.tree.selectedItems() if (r := self._row_of(i)) is not None})
        if not rows:
            self.ctx.warn("TX: select a message first")
            return
        self.edit_fields(rows[0])

    # --- sending -----------------------------------------------------------------------
    def send_row(self, row: int) -> None:
        if not self._may_transmit():
            return
        if (clash := self._clash(row)) is not None:
            self.ctx.warn(f"TX row {row + 1}: {clash} -- not sent. See Counter / checksum...")
            return
        try:
            can_id, data, ext, fd, _ = self._message(row)
        except ValueError as exc:
            self.ctx.warn(f"TX {exc}")
            return
        self.bus.send(can_id, self._payload(row, data, can_id), extended=ext, fd=fd)

    @Slot()
    def send_selected(self) -> None:
        for row in self._selected_rows():
            self.send_row(row)

    def eventFilter(self, watched, event):
        """Space over the list ticks or unticks Cyclic on everything selected.

        Qt's own space toggles one checkbox, and only when the cursor happens
        to be in the Cyclic column. Selecting a run of rows and pressing space
        is how you start or stop a whole set of messages at once.
        """
        if watched is not self.tree or event.type() != QEvent.KeyPress:
            return super().eventFilter(watched, event)
        if event.key() == Qt.Key_Space and self._toggle_selected_cyclic():
            return True
        # Arrows come with the keypad modifier on some keyboards and systems.
        alt = event.modifiers() & ~Qt.KeypadModifier == Qt.AltModifier
        if alt and event.key() in (Qt.Key_Up, Qt.Key_Down):
            self.move_selected(-1 if event.key() == Qt.Key_Up else 1)
            return True
        return super().eventFilter(watched, event)

    def _toggle_selected_cyclic(self) -> bool:
        rows = self._selected_rows()
        if not rows:
            return False
        # One unticked row among them means "tick them all", so select-all then
        # space starts everything and pressing it again stops everything --
        # rather than inverting each row and leaving a mixture either way.
        state = (
            Qt.Checked
            if any(self.item(r).checkState(COL_CYCLIC) != Qt.Checked for r in rows)
            else Qt.Unchecked
        )
        for row in rows:
            if self.item(row).checkState(COL_CYCLIC) != state:
                # Not _set_cyclic: that suppresses the change so nothing starts.
                self.item(row).setCheckState(COL_CYCLIC, state)
        return True

    def _start_row(self, row: int) -> None:
        if not self._may_transmit():
            self._set_cyclic(row, False)
            return
        if (clash := self._clash(row)) is not None:
            self.ctx.warn(f"TX row {row + 1}: {clash} -- not started. See Counter / checksum...")
            self._set_cyclic(row, False)
            return
        try:
            can_id, data, ext, fd, period = self._message(row)
            if period <= 0:
                raise ValueError(f"row {row + 1}: period must be > 0 for cyclic")
        except ValueError as exc:
            self.ctx.warn(f"TX {exc}")
            self._set_cyclic(row, False)
            return
        stamp = None
        if self.computes(row):
            # Still python-can's task, which keeps time in a thread of its own,
            # but one that asks for each frame's bytes just before sending it:
            # a counter has to differ on every frame, and the adapter's own
            # cyclic task repeats fixed ones. Timed from the GUI's thread
            # instead, as it once was, a busy trace held frames back, and 20 ms
            # became 50.
            frames = self._frames(row, data, can_id)

            def stamp(msg: can.Message) -> None:
                payload = frames()
                msg.data = bytearray(payload)
                msg.dlc = len(payload)

        owner = self.item(row).text(COL_NAME) or f"0x{can_id:X}"
        task = self.bus.send_periodic(
            can_id,
            data,
            period,
            extended=ext,
            fd=fd,
            modifier=stamp,
            owner=f"CAN Transmit: {owner}",
        )
        if task is None:
            self._set_cyclic(row, False)
            return
        self._tasks[self.item(row)] = task

    def _stop_row(self, row: int) -> None:
        self._stop_item(self.item(row))

    def _stop_item(self, item: QTreeWidgetItem) -> None:
        task = self._tasks.pop(item, None)
        if task is None:
            return
        row = self.tree.indexOfTopLevelItem(item)
        if (why := stop_task(task)) is not None:
            # Said, never swallowed: where the adapter keeps the time, a task
            # that would not stop is a message still on the bus.
            self.ctx.error(
                f"TX row {row + 1}: its cyclic message could not be stopped ({why}). If the "
                "adapter times it itself it may still be sending: disconnect the channel, or "
                "unplug the adapter, to be sure."
            )

    def _set_cyclic(self, row: int, on: bool) -> None:
        self._loading = True
        self.item(row).setCheckState(COL_CYCLIC, Qt.Checked if on else Qt.Unchecked)
        self._loading = False

    @Slot()
    def _on_stop_all_pressed(self) -> None:
        """Stop this list, and ask for every other transmit pane to stop too.

        Its own first, so that pressing it does the obvious thing even where
        nothing is listening -- a transmit pane on its own in a test, or one
        built by a plugin.
        """
        self.stop_all()
        self.stop_all_requested.emit()

    def cyclic_count(self) -> int:
        """How many messages in this list are repeating right now."""
        return len(self._tasks)

    @Slot()
    def stop_all(self) -> None:
        """Stop everything repeating in *this* list."""
        for item in [*self._tasks]:
            self._stop_item(item)
            self._set_cyclic(self.tree.indexOfTopLevelItem(item), False)

    @Slot()
    def _on_disconnected(self) -> None:
        """The channel went, or another one was selected: stop what this list sent on it.

        Stopped here rather than left to the bus. A disconnect does stop the
        bus's own tasks, but the selection moving to another channel arrives
        the same way, and the channel left behind goes on -- with whatever
        was repeating on it still repeating and no row left to untick.
        """
        stopped = len(self._tasks)
        for item in [*self._tasks]:
            self._stop_item(item)
        for row in range(self.message_count()):
            self._set_cyclic(row, False)
        if stopped:
            self.ctx.log(
                f"CAN Transmit: {stopped} cyclic message(s) stopped, as "
                f"{self.bus.channel_name or 'the channel'} was disconnected or another "
                "channel was selected."
            )

    # --- edits ---------------------------------------------------------------------------
    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._loading:
            return
        row = self._row_of(item)
        if row is None:
            return
        if item.parent() is not None:  # a signal value changed
            # Shown with its name, however it was put in: typed as a number,
            # as a name, or picked.
            shown = with_its_name(item.text(COL_DATA), item.data(COL_DATA, ROLE_CHOICES))
            if column == COL_DATA and shown != item.text(COL_DATA):
                self._loading = True
                item.setText(COL_DATA, shown)
                self._loading = False
            self._encode_row(row)
        self._mark_bytes(row)  # the bytes may be a different length now
        if column == COL_CYCLIC and item.parent() is None:
            if item.checkState(COL_CYCLIC) == Qt.Checked:
                self._start_row(row)
            else:
                self._stop_row(row)
        elif self.item(row) in self._tasks:  # live edit of a running cyclic message
            self._stop_row(row)
            self._start_row(row)
        self._save()

    def _on_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.parent() is None and column not in editable_columns(item):
            row = self._row_of(item)
            if row is not None:
                self.send_row(row)

    # --- persistence ------------------------------------------------------------------------
    def _save(self) -> None:
        if not self._loading:
            self.ctx.settings.set(
                f"{self.key}.messages", [self._spec(r) for r in range(self.message_count())]
            )

    def _load(self) -> None:
        for spec in self.ctx.settings.get(f"{self.key}.messages", []):
            self.add_message(spec)

    @Slot()
    def refresh_sources(self) -> None:
        """Rebuild database / RPDO rows after a DBC or node configuration changes.

        What was repeating repeats again once the rows are rebuilt. A node's
        RPDOs are read again at every boot-up, so an NMT reset of a node --
        or a bootloader that announces itself -- rebuilt the list, and every
        cyclic message in it stopped with nothing said, the ones that had
        nothing to do with the node too.

        Not while a named value's menu is open: the row under it would be
        replaced, and what was chosen dropped. It is done when the menu closes.
        """
        specs = [self._spec(r) for r in range(self.message_count())]
        if not any(spec["kind"] in ("dbc", "rpdo") for spec in specs):
            return
        if self._delegate.choosing:
            self._refresh_waiting = True
            return
        # Only when a row would come out different: a boot-up reads the same
        # RPDOs again, and clearing the list for nothing took away whatever
        # was selected -- the row being chosen for Remove, for one.
        if all(self._shape(r) == self._source_shape(r) for r in range(self.message_count())):
            # The same rows, so only their bytes and identifiers again: an
            # RPDO can have moved to another COB-ID with the same mapping.
            for row in range(self.message_count()):
                if self.item(row).data(0, ROLE_KIND) in ("dbc", "rpdo"):
                    was = self.item(row).text(COL_ID)
                    self._encode_row(row)
                    if self.item(row) in self._tasks and self.item(row).text(COL_ID) != was:
                        self._stop_row(row)
                        self._start_row(row)
            return
        running = [r for r in range(self.message_count()) if self.item(r) in self._tasks]
        selected = self._selected_rows()
        # The rows are new items, but the same messages: their counters count on.
        with self._counting:
            sent = [self._sent.pop(self.item(r), 0) for r in range(self.message_count())]
        self.stop_all()
        self._loading = True
        self.tree.clear()
        self._loading = False
        for spec in specs:
            self.add_message(spec)
        with self._counting:
            for row, count in enumerate(sent[: self.message_count()]):
                if count:
                    self._sent[self.item(row)] = count
        for row in running:
            if row < self.message_count():
                self._set_cyclic(row, True)
                self._start_row(row)
        for row in selected:
            if row < self.message_count():
                self.item(row).setSelected(True)

    def _shape(self, row: int) -> tuple:
        """What a database or RPDO row is showing: its id and name, and each
        signal with its unit and named values. Nothing for a raw row."""
        item = self.item(row)
        if item.data(0, ROLE_KIND) not in ("dbc", "rpdo"):
            return ()
        children = []
        for i in range(item.childCount()):
            child = item.child(i)
            choices = child.data(COL_DATA, ROLE_CHOICES) or []
            children.append(
                (child.text(COL_NAME), child.text(COL_UNIT), tuple(tuple(c) for c in choices))
            )
        return (item.text(COL_NAME), item.text(COL_ID), item.text(COL_UNIT), tuple(children))

    def _source_shape(self, row: int) -> tuple:
        """What the same row would show if it were built again now."""
        item = self.item(row)
        kind = item.data(0, ROLE_KIND)
        if kind == "dbc":
            name = item.data(0, ROLE_MESSAGE) or ""
            msg = self.dbc.message_by_name(name)
            if msg is None:
                return (name, item.text(COL_ID), "not loaded", ())
            signals = tuple(
                (signal.name, signal.unit or "", tuple(_choices(signal))) for signal in msg.signals
            )
            return (name, id_text(msg.frame_id, msg.is_extended_frame), "", signals)
        if kind == "rpdo":
            node_id, number = item.data(0, ROLE_NODE), item.data(0, ROLE_PDO)
            entry = next((r for r in self.canopen.rpdos(node_id) if r[0] == number), None)
            label = f"node {node_id} {entry[1] if entry else f'RPDO{number}'}"
            if entry is None:
                return (label, item.text(COL_ID), "node not configured", ())
            tables = self.canopen.rpdo_choices(node_id, number)
            variables = tuple(
                (variable, "", tuple(sorted(tables.get(variable, {}).items())))
                for variable in entry[2]
            )
            return (label, item.text(COL_ID), "", variables)
        return ()

    def _refresh_if_waiting(self) -> None:
        if self._refresh_waiting:
            self._refresh_waiting = False
            self.refresh_sources()


def _signal_bits(message, name: str) -> int | None:
    """How many bits a named signal has, so a counter knows where to wrap.

    A placement knows it is a nibble; a signal does not say so itself, and a
    four-bit counter that counted to 255 would be rejected by the receiver at
    the sixteenth frame.
    """
    for signal in message.signals:
        if signal.name == name:
            return signal.length
    return None


def _choices_tip(message, name: str) -> str:
    """The "type a number or a name" tooltip, or nothing.

    Rebuilt rather than remembered, because a signal that stops being a
    computed field has to get its own tooltip back.
    """
    if message is None:
        return ""
    for signal in message.signals:
        if signal.name == name and signal.choices:
            return CHOICES_TIP
    return ""


def _choices(signal) -> list[tuple[int, str]]:
    """A signal's named values, in number order, as plain numbers and text."""
    return [(number, str(name)) for number, name in sorted((signal.choices or {}).items())]


def _default_value(signal) -> float:
    if signal.initial is not None:
        return signal.initial
    if signal.minimum is not None and signal.minimum > 0:
        return signal.minimum
    return 0


def _format(value) -> str:
    """Text for a signal value.

    A signal with a VAL_ table and a start value hands back cantools'
    NamedSignalValue -- "Run" rather than 1. It is not a str subclass and it
    cannot be formatted as a number, so a bare f"{value:g}" raises on any DBC
    that names its enumerations, which most real ones do.
    """
    if isinstance(value, (int, float)):
        return f"{value:g}"
    return str(value)
