# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""XCP pane: connect to a slave, load an A2L, read/write characteristics and
measurements, and stream measurements into the Plot via the signal hub; and,
on its Transfer tab, flash a file, read memory out, and have it summed."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, Slot
from PySide6.QtGui import QPalette, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pycangui.core import workspace_files
from pycangui.core.components import COMPONENTS
from pycangui.core.context import Context
from pycangui.ui import explain, folders, fonts, icons, keep_file, messages, seedkey_view
from pycangui.ui.buttons import SplitButton
from pycangui.ui.column_widths import ColumnWidths
from pycangui.ui.confirm import Confirmations
from pycangui.ui.file_watch import FileWatch
from pycangui.ui.persist import remember
from pycangui.ui.tick_cells import TickCells
from pycangui.ui.xcp_pages import PagesTab
from pycangui.ui.xcp_sets import SetActions
from pycangui.ui.xcp_table import TableWindow
from pycangui.ui.xcp_transfer import TransferTab
from pycangui.xcp import ID_NAMES, RESOURCE_CAL
from pycangui.xcp.manager import XcpManager

ROLE_NAME = Qt.UserRole
A2L_FILTER = "A2L (*.a2l);;All files (*)"
UNLOCK_TIP = (
    "GET_SEED and UNLOCK for the calibration resource, which most\n"
    "slaves want before a value can be written. The key comes from\n"
    "hooks/xcp.py::compute_key, and where that returns None, from\n"
    "the seed and key DLL chosen under the arrow."
)
A2L_MENU_TIP = (
    "The file the parameter names and the Transfer tab's areas come from:\n"
    "load one, read it again, or forget the one named beside this."
)
#: Where an A2L copied into the workspace was copied from, so that a newer
#: build of it is noticed and can be copied in again.
SOURCE_KEY = "xcp.a2l_source"
CHANGED_TITLE = "The A2L has changed"
CHANGED_TEXT = (
    "{name} has been changed on disk since it was loaded.\n"
    "\n"
    "Read it again? Parameters ticked for the plot, and curves and maps open\n"
    "as tables, are kept where the file still has them."
)

#: A big A2L takes seconds to read and longer to list. Nothing is shown for
#: one that is done inside this long, which is nearly all of them.
PROGRESS_AFTER_MS = 500
PROGRESS_STEPS = 1000
#: How much of the time is the reading, the rest being the listing: as
#: measured on an 18 MB file with 44,000 parameters.
READING_SHARE = 0.3
#: How many rows are listed between one report and the next.
ROWS_A_REPORT = 500


class _CancelledError(Exception):
    """Cancel was pressed while an A2L was being read."""


class _LoadProgress:
    """A box that says an A2L is being loaded, for one that takes a while.

    The loading is done on the window's own thread, so the box is what lets
    the window repaint while it goes on: each report is a moment in which it
    can. Modal for the same reason -- a window that repaints is one that
    takes clicks, and Load pressed again half way through a load is not
    something to find out about.

    Cancel is for the reading. Once the file is read it is the one in use,
    and the listing of it is carried through.
    """

    def __init__(self, parent: QWidget, name: str) -> None:
        self.box = QProgressDialog(f"Reading {name}...", "Cancel", 0, PROGRESS_STEPS, parent)
        self.box.setWindowTitle("Load A2L")
        self.box.setWindowModality(Qt.ApplicationModal)
        self.box.setMinimumDuration(PROGRESS_AFTER_MS)
        # Not closed by reaching the end: the end is said by done().
        self.box.setAutoClose(False)
        self.box.setAutoReset(False)
        self._name = name
        self._listing = False
        self.box.setValue(0)

    def reading(self, part: float) -> None:
        self.box.setValue(int(part * READING_SHARE * PROGRESS_STEPS))
        if self.box.wasCanceled():
            raise _CancelledError

    def listing(self, part: float) -> None:
        if not self._listing:
            self._listing = True
            self.box.setCancelButton(None)
            self.box.setLabelText(f"Listing {self._name}...")
        share = READING_SHARE + part * (1 - READING_SHARE)
        self.box.setValue(int(share * PROGRESS_STEPS))

    def done(self) -> None:
        self.box.reset()
        self.box.hide()
        self.box.deleteLater()


CONNECT_TIP = (
    "XCP CONNECT to the slave on the identifiers above.\n"
    "This is the XCP session, not the CAN channel."
)
NO_IDS_TIP = "Fill in the command and response identifiers first."
#: Said on both identifier boxes, because an empty box with no explanation
#: is a worse start than a wrong number: it has to say where the answer
#: comes from.
ID_TIP = (
    "The identifier the slave listens on, and the one it answers with.\n"
    "XCP calls them the command and response identifiers, CCP the CRO\n"
    "and the DTO. Neither protocol standardises a pair: they come from\n"
    "the A2L or from the supplier. The demo devices use 7A0/7A1 for XCP\n"
    "and 7B0/7B1 for CCP.\n"
    "\n"
    "Whether they are 11-bit or 29-bit is in how they are written: anything\n"
    "above 7FF is 29-bit, and so is an id written out in eight digits."
)
FIND_TIP = (
    "Ask every XCP slave on the bus which identifiers it is on (GET_SLAVE_ID),\n"
    "sent on the broadcast identifier the A2L gives, or one typed. The one\n"
    "found, or the one chosen of several, goes in the boxes."
)
FROM_A2L_TIP = (
    "Take the identifiers from the A2L, which gives them for XCP on CAN.\n"
    "Ticked, the two boxes show the A2L's and are not typed into; unticked,\n"
    "they are yours again. Only shown for an A2L that has them."
)
#: The column a plotted value's rate is chosen in: polled, or a DAQ event.
RATE_COLUMN = 6
RATE_TIP = (
    "How a value ticked for the plot is measured. Polled: pycangui asks for\n"
    "it ten times a second. An event: the ECU sends it itself, every time\n"
    "the event happens, with its own timestamp. Click to choose. Shown when\n"
    "the slave has DAQ lists; what they cannot hold is polled instead, and\n"
    "the log says why."
)
#: How a polled value's rate is shown.
POLLED = "polled"

GROUP_TIP = (
    "Show one of the A2L's GROUPs or FUNCTIONs: the file's own way of sorting\n"
    "its parameters, with the groups inside the one chosen. The filter box\n"
    "beside it narrows what is shown further."
)
LIMITS_TITLE = "Outside the A2L's limits"
LIMITS_TEXT = (
    "{name} is given limits of {lower:g} to {upper:g}{unit} by the A2L, and\n"
    "{value:g} is outside them.\n"
    "\n"
    "The limits are whoever wrote the A2L saying what the controller is meant\n"
    "to be given. Write {value:g} anyway?"
)


def is_extended(typed: str) -> bool:
    """Whether an id, as it is written, is a 29-bit one: above 7FF, or eight digits.

    The rule CAN Transmit and the ASCII Log have, in place of a tick box.
    """
    typed = typed.strip()
    try:
        return int(typed, 16) > 0x7FF or len(typed) == 8
    except ValueError:
        return False


def id_text(can_id: int, extended: bool) -> str:
    return f"{can_id:08X}" if extended else f"{can_id:03X}"


STATION_TIP = (
    "Which controller on these identifiers is being talked to. CCP\n"
    "addresses a station as well as a pair of ids, so several can share\n"
    "one pair and answer in turn. XCP has no such thing, so the box is\n"
    "only shown for a CCP engine."
)
SEED_KEY_TIP = (
    "The standard seed and key DLL, which is how an ECU's unlock algorithm\n"
    "ships. Used when hooks/xcp.py::compute_key returns None, so a hook\n"
    "always wins where there is one.\n"
    "\n"
    "The same DLL serves UDS SecurityAccess: one ECU ships one algorithm,\n"
    "and naming the file twice would be pycangui's filing system showing."
)
ENGINE_TIP = (
    "The XCP or CCP engine, which is a replaceable component. Add one of\n"
    "your own, or replace this one, with a file in the folder Tools > Open\n"
    "custom components folder opens."
)
#: Everything a row can be found by, worked out once when it is built.
ROLE_SEARCH = Qt.UserRole + 1


def _specs(kind: str):
    return COMPONENTS.specs(kind)


def _searchable(param) -> str:
    """What a row can be found by: name, kind, type, unit and address.

    The address in both shapes somebody might have it in -- a map file says
    0x1234, a spreadsheet says 4660 -- so neither has to be converted before
    it can be looked for.
    """
    return " ".join(
        str(part)
        for part in (
            param.name,
            param.kind,
            param.shape,
            param.datatype,
            param.unit,
            param.description,
            f"0x{param.address:x}",
            param.address,
        )
    ).lower()


def _kind(param) -> str:
    """MEAS or CHAR for a single value; what it is instead for anything else."""
    if param.kind == "CHARACTERISTIC" and param.shape != "VALUE":
        return param.shape
    return param.kind[:4]


def _type(param) -> str:
    """The data type, and for an array how many of it: ``UWORD[16]``, ``UBYTE[2][24]``.

    A curve or a map whose number of points is in the slave says ``[?]``
    until it has been read.
    """
    if param.is_table and param.readable and not param.sizes:
        return param.datatype + "[?]" * max(1, len(param.axes))
    if param.is_text:
        return f"{param.datatype}[{param.length}]"  # how much text fits
    if not param.is_array:
        return param.datatype
    return param.datatype + "".join(f"[{size}]" for size in param.sizes)


def _about(param) -> str:
    """A parameter's tooltip: what it is, where, and why it is not read if it is not."""
    lines = [param.description] if param.description else []
    where = f"0x{param.address:X}" + (f", extension {param.extension}" if param.extension else "")
    lines.append(where + (f", {param.datatype}" if param.datatype else ""))
    if param.is_table and param.readable:
        for axis in param.axes:
            how = {
                "STD_AXIS": "its points kept with it",
                "COM_AXIS": f"its points in {axis.points}",
                "FIX_AXIS": "fixed points, from the A2L",
                "CURVE_AXIS": f"places 0 to n - 1, normalised by the curve {axis.normalised_by}",
                "RES_AXIS": f"places 0 to n - 1, rescaled by {axis.normalised_by}",
            }.get(axis.attribute, axis.attribute)
            lines.append(f"{axis.letter} axis: {axis.input}, {how}")
        lines.append(
            "Double-click to open it as a table and read it.\n"
            "Expand the row to read, write or plot one value."
        )
    elif param.is_array:
        lines.append(
            f"{param.count} values. Double-click to read them all;\n"
            "expand the row to read, write or plot one."
        )
        if len(param.sizes) > 1:
            shape = " by ".join(str(size) for size in param.sizes)
            wrote = " ".join(str(size) for size in param.written)
            how = "column by column" if param.column_dir else "row by row"
            lines.append(
                f"{shape}, named in the order they are stored: the last index\n"
                f"changes fastest. The A2L gives the sizes as {wrote}, stored {how}."
            )
    if param.bit_mask:
        lines.append(f"Bit mask 0x{param.bit_mask:X}")
    if param.lower is not None and param.upper is not None:
        lines.append(f"{param.lower:g} to {param.upper:g}")
    if param.conversion is not None and not param.conversion.exact:
        lines.append(
            f"Shown raw: its conversion, {param.conversion.name} ({param.conversion.kind}),\n"
            "is not one pycangui works out."
        )
    if param.read_only:
        lines.append("Marked read-only in the A2L.")
    if param.unreadable:
        lines.append(f"Not read: {param.unreadable}.")
    return "\n".join(lines)


def _as_written(cfg: dict, key: str) -> str:
    """A saved identifier, written so that it says how wide it is.

    Saved while there was a 29-bit box, a short id could have the box ticked;
    that one is written out in eight digits, which is what the tick meant.
    """
    typed = str(cfg.get(key, "") or "")
    if cfg.get("ext") and not is_extended(typed):
        try:
            return id_text(int(typed, 16), True)
        except ValueError:
            pass
    return typed


class XcpView(QWidget):
    def __init__(
        self, manager: XcpManager, ctx: Context, confirm: Confirmations | None = None
    ) -> None:
        super().__init__()
        self.manager = manager
        self.ctx = ctx
        mono = fonts.mono()
        cfg = ctx.settings.get("xcp.config", {})

        # --- connection bar --------------------------------------------------
        # Empty until somebody says otherwise. XCP on CAN fixes no
        # identifiers, so any default here is a guess dressed up as a
        # setting: it would be sent to whatever happens to answer on it,
        # and it would label frames in the trace as XCP that are not.
        self.cmd_id = QLineEdit(_as_written(cfg, "cmd_id"))
        self.cmd_id.setAccessibleName("Tx ID")
        self.cmd_id.setPlaceholderText("none")
        self.cmd_id.setToolTip(ID_TIP)
        self.cmd_id.setFont(mono)
        self.cmd_id.setFixedWidth(fonts.width_for(self.cmd_id, "1FFFFFFF"))
        self.cmd_id.textChanged.connect(lambda _t: self._ids_changed())
        self.res_id = QLineEdit(_as_written(cfg, "res_id"))
        self.res_id.setAccessibleName("Rx ID")
        self.res_id.setPlaceholderText("none")
        self.res_id.setToolTip(ID_TIP)
        self.res_id.setFont(mono)
        self.res_id.setFixedWidth(fonts.width_for(self.res_id, "1FFFFFFF"))
        self.res_id.textChanged.connect(lambda _t: self._ids_changed())
        self.station = QLineEdit(str(cfg.get("station", "1")))
        self.station.setAccessibleName("Station")
        self.station.setToolTip(STATION_TIP)
        self.station.setFont(mono)
        self.station.setFixedWidth(fonts.width_for(self.station, "FFFF"))
        self.station_label = QLabel("Station")
        # No 29-bit box: how an identifier is written says how wide it is, as
        # it does in CAN Transmit. What is asked instead is whose identifiers
        # these are -- typed here, or the A2L's.
        self.from_a2l = QCheckBox("IDs from A2L")
        self.from_a2l.setToolTip(FROM_A2L_TIP)
        self.from_a2l.setChecked(bool(cfg.get("from_a2l", False)))
        self.from_a2l.toggled.connect(lambda _on: self._whose_ids())
        self.find_btn = icons.beside(QPushButton("Find"), icons.SEARCH)
        self.find_btn.setToolTip(FIND_TIP)
        self.find_btn.clicked.connect(lambda _checked=False: self._find())
        self.connect_btn = icons.beside(QPushButton("Connect"), icons.CONNECT)
        self.connect_btn.setCheckable(True)
        self.connect_btn.toggled.connect(self._toggle_connect)
        # Unlocking, and where the key for it comes from, in one button with
        # two parts. Pressing it unlocks, which is what is done every time;
        # the arrow beside it has the DLL, which is chosen once and was the
        # widest thing on the row.
        self.unlock_btn = SplitButton(
            "Unlock CAL", UNLOCK_TIP, lambda: self.manager.unlock(RESOURCE_CAL)
        )
        icons.beside(self.unlock_btn, icons.UNLOCK)
        icons.beside(
            self.unlock_btn.add(
                "Seed and key DLL...", SEED_KEY_TIP, lambda: seedkey_view.ask(self.ctx, self)
            ),
            icons.LOGIN,
        )
        self.engine_box = QComboBox()
        self.engine_box.setAccessibleName("Engine")
        self.engine_box.setToolTip(ENGINE_TIP)
        for spec in _specs("xcp"):
            self.engine_box.addItem(spec.name, spec.name)
            last = self.engine_box.count() - 1
            self.engine_box.setItemData(last, spec.description, Qt.ToolTipRole)
        index = self.engine_box.findData(manager.component_name)
        if index >= 0:
            self.engine_box.setCurrentIndex(index)
        self.engine_box.currentTextChanged.connect(manager.set_component)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Engine"))
        bar.addWidget(self.engine_box)
        bar.addWidget(QLabel("Tx ID"))
        bar.addWidget(self.cmd_id)
        bar.addWidget(QLabel("Rx ID"))
        bar.addWidget(self.res_id)
        bar.addWidget(self.station_label)
        bar.addWidget(self.station)
        bar.addWidget(self.from_a2l)
        bar.addWidget(self.find_btn)
        bar.addWidget(self.connect_btn)
        bar.addWidget(self.unlock_btn)
        # Which calibration page is in use, once it is known: shown only for a
        # slave that has pages, since for most it would say nothing.
        self.page_label = QLabel()
        self.page_label.setToolTip(
            "The calibration page in use. The Pages tab lists them, and\n"
            "switches the ECU and pycangui between them."
        )
        self.page_label.hide()
        bar.addWidget(self.page_label)
        bar.addStretch()

        # --- parameter tree -----------------------------------------------------
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Parameters")
        self.tree.setItemDelegate(TickCells(self.tree))
        self.tree.setHeaderLabels(["Parameter", "Kind", "Type", "Value", "Unit", "Plot", "Rate"])
        self.tree.headerItem().setToolTip(RATE_COLUMN, RATE_TIP)
        # Only for a slave with DAQ lists: anything else is polled, and a
        # column saying so on every row says nothing.
        self.tree.setColumnHidden(RATE_COLUMN, True)
        self.tree.itemClicked.connect(self._on_clicked)
        self.tree.setFont(mono)
        self.widths = ColumnWidths(self.tree, ctx.settings, "xcp")
        self.tree.itemDoubleClicked.connect(self._on_double_clicked)
        self.tree.itemExpanded.connect(self._fill)
        self.tree.itemChanged.connect(self._on_item_changed)
        self._items: dict[str, QTreeWidgetItem] = {}
        #: Told how far the listing of an A2L has got, while one is being
        #: loaded with the box up. See ``load_a2l``.
        self._listing_progress = None
        #: What each value last read as, to put back when a write is not gone through with.
        self._last: dict[str, str] = {}
        self._updating = False
        #: The curves and maps open as tables, by name.
        self._tables: dict[str, TableWindow] = {}

        read_btn = icons.beside(QPushButton("Read selected"), icons.READ)
        read_btn.setToolTip(
            "Read the selected measurements once. Tick Plot to keep reading\n"
            "them into the signal hub, where they can be plotted."
        )
        read_btn.clicked.connect(self._read_selected)
        # Storing the DAQ lists the ECU is sending in the slave, to be taken
        # up on connecting again, or sent by the slave from power-up. XCP only.
        self.daq_btn = QPushButton("DAQ")
        self.daq_btn.setToolTip(
            "Have the slave keep the DAQ lists it is sending, in its own\n"
            "memory, and take them up again on connecting."
        )
        daq_menu = QMenu(self.daq_btn)
        explain.in_menu(daq_menu)
        self.store_daq_action = icons.beside(daq_menu.addAction("Store in the slave"), icons.SAVE)
        self.store_daq_action.setToolTip(
            "Store the lists the ECU is sending. Connecting again starts them\n"
            "as they are, with the same values ticked, nothing set up afresh."
        )
        self.store_daq_action.triggered.connect(lambda _checked=False: manager.store_daq(False))
        self.resume_daq_action = icons.beside(
            daq_menu.addAction("Store and start at power-up"), icons.START
        )
        self.resume_daq_action.setToolTip(
            "Store the lists, and have the slave start them itself whenever it\n"
            "powers up, before anything connects: resume mode. Only for a\n"
            "slave that says it can."
        )
        self.resume_daq_action.triggered.connect(lambda _checked=False: manager.store_daq(True))
        self.clear_daq_action = icons.beside(daq_menu.addAction("Clear stored"), icons.CLEAR)
        self.clear_daq_action.setToolTip("Have the slave forget the DAQ lists stored in it.")
        self.clear_daq_action.triggered.connect(lambda _checked=False: manager.clear_stored_daq())
        daq_menu.aboutToShow.connect(self._daq_menu_shown)
        self.daq_btn.setMenu(daq_menu)
        manager.connected.connect(lambda _on: self._show_daq_btn())
        manager.daq_resumed.connect(self._on_daq_resumed)
        # An A2L from a real ECU runs to hundreds of parameters, and the one
        # wanted is known by name or by address. Same shape as the CANopen
        # pane's object filter, because it is the same problem.
        self.search = QLineEdit()
        self.search.setAccessibleName("Filter parameters")
        self.search.setPlaceholderText("filter parameters...")
        self.search.setToolTip(
            "Match on the name, the address, the type or the unit; several\n"
            "words must all match, and MEASUREMENT or CHARACTERISTIC narrows\n"
            "it to one kind. Nothing is discarded -- clearing the box brings\n"
            "the rest back."
        )
        self.search.textChanged.connect(lambda _t: self._apply_filter())
        # The file's own way of sorting its parameters: a GROUP or a FUNCTION,
        # with the groups inside it. Shown only for a file that has some.
        self.group_box = QComboBox()
        self.group_box.setAccessibleName("Group")
        self.group_box.setToolTip(GROUP_TIP)
        self.group_box.currentIndexChanged.connect(lambda _i: self._apply_filter())
        #: The parameters in the group chosen, or None for all of them.
        self._in_group: set[str] | None = None
        self.plotted_only = icons.beside(QPushButton("Plotted"), icons.PLOT)
        self.plotted_only.setCheckable(True)
        self.plotted_only.setToolTip(
            "Show only the parameters ticked for the plot, which is what a\n"
            "filter would otherwise hide while they went on being polled."
        )
        self.plotted_only.toggled.connect(lambda _on: self._apply_filter())
        # Which A2L the names came from, and the way to be rid of it. Without
        # this the file is remembered for ever with nothing on screen saying
        # which one it is, and a file that has moved can only be replaced.
        self.a2l_label = QLabel()
        # Loading one and being rid of it, under one button beside its name.
        # Load was on the row above, among the controls for the connection,
        # and Remove down here: two halves of one thing on two rows.
        self.a2l_btn = QPushButton("A2L")
        self.a2l_btn.setToolTip(A2L_MENU_TIP)
        a2l_menu = QMenu(self.a2l_btn)
        explain.in_menu(a2l_menu)
        load = icons.beside(a2l_menu.addAction("Load..."), icons.OPEN)
        load.setToolTip(
            "Read the measurements and characteristics out of an A2L, so they\n"
            "can be used by name and in physical units rather than by address."
        )
        load.triggered.connect(lambda _checked=False: self._load_a2l())
        self.reload_a2l_action = icons.beside(a2l_menu.addAction("Reload"), icons.RELOAD)
        self.reload_a2l_action.setToolTip(
            "Read the A2L again, after a new build has written it. One copied into\n"
            "the workspace is copied in again from where it came from, if that is\n"
            "still there. Ticks for the plot and open tables are kept."
        )
        self.reload_a2l_action.triggered.connect(lambda _checked=False: self.reload_a2l())
        self.remove_a2l_action = icons.beside(a2l_menu.addAction("Remove"), icons.REMOVE)
        self.remove_a2l_action.setToolTip(
            "Forget this A2L. The parameters go with it; the connection and\n"
            "the identifiers stay as they are."
        )
        self.remove_a2l_action.triggered.connect(lambda _checked=False: self._remove_a2l())
        # What GET_ID gives: the A2L file itself, where the slave holds it,
        # and what the slave says it is, kind by kind. XCP only.
        a2l_menu.addSeparator()
        self.fetch_a2l_action = icons.beside(
            a2l_menu.addAction("Load from the slave..."), icons.DOWNLOAD
        )
        self.fetch_a2l_action.setToolTip(
            "Upload the A2L the slave holds, with GET_ID, save it, and load it.\n"
            "Few slaves hold their own; one that does not says so."
        )
        self.fetch_a2l_action.triggered.connect(lambda _checked=False: self._fetch_a2l())
        self.ask_menu = a2l_menu.addMenu("Ask the slave")
        explain.in_menu(self.ask_menu)
        self.ask_menu.menuAction().setToolTip(
            "GET_ID: what the slave says it is, one kind at a time, in the output.\n"
            "Which kinds a slave answers is up to it."
        )
        for kind, name in ID_NAMES.items():
            action = self.ask_menu.addAction(name)
            action.triggered.connect(lambda _checked=False, k=kind: self.manager.identify(k))
        manager.a2l_fetched.connect(self._on_fetched)
        manager.connected.connect(lambda _on: self._show_get_id())
        #: Calibration sets, saved, loaded and compared: under the same button,
        #: since they are the A2L's characteristics.
        self.sets = SetActions(self, manager, a2l_menu, self._shown_names)
        self.a2l_btn.setMenu(a2l_menu)
        # Above the tabs, beside the connection: both tabs use the A2L, the
        # Parameters tab for its names and the Transfer tab for its areas.
        a2l_row = QHBoxLayout()
        a2l_row.addWidget(self.a2l_btn)
        a2l_row.addWidget(self.a2l_label, 1)
        row = QHBoxLayout()
        row.addWidget(self.group_box)
        row.addWidget(self.search, 1)
        row.addWidget(self.plotted_only)
        row.addWidget(read_btn)
        row.addWidget(self.daq_btn)

        self.output = QPlainTextEdit()
        self.output.setAccessibleName("XCP log")
        self.output.setReadOnly(True)
        self.output.setFont(mono)
        self.output.setMaximumBlockCount(1000)

        # The connection is above the tabs, as the UDS pane keeps its ECU:
        # both tabs talk to the slave it names, and the log below says what
        # either of them did.
        parameters = QWidget()
        parameters_layout = QVBoxLayout(parameters)
        parameters_layout.setContentsMargins(0, 0, 0, 0)
        parameters_layout.addLayout(row)
        parameters_layout.addWidget(self.tree, 1)
        self.transfer = TransferTab(manager, ctx, confirm or Confirmations(), self._append)
        self.tabs = QTabWidget()
        self.tabs.addTab(parameters, "Parameters")
        self.tabs.addTab(self.transfer, "Transfer")
        self.pages = PagesTab(manager, confirm or Confirmations())
        self.tabs.addTab(self.pages, "Pages")
        remember(ctx, "xcp.tab", self.tabs)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.addLayout(bar)
        layout.addLayout(a2l_row)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.output)

        manager.result.connect(self._append)
        manager.result.connect(ctx.events.announce)  # the answer to what was asked
        manager.connected.connect(self._on_connected)
        manager.a2l_loaded.connect(lambda _n: self._populate())
        manager.a2l_loaded.connect(lambda _n: self._show_a2l())
        manager.a2l_loaded.connect(lambda _n: self._whose_ids())
        manager.value.connect(self._on_value)
        manager.reshaped.connect(self._on_reshaped)
        #: Notices the A2L being changed on disk, and asks whether to read it again.
        self.watch = FileWatch(self)
        self.watch.changed.connect(self._a2l_changed)
        #: A change noticed while a transfer ran, asked about when it ends.
        self._change_waiting = ""
        manager.a2l_loaded.connect(lambda _n: self._watch_a2l())
        manager.transferring.connect(self._transfer_running)
        manager.text.connect(self._on_text)
        manager.paged.connect(self._on_paged)
        manager.events_known.connect(self._on_events)
        manager.connected.connect(lambda _on: self._ids_changed())
        manager.slaves_found.connect(self._on_found)
        self.engine_box.currentTextChanged.connect(lambda _n: self._engine_changed())
        ctx.pause.stop_all_requested.connect(self.stop_polling)
        if manager.a2l is not None:
            self._populate()
        self._show_a2l()
        self._watch_a2l()
        self._ids_changed()
        self._engine_changed()
        self._whose_ids()

    def stop_polling(self) -> None:
        """Stop all: every polled value unticked, as though by hand."""
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            for row in (item, *(item.child(c) for c in range(item.childCount()))):
                if row.checkState(5) == Qt.Checked:
                    row.setCheckState(5, Qt.Unchecked)  # and _on_item_changed tells the manager

    # --- connection -------------------------------------------------------------
    def _engine_changed(self) -> None:
        """Show what this engine needs and hide what it does not.

        A station box on an XCP pane is a box nobody can answer, and its
        absence on a CCP pane is a controller nobody can reach. The engine
        says which it is; the pane does not know the protocols.
        """
        wanted = self.manager.needs_station
        self.station.setVisible(wanted)
        self.station_label.setVisible(wanted)
        self.find_btn.setVisible(self.manager.protocol == "XCP")
        if hasattr(self, "ask_menu"):
            self._show_get_id()
        if hasattr(self, "daq_btn"):
            self._show_daq_btn()
        if hasattr(self, "from_a2l"):
            self._whose_ids()  # the A2L's are XCP's, and no use to a CCP engine

    # --- finding slaves ---------------------------------------------------------------
    def _find(self) -> None:
        """Ask which broadcast identifier to send GET_SLAVE_ID on: the A2L's,
        or the last one typed, offered."""
        ids = self._a2l_ids()
        if ids is not None and ids.broadcast_id is not None:
            offered = id_text(ids.broadcast_id, ids.extended)
        else:
            offered = str(self.ctx.settings.get("xcp.broadcast", ""))
        typed, ok = QInputDialog.getText(
            self, "Find XCP slaves", "Broadcast ID (hex):", text=offered
        )
        broadcast = self._id_of(typed)
        if not ok or broadcast is None:
            return
        self.ctx.settings.set("xcp.broadcast", typed.strip())
        self.manager.find_slaves(broadcast, is_extended(typed.strip()))

    @staticmethod
    def _id_of(typed: str) -> int | None:
        try:
            value = int(typed.strip(), 16)
        except ValueError:
            return None
        return value if 0 <= value <= 0x1FFFFFFF else None

    @Slot(object)
    def _on_found(self, found: list) -> None:
        """The slave found goes in the boxes; of several, the one chosen."""
        if not found or self.manager.is_connected:
            return
        chosen = found[0]
        if len(found) > 1:
            names = [
                f"command {id_text(f.command_id, f.extended)}, "
                f"response {id_text(f.response_id, f.extended)}"
                for f in found
            ]
            name, ok = QInputDialog.getItem(
                self, "Find XCP slaves", "Several slaves answered:", names, 0, False
            )
            if not ok:
                return
            chosen = found[names.index(name)]
        self.use_found(chosen)

    def use_found(self, found) -> None:
        """A found slave's identifiers in the boxes, typed rather than the A2L's."""
        self.from_a2l.setChecked(False)
        self.cmd_id.setText(id_text(found.command_id, found.extended))
        self.res_id.setText(id_text(found.response_id, found.extended))

    def _a2l_ids(self):
        """The identifiers the A2L gives, where it gives them and they are this engine's."""
        a2l = self.manager.a2l
        if a2l is None or a2l.xcp_on_can is None or self.manager.protocol != "XCP":
            return None
        return a2l.xcp_on_can

    def _whose_ids(self) -> None:
        """Show the A2L's identifiers in the boxes, or hand the boxes back.

        The tick box is only there for an A2L that has identifiers to give.
        One that has none leaves the boxes as they were, typed.
        """
        ids = self._a2l_ids()
        self.from_a2l.setVisible(ids is not None)
        using = ids is not None and self.from_a2l.isChecked()
        if using:
            self.cmd_id.setText(id_text(ids.command_id, ids.extended))
            self.res_id.setText(id_text(ids.response_id, ids.extended))
        for box in (self.cmd_id, self.res_id):
            box.setReadOnly(using)
            box.setEnabled(not using)

    def _ids_changed(self) -> None:
        """Connect is offered only once there is somewhere to connect to.

        Better than letting it be pressed and answering with an error: the
        button itself says what the pane is waiting for, and its tooltip
        says where the numbers come from.
        """
        ready = self._id(self.cmd_id) is not None and self._id(self.res_id) is not None
        self.connect_btn.setEnabled(ready or self.manager.is_connected)
        self.connect_btn.setToolTip(CONNECT_TIP if ready else NO_IDS_TIP)

    @staticmethod
    def _id(box: QLineEdit) -> int | None:
        """What is typed, as an identifier, or None while it is not one."""
        try:
            value = int(box.text().strip(), 16)
        except ValueError:
            return None
        return value if 0 <= value <= 0x1FFFFFFF else None

    def _config(self) -> None:
        # One width for the pair: a slave is not addressed on an 11-bit id
        # and answered on a 29-bit one, so either being 29-bit says both are.
        extended = is_extended(self.cmd_id.text()) or is_extended(self.res_id.text())
        self.manager.set_ids(int(self.cmd_id.text(), 16), int(self.res_id.text(), 16), extended)
        self.manager.set_station(int(self.station.text().strip() or "0", 16))
        self.ctx.settings.set(
            "xcp.config",
            {
                "cmd_id": self.cmd_id.text(),
                "res_id": self.res_id.text(),
                # Kept, for a pycangui from before the box went.
                "ext": extended,
                "from_a2l": self.from_a2l.isChecked(),
                "station": self.station.text(),
            },
        )

    @Slot(bool)
    def _toggle_connect(self, on: bool) -> None:
        if on:
            try:
                self._config()
            except ValueError as exc:
                self._append(f"XCP: bad id: {exc}")
                self.connect_btn.setChecked(False)
                return
            self.manager.connect_slave()
        else:
            self.manager.disconnect_slave()

    @Slot(bool)
    def _on_connected(self, on: bool) -> None:
        self.connect_btn.blockSignals(True)
        self.connect_btn.setChecked(on)
        self.connect_btn.setText("Disconnect" if on else "Connect")
        icons.beside(self.connect_btn, icons.DISCONNECT if on else icons.CONNECT)
        self.connect_btn.blockSignals(False)

    @Slot(object, object)
    def _on_paged(self, pages, active) -> None:
        self.page_label.setVisible(bool(active))
        if active:
            self.page_label.setText(f"Page: {self.manager.pages_on()}")

    def _show_daq_btn(self) -> None:
        """The DAQ menu: for a slave that can store, once connected."""
        self.daq_btn.setVisible(self.manager.can_store)
        self.daq_btn.setEnabled(self.manager.is_connected)

    def _daq_menu_shown(self) -> None:
        running = self.manager.daq_running
        self.store_daq_action.setEnabled(running)
        self.resume_daq_action.setEnabled(running and self.manager.can_resume)
        self.clear_daq_action.setEnabled(self.manager.is_connected)

    @Slot(object)
    def _on_daq_resumed(self, names) -> None:
        """Lists stored in the slave taken up: what they measure ticked, as
        the manager has it already, with the events they are on."""
        was_updating, self._updating = self._updating, True
        for name in names:
            item = self._items.get(name)
            if item is not None:
                item.setCheckState(5, Qt.Checked)
                item.setText(RATE_COLUMN, self._rate_text(name))
        self._updating = was_updating
        if self.plotted_only.isChecked():
            self._apply_filter()

    def _show_get_id(self) -> None:
        """GET_ID's menu items: for an XCP slave, once connected."""
        xcp = self.manager.protocol == "XCP"
        for action in (self.fetch_a2l_action, self.ask_menu.menuAction()):
            action.setVisible(xcp)
            action.setEnabled(self.manager.is_connected)

    def _fetch_a2l(self) -> None:
        path = folders.save_file(
            self, self.ctx, folders.A2L, "Save the slave's A2L as", A2L_FILTER, self.ctx.user_dir
        )
        if path:
            self.manager.fetch_a2l(path)

    @Slot(str)
    def _on_fetched(self, path: str) -> None:
        """The slave's A2L is saved: loaded as one chosen with Load would be."""
        self._use_a2l(path)

    def _load_a2l(self) -> None:
        path = folders.open_file(
            self, self.ctx, folders.A2L, "Load A2L", A2L_FILTER, self.ctx.user_dir
        )
        if path:
            self._use_a2l(path)

    def _use_a2l(self, path: str) -> None:
        value = keep_file.offer_and_load(self, self.ctx, path, workspace_files.A2L, self.load_a2l)
        if value is not None:
            self.ctx.settings.set("xcp.a2l", value)
            used = workspace_files.resolve(value, self.ctx.workspace_dir)
            if used.resolve() != Path(path).resolve():
                self.ctx.settings.set(SOURCE_KEY, str(Path(path).resolve()))
            else:
                self.ctx.settings.remove(SOURCE_KEY)
            self._watch_a2l()

    def _source(self) -> Path | None:
        """Where a copy in the workspace came from, while that is still there."""
        source = str(self.ctx.settings.get(SOURCE_KEY, "") or "")
        return Path(source) if source and Path(source).is_file() else None

    def _in_use(self) -> Path | None:
        remembered = str(self.ctx.settings.get("xcp.a2l", "") or "")
        if not remembered:
            return None
        return workspace_files.resolve(remembered, self.ctx.workspace_dir)

    def _watch_a2l(self) -> None:
        """Watch the A2L in use -- or for a copy, the file it was copied from,
        since the copy itself only changes when it is copied again."""
        if self.manager.a2l is None:
            self.watch.watch(None)
            return
        self.watch.watch(self._source() or self._in_use())

    def reload_a2l(self) -> bool:
        """Read the A2L in use again: copied in again first, where it is a copy
        and the file it came from is still there."""
        used, source = self._in_use(), self._source()
        if used is None:
            return False
        if source is not None and source.resolve() != used.resolve():
            try:
                shutil.copy2(source, used)
            except OSError as exc:
                self._append(f"A2L: {source} could not be copied in again: {exc}")
                return False
            self._append(f"A2L: copied in again from {source}")
        if not used.is_file():
            self._append(f"A2L: {used} is not there to read")
            return False
        loaded = self.load_a2l(str(used))
        self._show_a2l()
        return loaded

    def _a2l_changed(self, path: str) -> None:
        """The file has new contents: ask, unless a transfer is running, in which
        case ask when it has finished rather than in the middle of a flash."""
        if self.manager.is_transferring:
            self._change_waiting = path
            return
        answer = messages.question(
            self,
            CHANGED_TITLE,
            CHANGED_TEXT.format(name=Path(path).name),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer == QMessageBox.Yes:
            self.reload_a2l()
        else:
            self._append(f"A2L: {Path(path).name} has changed, and was not read again")

    @Slot(bool)
    def _transfer_running(self, on: bool) -> None:
        if not on and self._change_waiting:
            path, self._change_waiting = self._change_waiting, ""
            self._a2l_changed(path)

    def _show_a2l(self) -> None:
        """Name the A2L in use, or say there is none."""
        remembered = str(self.ctx.settings.get("xcp.a2l", "") or "")
        loaded = self.manager.a2l is not None
        if loaded:
            name = Path(self.manager.a2l.path).name if self.manager.a2l.path else "an A2L"
            self.a2l_label.setText(name)
        elif remembered:
            # Remembered and not loaded means it has moved or been deleted.
            # Named here as well as in the log, because this is where somebody
            # is when they wonder why the parameters have gone.
            self.a2l_label.setText(f"{Path(remembered).name} (missing)")
        else:
            self.a2l_label.setText("none loaded")
        source = self._source()
        self.a2l_label.setToolTip(
            remembered + (f"\ncopied from {source}, which is watched" if source else "")
        )
        self.remove_a2l_action.setEnabled(loaded or bool(remembered))
        self.reload_a2l_action.setEnabled(bool(remembered))

    def _remove_a2l(self) -> None:
        """Forget the A2L, whether or not the file is still where it was."""
        self.manager.clear_a2l()
        self.ctx.settings.remove("xcp.a2l")
        self.ctx.settings.remove(SOURCE_KEY)
        self.watch.watch(None)
        self._populate()
        self._show_a2l()
        self._append("A2L removed")

    # --- parameter tree --------------------------------------------------------------
    def load_a2l(self, path: str) -> bool:
        """Load an A2L, saying so if it takes a while. False if it was not loaded.

        Cancelled, or not readable, and the A2L there was is still the one in use.
        """
        progress = _LoadProgress(self, Path(path).name)
        self._listing_progress = progress.listing
        try:
            self.manager.load_a2l(path, progress.reading)
        except _CancelledError:
            self._append("A2L load cancelled")
            return False
        except Exception as exc:  # parser is best-effort
            self._append(f"A2L load failed: {exc}")
            return False
        finally:
            self._listing_progress = None
            progress.done()
        return True

    def _populate(self) -> None:
        # Tables of the A2L there was name what may not be in this one: closed,
        # and opened again below where this one still has them.
        open_tables = list(self._tables)
        for window in list(self._tables.values()):
            window.close()
        polled = set(self.manager.polled)
        self._updating = True
        self.tree.clear()
        self._items.clear()
        self._last.clear()
        a2l = self.manager.a2l
        if a2l is not None:
            grey = self.palette().brush(QPalette.Disabled, QPalette.Text)
            report, rows = self._listing_progress, len(a2l.parameters)
            for row, param in enumerate(a2l.parameters.values()):
                if report is not None and not row % ROWS_A_REPORT:
                    report(row / rows)
                item = QTreeWidgetItem([param.name, _kind(param), _type(param), "", param.unit, ""])
                item.setData(0, ROLE_NAME, param.name)
                item.setData(0, ROLE_SEARCH, _searchable(param))
                item.setToolTip(0, _about(param))
                if param.writable:
                    item.setFlags(item.flags() | Qt.ItemIsEditable)
                if param.is_array:
                    # Its values are rows of their own, made when the row is
                    # opened: a big file has a hundred thousand of them, and
                    # anybody looks at a handful.
                    item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                elif (param.is_table and param.readable) or param.is_text:
                    pass  # a table, read as one; or text, which is not plotted
                elif param.readable:
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                    # Still polled after the file was read again: ticked.
                    item.setCheckState(5, Qt.Checked if param.name in polled else Qt.Unchecked)
                    item.setText(RATE_COLUMN, self._rate_text(param.name))
                else:
                    # Listed, so the file is seen whole; grey, and nothing to
                    # tick, because there is nothing here that reads it.
                    # Why is in the cell, not only in a tooltip.
                    item.setText(
                        3, f"not read: {param.unreadable}" if param.unreadable else "not read"
                    )
                    for column in range(self.tree.columnCount()):
                        item.setForeground(column, grey)
                        item.setToolTip(column, _about(param))
                self.tree.addTopLevelItem(item)
                self._items[param.name] = item
        self._updating = False
        self._fill_groups()
        self._apply_filter()  # a new A2L arrives into whatever filter is set
        for name in open_tables:
            param = a2l.find(name) if a2l is not None else None
            if param is not None and param.is_table and param.readable:
                self.open_table(name)
                if self.manager.is_connected:
                    self.manager.read(name)

    def _fill_groups(self) -> None:
        """The GROUPs, then the FUNCTIONs, each indented under the one it is in."""
        self.group_box.blockSignals(True)
        self.group_box.clear()
        self.group_box.addItem("All parameters", "")
        a2l = self.manager.a2l
        if a2l is not None:
            for kind in ("GROUP", "FUNCTION"):
                listed = a2l.group_tree(kind)
                if listed:
                    self.group_box.insertSeparator(self.group_box.count())
                for depth, group in listed:
                    label = "    " * depth + group.name
                    if depth == 0 and kind == "FUNCTION":
                        label += " (function)"
                    self.group_box.addItem(label, group.name)
                    tip = group.description or group.name
                    self.group_box.setItemData(self.group_box.count() - 1, tip, Qt.ToolTipRole)
        self.group_box.setVisible(self.group_box.count() > 1)
        self.group_box.setCurrentIndex(0)
        self._in_group = None
        self.group_box.blockSignals(False)

    def _fill(self, item: QTreeWidgetItem) -> None:
        """Give an array's row a row for each of its values, the first time it is wanted."""
        a2l = self.manager.a2l
        array = a2l.find(item.data(0, ROLE_NAME) or "") if a2l is not None else None
        if array is None or not array.is_array or item.childCount():
            return
        was_updating, self._updating = self._updating, True
        for element in a2l.elements(array):
            child = QTreeWidgetItem(
                [element.name, _kind(element), element.datatype, "", element.unit, ""]
            )
            child.setData(0, ROLE_NAME, element.name)
            child.setToolTip(0, _about(element))
            flags = child.flags() | Qt.ItemIsUserCheckable
            child.setFlags(flags | Qt.ItemIsEditable if element.writable else flags)
            child.setCheckState(5, Qt.Unchecked)
            child.setText(RATE_COLUMN, self._rate_text(element.name))
            item.addChild(child)
            self._items[element.name] = child
        self._updating = was_updating

    def _apply_filter(self) -> None:
        """Hide what does not match. Nothing is unloaded and nothing is read."""
        needles = self.search.text().lower().split()
        polled_only = self.plotted_only.isChecked()
        chosen = self.group_box.currentData()
        a2l = self.manager.a2l
        self._in_group = a2l.members(chosen) if chosen and a2l is not None else None
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            # An array is plotted through its values, so it is one of those
            # being plotted when any of them is.
            plotted = item.checkState(5) == Qt.Checked or any(
                item.child(c).checkState(5) == Qt.Checked for c in range(item.childCount())
            )
            if polled_only and not plotted:
                item.setHidden(True)
                continue
            if self._in_group is not None and item.data(0, ROLE_NAME) not in self._in_group:
                item.setHidden(True)
                continue
            haystack = item.data(0, ROLE_SEARCH) or ""
            item.setHidden(not all(needle in haystack for needle in needles))

    def _on_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        name = item.data(0, ROLE_NAME)
        param = self.manager.a2l.find(name) if self.manager.a2l and name else None
        if param is not None and param.is_table and param.readable:
            self.open_table(name)
            self.manager.read(name)
            return
        if column != 3:
            self._read(item)

    def open_table(self, name: str) -> TableWindow:
        """A curve's, a map's or an AXIS_PTS's table: opened, or brought forward."""
        window = self._tables.get(name)
        if window is None:
            window = TableWindow(self.manager, name, self._within_limits_or_meant, self)
            window._last.update(self._last)
            window.build()
            window.destroyed.connect(lambda _o=None, n=name: self._tables.pop(n, None))
            self._tables[name] = window
        window.show()
        window.raise_()
        window.activateWindow()
        return window

    @Slot(str)
    def _on_reshaped(self, name: str) -> None:
        """A curve or a map now has its number of points: its row is made again."""
        item = self._items.get(name)
        param = self.manager.a2l.find(name) if self.manager.a2l else None
        if item is None or param is None:
            return
        was_updating, self._updating = self._updating, True
        for index in reversed(range(item.childCount())):
            child = item.takeChild(index)
            self._items.pop(child.data(0, ROLE_NAME), None)
        item.setText(2, _type(param))
        item.setToolTip(0, _about(param))
        if param.is_array:
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        self._updating = was_updating

    def _read(self, item: QTreeWidgetItem) -> None:
        """Read a row: one value, or every value of an array, into rows made for them."""
        self._fill(item)
        if item.childCount():
            item.setExpanded(True)
        self.manager.read(item.data(0, ROLE_NAME))

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating:
            return
        name = item.data(0, ROLE_NAME)
        if column == 3:
            if not self._within_limits_or_meant(name, item.text(3)):
                self._updating = True
                item.setText(3, self._last.get(name, ""))  # as it was: nothing was written
                self._updating = False
                return
            self.manager.write(name, item.text(3), beyond_limits=True)
        elif column == 5:
            self.manager.set_polled(name, item.checkState(5) == Qt.Checked)
            if self.plotted_only.isChecked():
                self._apply_filter()  # unticking one while showing only those

    # --- how each value is measured ----------------------------------------------------------
    def _rate_text(self, name: str) -> str:
        """The event a value is measured on, by name, or *polled*; nothing for
        a slave without DAQ."""
        if not self.manager.events:
            return ""
        return self.manager.rate_label(name) or POLLED

    def _shown_names(self) -> list[str]:
        """The parameters the list shows now, as filtered: by name."""
        return [
            item.data(0, ROLE_NAME)
            for i in range(self.tree.topLevelItemCount())
            if not (item := self.tree.topLevelItem(i)).isHidden()
        ]

    def _rows(self):
        """Every row with a tick, an array's values included."""
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            yield item
            for c in range(item.childCount()):
                yield item.child(c)

    @Slot(object)
    def _on_events(self, events) -> None:
        """The slave's DAQ events are known, or gone: the Rate column with them."""
        self.tree.setColumnHidden(RATE_COLUMN, not events)
        was_updating, self._updating = self._updating, True
        for row in self._rows():
            if row.flags() & Qt.ItemIsUserCheckable:
                row.setText(RATE_COLUMN, self._rate_text(row.data(0, ROLE_NAME) or ""))
        self._updating = was_updating

    def _on_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        """A click on a row's rate: choose polled or an event."""
        if column != RATE_COLUMN or not item.flags() & Qt.ItemIsUserCheckable:
            return
        name = item.data(0, ROLE_NAME) or ""
        rates = self.manager.rates_for(name)
        if not rates:
            return
        menu = QMenu(self)
        chosen = (self.manager.rate(name), self.manager.prescaler(name))
        for label, event, every in [(POLLED, None, 1), *rates]:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked((event, every) == chosen)
            action.setData([event, every])
        rect = self.tree.visualItemRect(item)
        left = self.tree.header().sectionViewportPosition(RATE_COLUMN)
        picked = menu.exec(self.tree.viewport().mapToGlobal(rect.bottomLeft() + QPoint(left, 0)))
        if picked is None:
            return
        event, every = picked.data()
        self.manager.set_rate(name, event, every)
        was_updating, self._updating = self._updating, True
        item.setText(RATE_COLUMN, self._rate_text(name))
        self._updating = was_updating

    def _within_limits_or_meant(self, name: str, text: str) -> bool:
        """Whether to go ahead with a write: it is inside the limits, or was agreed to.

        Asked every time and never remembered. The limits are the one thing
        in the file that says what the controller is meant to be given, and
        the next value outside them is a different mistake from this one.
        """
        outside = self.manager.beyond_limits(name, text)
        if outside is None:
            return True
        value, lower, upper = outside
        param = self.manager.a2l.find(name)
        unit = f" {param.unit}" if param is not None and param.unit else ""
        answer = messages.question(
            self,
            LIMITS_TITLE,
            LIMITS_TEXT.format(name=name, lower=lower, upper=upper, unit=unit, value=value),
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        return answer == QMessageBox.Yes

    def _read_selected(self) -> None:
        for item in self.tree.selectedItems():
            self._read(item)

    @Slot(str, float)
    def _on_value(self, name: str, value: float) -> None:
        item = self._items.get(name)
        if item is not None:
            # Put back as it was, not to False: a value can arrive while the
            # list is being filled, which is updating of its own.
            was_updating, self._updating = self._updating, True
            item.setText(3, self.manager.shown(name, value))
            self._updating = was_updating
        self._last[name] = self.manager.shown(name, value)

    @Slot(str, str)
    def _on_text(self, name: str, text: str) -> None:
        """Text read from, or written to, an ASCII characteristic."""
        item = self._items.get(name)
        if item is not None:
            was_updating, self._updating = self._updating, True
            item.setText(3, text)
            self._updating = was_updating
        self._last[name] = text

    @Slot(str)
    def _append(self, text: str) -> None:
        self.output.moveCursor(QTextCursor.End)
        self.output.appendPlainText(text)
        if text.startswith("XCP") or "A2L" in text:
            self.ctx.log(text)
