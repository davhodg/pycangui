# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""CANopen pane: node list with NMT control, object dictionary browser with
SDO read/write, live PDO values.

EDS selection flow when a node first appears:
    heartbeat -> identify (0x1018) -> hooks.canopen.eds_for_node
      -> remembered choice for this identity (settings "canopen.eds_map")
      -> an EDS in the user's eds folder (or bundled) whose DeviceInfo matches
      -> ask the user (file dialog, offer to remember)
"""

from __future__ import annotations

import csv
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QBrush
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pycangui import resources
from pycangui.canopen import NodeIdentity, find_eds, load_od, node_ids
from pycangui.canopen import emcy as emcy_mod
from pycangui.canopen.display import (
    Display,
    as_number,
    format_number,
    limits_text,
    out_of_range,
)
from pycangui.canopen.display import text as value_text
from pycangui.canopen.manager import (
    ADDED_BY_HAND,
    FOUND_BY_SCAN,
    NODE_STOPPED,
    NOT_CONNECTED,
    SCAN_TIMEOUT_S,
    STOPPED,
    CanopenManager,
    od_entries,
    settled,
    totals_text,
    type_name,
)
from pycangui.core import workspace_files
from pycangui.core.context import Context
from pycangui.core.events import ERROR, GOOD
from pycangui.core.hooks import Hooks
from pycangui.core.named_values import plain
from pycangui.custom_panes.model import CANOPEN
from pycangui.custom_panes.model import Field as PaneField
from pycangui.custom_panes.model import names as custom_names
from pycangui.custom_panes.polling import MAX_HZ, MIN_HZ, rate_text
from pycangui.custom_panes.source import FileSource
from pycangui.ui import (
    canopen_dbc,
    canopen_login,
    canopen_settings,
    edited_look,
    explain,
    folders,
    fonts,
    icons,
    keep_file,
    messages,
    pre_operational,
    text_colours,
)
from pycangui.ui.canopen_firmware import FirmwareTab
from pycangui.ui.canopen_log_view import CanopenLogView
from pycangui.ui.column_widths import ColumnWidths
from pycangui.ui.compare_view import CompareView, CompareWindow
from pycangui.ui.edit_columns import EditColumns
from pycangui.ui.faults_view import FaultsView
from pycangui.ui.lss_view import LssView
from pycangui.ui.od_poll import DEFAULT_HZ, DictionaryPoll
from pycangui.ui.pdo_view import PdoConfigView
from pycangui.ui.persist import remember
from pycangui.ui.wrap_row import WrapRow

#: The devices, by identity, whose EDS question was cancelled: not asked
#: again in this workspace until an EDS is loaded for one by hand.
EDS_DECLINED_KEY = "canopen.eds_declined"

ROLE_INDEX = Qt.UserRole
ROLE_SUB = Qt.UserRole + 1
#: The text a row is filtered on, built once when the tree is filled.
ROLE_SEARCH = Qt.UserRole + 2
#: On a node-list row that is a DCF or EDS rather than a node: its path.
ROLE_FILE = Qt.UserRole + 3
#: The files open in the list, reopened with the workspace.
FILES_KEY = "canopen.files"
READ_EDS_TIP = (
    "Read the EDS the selected node keeps in itself (object 0x1021), save\n"
    "it in the workspace's EDS folder and use it for the node. For a node\n"
    "with no EDS to hand. Few devices keep one; one that does not says so."
)
OPEN_FILE_TIP = (
    "Open a DCF or EDS as a row of the list, with no node and no bus needed:\n"
    "its object dictionary in the tree below, with the file's values -- or the\n"
    "EDS defaults where it has none -- to read and change. Changes stay in\n"
    "memory, tinted and in bold italics, until Save writes a DCF through the file's own text."
)

# --- columns of the object dictionary tree ---
COL_NAME = 1
COL_ACCESS = 3
COL_VALUE = 4
#: A tick against the objects worth coming back to. A real device offers
#: fifteen hundred of them and a job uses eight, so the list you build is
#: worth more than the search that built it -- and it is the shape a
#: user-composed pane will need later.
COL_BOOKMARK = 5
#: A tick against the objects to read over and over while *SDO poll* is on;
#: see od_poll.py. Its own column, apart from Bookmark: finding an object
#: again and sending a request for it a few times a second are not the same.
COL_POLL = 6
POLL_TICKED_TIP = (
    "Read the objects ticked in the Poll column over and over, on every node\n"
    "that has some, so their values follow the controller. Numbers go to\n"
    "Signals and Plot, to plot and export like any other signal.\n"
    "Held while pycangui's own traffic is paused, and stopped by Stop all."
)
POLL_HZ_TIP = (
    "How often to read them, at most. SDO reads are a request and an answer\n"
    "each, so the rate achieved, beside this, is often lower."
)
POLL_COLUMN_TIP = (
    "Tick an object to read it over and over while SDO poll is on.\n"
    "Kept per device, like the bookmarks."
)

# --- columns of the node list, which is a different tree with its own 5 ---
COL_LEVEL = 4  #: the access level held
COL_ERROR = 5  #: what the node's own error register says, when asked

# --- columns of the emergencies tree, which is a third one ---
COL_EMCY_DESCRIPTION = 2
COL_EMCY_STATE = 3
#: Arrivals kept across every node. Old enough to have scrolled past a
#: hundred times, and a tree of thousands is a tree nobody reads.
MOST_EMERGENCIES = 500
ALIVE_BRUSH = QBrush()  # an empty brush restores the theme's normal colour
NMT_TARGET_TIP = (
    "Send the NMT command to the selected node, or to every node (id 0)\n"
    "when none is selected. Click an empty part of the node list, or press\n"
    "Esc in it, to select none."
)
NMT_COMMANDS_UI = (
    ("Start (operational)", "OPERATIONAL"),
    ("Pre-operational", "PRE-OPERATIONAL"),
    ("Stop", "STOPPED"),
    ("Reset node", "RESET"),
    ("Reset communication", "RESET COMMUNICATION"),
)


NODE_MENU_TIP = "The selected node: who it is, and what it keeps when the power goes."
#: Why what is asked of a node over SDO is greyed, added to its tooltip.
WHY_LOST = "Node {node_id}'s heartbeat is lost: nothing can be asked of it until it is back."
WHY_STOPPED = (
    "Node {node_id} is STOPPED, and a node answers SDO only in PRE-OPERATIONAL or\n"
    "OPERATIONAL. NMT Start or Pre-operational, here or from the NMT master,\n"
    "brings it back."
)
#: The abort a node gives when it will not do it in the state it is in.
REFUSED_IN_STATE = "0x08000022"
#: What a node shows in place of a state until its heartbeat is heard.
NOT_HEARD = (ADDED_BY_HAND, FOUND_BY_SCAN)
#: The State column's tooltip for a node whose state cannot be seen.
NO_HEARTBEAT_TIP = (
    "This node has sent no heartbeat, so its NMT state cannot be seen:\n"
    "pycangui knows a node's state only from its heartbeat. With the\n"
    "heartbeat off (0x1017 is 0) it stays unknown -- the node may be\n"
    "Pre-operational or Operational. Nothing is changed on the node to find out."
)
REFUSED_WHY = (
    "The node refused in the state it is in. CiA 301 leaves which state to the "
    "device: many store only in PRE-OPERATIONAL, and a drive may also need its "
    "power stage off. Its NMT state is {state}."
)
ACCESS_MENU_TIP = (
    "Logging in to the selected node, and asking which access level is held.\n"
    "Double-clicking the node's Access column asks too."
)
EDS_MENU_TIP = "The file that says what the selected node's objects are."
DCF_MENU_TIP = (
    "The selected node's parameter values, to a file and from one; the\n"
    "selected file's changes, saved; and what is different between two of them."
)
SAVE_DCF_TIP = (
    "A new .dcf file: from the selected node, every parameter read from it;\n"
    "from the selected file, its values, and the list goes on with the new one."
)
SAVE_FILE_TIP = (
    "Write the changed values into the selected file, as a DCF, through its\n"
    "own text so its comments are kept. An EDS is saved under a new name."
)
DBC_MENU_TIP = "A CAN database (DBC) of the selected node or DCF, or of the whole network."
SELECTED_DBC_TIP = (
    "Write a CAN database (DBC) of the selected node, or of the selected DCF,\n"
    "made as the network's is, for this one alone. An EDS only suggests how a\n"
    "device is set up, so one is not offered."
)
NETWORK_DBC_TIP = (
    "Write a CAN database (DBC) of the network as its nodes are set up:\n"
    "each enabled PDO with its mapped objects, each heartbeat and emergency,\n"
    "and NMT, SYNC and TIME. From what was read from each node -- Read PDO\n"
    "config -- and from each DCF in the list; an EDS only suggests, so is\n"
    "not used. Units, scaling and named values come from the EDS or\n"
    "hooks/canopen.py::object_display, where they say. SDO and LSS are left\n"
    "out. Nothing is changed on any node."
)
READ_LEVEL_TIP = (
    "Ask the selected node which access level is held, through\nhooks/canopen.py::current_level."
)
ACCESS_COLUMN_TIP = "The access level held. Double-click a node's to ask it again."
IDENTIFY_TIP = (
    "Read 0x1018 and 0x1000 from the selected node: who it is, which is\n"
    "what an EDS is matched from. A node is identified once, when its row\n"
    "appears, so a reflashed one keeps what it said then until this is\n"
    "pressed -- and with automatic identification off in Settings, nothing\n"
    "has asked it at all."
)
TIME_PRODUCER_TIP = (
    "Send TIME (0x100) -- the date and time, for every node -- now and then\n"
    "repeatedly, at the period in Settings. Local time or UTC is chosen there."
)
SEND_TIME_TIP = "Send TIME (0x100) once: the date and time, for every node."
SYNC_TIP = (
    "Transmit SYNC (0x080), so synchronous PDOs are exchanged. How often\n"
    "is in Settings: a rate is a fact about the bus, agreed once, rather\n"
    "than a decision to take every time this is pressed."
)
CLOSE_FILE_TIP = "Take the file out of the list; asks first if it has changes not saved."
ADD_MENU_TIP = (
    "Put a row in the list: a node that has not been heard from, or a DCF\n"
    "or EDS file to look at and change with no node at all."
)
SCAN_TIP = (
    "Ask every node id in Settings... > Node ids whether a node is there, by\n"
    "reading its object 0x1000: finds nodes with their heartbeat off, held\n"
    "silent, or in a bootloader. Ids whose heartbeat is heard are skipped."
)
COMPARE_TIP = (
    "Compare two configurations side by side: a DCF or EDS file, or a node on\n"
    "the bus, against another. Opens with the node or file selected here on\n"
    "the left. Nothing is written."
)
REMOVE_NODE_TIP = (
    "Take the selected node out of the list: one added at the wrong id, or\n"
    "unplugged for good. A node still on the bus comes back with its next\n"
    "heartbeat, because it is there."
)


def _framed(name: str) -> tuple[QGroupBox, QHBoxLayout]:
    """A border round the controls for one service, with its name inside at the left.

    The border says where the group stops, which a gap in a row of buttons
    does not, and the name is said once for what is inside: the ticks in a
    frame named Producers are SYNC and TIME, with no "producer" each. The name is
    inside and not a heading above, because a heading is a line of height
    for every row that has one. It is the frame's own name as well, for
    something that reads the screen aloud.
    """
    frame = QGroupBox()
    frame.setAccessibleName(name)
    inside = QHBoxLayout(frame)
    inside.setContentsMargins(6, 2, 6, 2)
    inside.addWidget(QLabel(name))
    return frame, inside


#: The node right-click's items that have a standard icon.
NODE_MENU_ICONS = {
    "Identify": icons.IDENTIFY,
    "Read PDO config": icons.READ,
    "Store": icons.SAVE,
    "Restore defaults": icons.RESET,
    "Login...": icons.LOGIN,
    "Read access level": icons.READ,
    "Load EDS...": icons.OPEN,
    "Read EDS from node": icons.READ,
    "Save DCF...": icons.SAVE_AS,
    "Apply DCF...": icons.APPLY,
}


class _MenuButton(QPushButton):
    """A button that opens a short menu of things about one subject."""

    def __init__(self, text: str, tip: str) -> None:
        super().__init__(text)
        self.setToolTip(tip)
        menu = QMenu(self)
        explain.in_menu(menu)
        self.setMenu(menu)

    def add(self, text: str, tip: str, slot) -> QAction:
        action = self.menu().addAction(text)
        action.setToolTip(tip)
        action.triggered.connect(lambda _checked=False: slot())
        return action

    def follow(self) -> None:
        """Pressable while anything in the menu is: an open menu of nothing
        but grey is a click spent finding out."""
        self.setEnabled(any(action.isEnabled() for action in self.menu().actions()))


class _NodeList(QTreeWidget):
    """The node list, which can also have no node selected.

    A tree keeps its current row however it is clicked, and the first node
    heard is selected for you -- so once any node was listed, NMT could only
    ever go to one of them, never to all. A click on empty space, or Esc,
    selects none.
    """

    def mousePressEvent(self, event) -> None:
        if self.itemAt(event.position().toPoint()) is None:
            self.select_none()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape and self.currentItem() is not None:
            self.select_none()
            return
        super().keyPressEvent(event)

    def select_none(self) -> None:
        self.clearSelection()
        self.setCurrentItem(None)


class CanopenView(QWidget):
    #: A pane name (or "" for one not made yet) and the objects to put on it.
    add_to_custom_pane = Signal(str, object)

    def __init__(
        self,
        manager: CanopenManager,
        hooks: Hooks,
        ctx: Context,
        signals=None,
        now=None,
        confirm=None,
    ) -> None:
        super().__init__()
        self.manager = manager
        self.hooks = hooks
        self.ctx = ctx
        self._identities: dict[int, NodeIdentity] = {}
        #: The compare window, once it has been asked for. See ``compare``.
        self._compare_window: CompareWindow | None = None
        self._asked: set[str] = set()  # identity keys we already prompted for
        #: Which node the object tree currently holds. Not the node-list
        #: selection: the rows belong to whoever they were filled for, and
        #: a tick has to be recorded against that device and no other.
        self._od_node: int | None = None
        #: The files open in the node list, by path, and the one the tree holds.
        self._files: dict[str, FileSource] = {}
        self._od_file: FileSource | None = None
        self._updating = False  # guard against itemChanged during programmatic edits
        self._pdo_items: dict[tuple[str, str], QTreeWidgetItem] = {}
        #: Nodes whose heartbeat has stopped arriving. Still in the list,
        #: because they were there a moment ago and which one went is the
        #: news, but nothing can be asked of them until they are back.
        self._lost: set[int] = set()
        #: Nodes whose heartbeat says STOPPED: listed, and answering NMT, but
        #: not SDO. And those of them already said to refuse a read.
        self._stopped: set[int] = set()
        self._stopped_said: set[int] = set()
        #: The Emergencies tree, which is grouped: a row per node, and the
        #: arrivals under it. The flat list beside it is arrival order, which
        #: is what says which to drop when there are too many.
        self._emcy_nodes: dict[int, QTreeWidgetItem] = {}
        self._emcy_rows: list[QTreeWidgetItem] = []
        mono = fonts.mono()

        # --- nodes ---------------------------------------------------------
        self.nodes = _NodeList()
        text_colours.follow(self.nodes)
        self.nodes.setAccessibleName("Nodes")
        self.nodes.setHeaderLabels(["Node", "Name", "State", "EDS", "Access", "Error"])
        self.nodes.setRootIsDecorated(False)
        self.nodes.currentItemChanged.connect(self._on_node_selected)
        self.nodes.headerItem().setToolTip(COL_LEVEL, ACCESS_COLUMN_TIP)
        self.nodes.itemDoubleClicked.connect(self._on_node_double_clicked)
        self.nodes.setContextMenuPolicy(Qt.CustomContextMenu)
        self.nodes.customContextMenuRequested.connect(self._node_menu)
        # Under the list, because each is about the node highlighted in it.
        node_bar = WrapRow()
        # The two ways a row gets into the list, under one button: a node
        # that has not been heard from, or a file with no node at all.
        self.add_menu_btn = _MenuButton("Add / Open", ADD_MENU_TIP)
        added = self.add_menu_btn.add(
            "Add node...",
            "Put a node in the list that has not been heard from: heartbeat off,\n"
            "held in pre-operational, or sitting in its bootloader. It is\n"
            "identified straight away.",
            self._add_node,
        )
        icons.beside(added, icons.ADD)
        icons.beside(
            self.add_menu_btn.add("Scan for nodes...", SCAN_TIP, self.scan_for_nodes), icons.SEARCH
        )
        opened = self.add_menu_btn.add("Open DCF/EDS...", OPEN_FILE_TIP, self._open_file_dialog)
        icons.beside(opened, icons.OPEN)
        # A node or a file, whichever is selected: either way the row goes
        # from the list, so it is one button with one word on it, and its
        # tooltip says which of the two it will do.
        self.remove_btn = icons.beside(QPushButton("Remove"), icons.REMOVE)
        self.remove_btn.setToolTip(REMOVE_NODE_TIP)
        self.remove_btn.clicked.connect(self._remove_selected)
        # Under the list, each about the node highlighted in it. What is done
        # once to a node -- asking who it is, logging in, choosing its EDS,
        # saving its parameters -- is in a menu under a word for what it is
        # about. Ten buttons in two rows made the pane wider than a screen
        # once the text was large, and were ten things to read past on the way
        # to the one wanted; what is pressed all the time is still a button.
        self.node_menu_btn = _MenuButton("Node", NODE_MENU_TIP)
        identify = self.node_menu_btn.add("Identify", IDENTIFY_TIP, self._identify)
        icons.beside(identify, icons.IDENTIFY)
        store = self.node_menu_btn.add(
            "Store", "Save the node's parameters to non-volatile memory (0x1010)", self._store
        )
        restore = self.node_menu_btn.add(
            "Restore defaults", "Restore the node's default parameters (0x1011)", self._restore
        )
        # Login and Read access level are two halves of one question.
        self.access_menu_btn = _MenuButton("Access", ACCESS_MENU_TIP)
        login = self.access_menu_btn.add(
            "Login...",
            "Ask the selected node for an access level. CANopen has no standard\n"
            "login, so this is hooks/canopen.py::login, written for your device.",
            self._login,
        )
        read_level = self.access_menu_btn.add("Read access level", READ_LEVEL_TIP, self._read_level)
        icons.beside(login, icons.LOGIN)
        icons.beside(read_level, icons.READ)
        self.eds_menu_btn = _MenuButton("EDS", EDS_MENU_TIP)
        load_eds = self.eds_menu_btn.add(
            "Load EDS...",
            "Choose the EDS for the selected node by hand. Normally one is\n"
            "found by itself from the node's identity, or by\n"
            "hooks/canopen.py::eds_for_node.",
            self._load_eds_clicked,
        )
        read_eds = self.eds_menu_btn.add("Read EDS from node", READ_EDS_TIP, self._read_stored_eds)
        icons.beside(load_eds, icons.OPEN)
        icons.beside(read_eds, icons.READ)
        icons.beside(store, icons.SAVE)
        icons.beside(restore, icons.RESET)
        self.dcf_menu_btn = _MenuButton("DCF", DCF_MENU_TIP)
        # A new DCF of whichever is selected: what a node's parameters are, or
        # what a file in the list holds -- the file's Save as, in one entry.
        self.save_dcf_action = self.dcf_menu_btn.add(
            "Save DCF...", SAVE_DCF_TIP, self._save_dcf_of_selected
        )
        # The selected file's changes, into the file itself.
        self.save_file_action = self.dcf_menu_btn.add(
            "Save file", SAVE_FILE_TIP, lambda: self.save_file(self.selected_file())
        )
        icons.beside(self.save_dcf_action, icons.SAVE_AS)
        icons.beside(self.save_file_action, icons.SAVE)
        self.apply_dcf_action = apply_dcf = self.dcf_menu_btn.add(
            "Apply DCF...",
            "Write the parameter values from a .dcf file into the node",
            self._apply_dcf,
        )
        icons.beside(apply_dcf, icons.APPLY)
        self.dcf_menu_btn.menu().addSeparator()
        # For a node and for a file alike, so not one of the node's own.
        self.compare_action = self.dcf_menu_btn.add(
            "Compare...", COMPARE_TIP, lambda: self.compare()
        )
        icons.beside(self.compare_action, icons.COMPARE)
        # A database is made from what was read from a node or a DCF, not
        # asked of the node, so the selected one is offered whether or not it
        # answers -- and the network always, since it needs nothing selected.
        self.dbc_menu_btn = _MenuButton("DBC", DBC_MENU_TIP)
        self.selected_dbc_action = self.dbc_menu_btn.add(
            "Save node as DBC...", SELECTED_DBC_TIP, self.save_selected_dbc
        )
        self.network_dbc_action = self.dbc_menu_btn.add(
            "Save network as DBC...", NETWORK_DBC_TIP, self.save_network_dbc
        )
        icons.beside(self.selected_dbc_action, icons.EXPORT)
        icons.beside(self.network_dbc_action, icons.EXPORT)
        self._menu_buttons = [
            self.node_menu_btn,
            self.access_menu_btn,
            self.eds_menu_btn,
            self.dcf_menu_btn,
            self.dbc_menu_btn,
        ]
        self.read_pdos_btn = icons.beside(QPushButton("Read PDO config"), icons.READ)
        self.read_pdos_btn.setToolTip(
            "Read the selected node's PDO mapping, both directions, from the\n"
            "node itself. The EDS says how a node ships; this is how it is set\n"
            "up now, so Signals and Plot decode the TPDOs a remapped node\n"
            "actually sends, and CAN Transmit offers the RPDOs it receives."
        )
        self.read_pdos_btn.clicked.connect(self._read_pdos)
        node_bar.addWidget(self.read_pdos_btn)
        for button in self._menu_buttons:
            node_bar.addWidget(button)
        #: Everything under the list acts on the node highlighted in it, so
        #: with nothing highlighted there is nothing for them to act on. A
        #: button that looks pressable and then says "no node selected" is a
        #: worse way to find that out than a button that is plainly not.
        #: Buttons and menu entries alike: each has a text and can be enabled.
        self._node_buttons = [
            identify,
            login,
            read_level,
            load_eds,
            read_eds,
            self.read_pdos_btn,
            store,
            restore,
            apply_dcf,
        ]
        #: Loading an EDS asks the node nothing, so a stopped node can be given one.
        self._load_eds_action = load_eds
        #: Each one's own tooltip, to which why it is greyed is added.
        self._usual_tips = [
            (control, control.toolTip())
            for control in [*self._node_buttons, *self._menu_buttons, self.save_dcf_action]
        ]
        node_bar.addStretch()
        # Above the list: the network, and what changes who is on it. NMT and
        # SYNC are not about whichever row happens to be highlighted -- they
        # are services the whole bus hears, and NMT with no node selected
        # goes to every node on it. Add node is up here for the same reason:
        # it acts on the list rather than on a row of it.
        nmt_bar = WrapRow()
        nmt_bar.addWidget(self.add_menu_btn)
        nmt_bar.addWidget(self.remove_btn)
        nmt_bar.addSpacing(8)
        nmt_group, nmt_in = _framed("NMT")
        self.nmt_command = QComboBox()
        self.nmt_command.setAccessibleName("NMT command")
        for label, command in NMT_COMMANDS_UI:
            self.nmt_command.addItem(label, command)
        self.nmt_command.setToolTip("Command to send to the selected node (or to all nodes)")
        nmt_in.addWidget(self.nmt_command)
        # What is sent is said by the label and the command beside it, so
        # the button says only who it goes to: that is the selection's
        # doing, and a reset sent to every node is not the same thing as one
        # sent to one of them. It was "Send NMT to all nodes", a fifth of
        # the width of the pane.
        self.send_nmt = icons.beside(QPushButton(), icons.SEND)
        self.send_nmt.setToolTip(NMT_TARGET_TIP)
        self.send_nmt.clicked.connect(self._send_nmt)
        nmt_in.addWidget(self.send_nmt)
        nmt_bar.addWidget(nmt_group)
        self._show_nmt_target()
        nmt_bar.addSpacing(8)
        # A tick rather than a button that stays down. It is a state this
        # tool is in -- producing SYNC or not -- and the label no longer has
        # to change to say which, since a tick already says it.
        producers, producers_in = _framed("Producers")
        self.sync_btn = QCheckBox("SYNC")
        self.sync_btn.setToolTip(SYNC_TIP)
        self.sync_btn.toggled.connect(self._toggle_sync)
        producers_in.addWidget(self.sync_btn)
        # TIME beside it, always. It was there only once the settings said
        # so, to save two controls for the buses that never use it; in a
        # frame with SYNC it is one tick and one button, and a setting to
        # find and switch on before either appeared cost more than that.
        self.time_btn = QCheckBox("TIME")
        self.time_btn.setToolTip(TIME_PRODUCER_TIP)
        self.time_btn.toggled.connect(self._toggle_time)
        producers_in.addWidget(self.time_btn)
        self.send_time_btn = icons.beside(QPushButton("Send TIME"), icons.SEND)
        self.send_time_btn.setToolTip(SEND_TIME_TIP)
        self.send_time_btn.clicked.connect(self._send_time)
        producers_in.addWidget(self.send_time_btn)
        # Stop all ends both for good; a pause only holds them (the manager's).
        ctx.pause.stop_all_requested.connect(self.stop_producers)
        # And a scan running, which a pause does not hold: somebody started it.
        ctx.pause.stop_all_requested.connect(manager.stop_scan)
        nmt_bar.addWidget(producers)
        nmt_bar.addStretch()
        # What is set once rather than done lives on a dialog of its own: the
        # bar is for commands, and every setting beside them hid them further.
        settings_btn = icons.beside(QPushButton("Settings..."), icons.SETTINGS)
        settings_btn.setToolTip(
            "SDO timeout and retries for every node; and, per node, an SDO channel\n"
            "off the predefined one or a heartbeat timeout of its own."
        )
        settings_btn.clicked.connect(self._open_settings)
        nmt_bar.addWidget(settings_btn)
        # Whatever the workspace holds, before anything is asked of a node.
        canopen_settings.apply(manager, canopen_settings.load(ctx))

        self._offer_node_buttons()

        # --- object dictionary ---------------------------------------------
        self.od = QTreeWidget()
        self.od.setAccessibleName("Object dictionary")
        self.od.setHeaderLabels(["Index", "Name", "Type", "Access", "Value", "Bookmark", "Poll"])
        self.od.headerItem().setToolTip(COL_POLL, POLL_COLUMN_TIP)
        self.od.setFont(mono)
        self.od_widths = ColumnWidths(
            self.od, ctx.settings, "canopen.od", stretch=COL_VALUE, last_stretches=False
        )
        # A row is editable for its value, and only its value: the index,
        # name, type and access are what the EDS says, not settings.
        self.od.setItemDelegate(EditColumns([COL_VALUE], self.od))
        self.od.itemDoubleClicked.connect(self._on_od_double_clicked)
        self.od.itemChanged.connect(self._on_od_item_changed)
        # Several at once, because building a pane means picking the six
        # related parameters, and picking them one at a time is what a pane
        # exists to stop somebody doing.
        self.od.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.od.setContextMenuPolicy(Qt.CustomContextMenu)
        self.od.customContextMenuRequested.connect(self._od_menu)
        self.od.setToolTip(
            "Double-click an entry to read it from the node.\nEdit a value to write it back."
        )
        self.od_search = QLineEdit()
        self.od_search.setAccessibleName("Filter objects")
        self.od_search.setPlaceholderText("filter objects...")
        self.od_search.setToolTip(
            "Match on the index or the name; several words must all match.\n"
            "A record that matches shows its sub-indices, and nothing is\n"
            "discarded -- clearing the box brings the rest back."
        )
        self.od_search.textChanged.connect(lambda _t: self._apply_od_filter())
        self.bookmarked_only = QPushButton("Bookmarked")
        self.bookmarked_only.setCheckable(True)
        self.bookmarked_only.setToolTip(
            "Show only the objects ticked in the Bookmark column. Nothing is\n"
            "read because of it: a bookmark is for finding an object again.\n"
            "The list is kept per device, so the next controller of the same\n"
            "kind opens with the objects you were using on the last one."
        )
        self.bookmarked_only.toggled.connect(lambda _on: self._apply_od_filter())
        self.bookmarked_only.toggled.connect(
            lambda on: icons.beside(
                self.bookmarked_only, icons.BOOKMARKED if on else icons.BOOKMARK
            )
        )
        icons.beside(self.bookmarked_only, icons.BOOKMARK)

        od_bar = QHBoxLayout()
        od_bar.addWidget(QLabel("Object dictionary"))
        od_bar.addWidget(self.od_search, 1)
        od_bar.addWidget(self.bookmarked_only)

        # Polling the ticked objects: the tick, the rate and what it achieves,
        # on the bar beside Bookmarked, the tick's name saying what all three are.
        self.sdo_poll = DictionaryPoll(
            manager, ctx.settings, self._bookmark_key, signals=signals, now=now, parent=self
        )
        self.poll_ticked = QCheckBox("SDO poll")
        self.poll_ticked.setToolTip(POLL_TICKED_TIP)
        self.poll_ticked.toggled.connect(self._on_poll_ticked)
        self.poll_hz = QDoubleSpinBox()
        self.poll_hz.setRange(MIN_HZ, MAX_HZ)
        self.poll_hz.setDecimals(2)
        self.poll_hz.setSingleStep(0.5)
        self.poll_hz.setSuffix(" Hz")
        self.poll_hz.setToolTip(POLL_HZ_TIP)
        self.poll_hz.setAccessibleName("SDO poll rate")
        remember(ctx, "canopen.poll_hz", self.poll_hz, DEFAULT_HZ)
        self.poll_hz.valueChanged.connect(self.sdo_poll.set_rate)
        self.sdo_poll.set_rate(self.poll_hz.value())
        self.poll_rate = QLabel("")
        self.poll_rate.setAccessibleName("SDO poll rate achieved")
        self.poll_rate.setToolTip("The rate the ticked objects are actually being read at.")
        self.sdo_poll.rate.connect(
            lambda asked, got, running, paused: self.poll_rate.setText(
                rate_text(asked, got, running, paused)
            )
        )
        for widget in (self.poll_ticked, self.poll_hz, self.poll_rate):
            od_bar.addWidget(widget)
        self.sdo_poll.set_paused(ctx.pause.paused)
        ctx.pause.changed.connect(self.sdo_poll.set_paused)
        ctx.pause.stop_all_requested.connect(lambda: self.poll_ticked.setChecked(False))
        #: Objects whose polled reads are failing, so it is said once and not
        #: a few times a second: (node, index, sub).
        self._poll_failing: set[tuple[int, int, int]] = set()
        read_all = icons.beside(QPushButton("Read all"), icons.READ)
        read_all.setToolTip(
            "Read every readable entry in the dictionary, one SDO at a time.\n"
            "It can take a while on a large node."
        )
        read_all.clicked.connect(self._read_all)
        self.read_all_btn = read_all
        od_bar.addWidget(read_all)
        # In place of the button while it runs: how far, and a way to stop.
        # In the bar rather than a box over the tree, because watching the
        # values arrive is half of what Read all is for.
        self.read_bar = QProgressBar()
        self.read_bar.setFormat("%v of %m")
        self.read_bar.setMaximumWidth(220)
        self.stop_read_btn = icons.beside(QPushButton("Stop"), icons.STOP)
        self.stop_read_btn.setToolTip("Stop reading after the object in hand")
        self.stop_read_btn.clicked.connect(manager.stop_batch)
        for running in (self.read_bar, self.stop_read_btn):
            od_bar.addWidget(running)
            running.hide()

        # --- PDOs -----------------------------------------------------------
        self.pdos = QTreeWidget()
        self.pdos.setAccessibleName("PDOs")
        # Direction last: the widths saved for the columns before it still fit.
        self.pdos.setHeaderLabels(["PDO / variable", "Value", "Count", "Rate", "Direction"])
        self.pdos.setFont(mono)
        self.pdos_widths = ColumnWidths(self.pdos, ctx.settings, "canopen.pdos")

        # --- layout -----------------------------------------------------------
        top = QWidget()
        top_l = QVBoxLayout(top)
        top_l.setContentsMargins(0, 0, 0, 0)
        # The list is the dividing line. Above it, what is done to the
        # network: NMT and SYNC are services the whole bus hears, and
        # Settings belongs with them. Below it, everything that acts on the
        # node highlighted in it -- two rows of those, because nine buttons
        # on one line is wider than a docked pane.
        top_l.addWidget(nmt_bar)
        top_l.addWidget(self.nodes)
        top_l.addWidget(node_bar)
        objects = QWidget()
        objects_l = QVBoxLayout(objects)
        objects_l.setContentsMargins(0, 0, 0, 0)
        objects_l.addLayout(od_bar)
        objects_l.addWidget(self.od)
        self.pdo_config = PdoConfigView(manager, ctx)
        self.pdo_config.save_requested.connect(lambda: self.save_file(self.selected_file()))
        # One tab each, rather than the dictionary above a strip of tabs.
        # The dictionary, the live PDOs and LSS all want the height, and
        # sharing it between them left every one of them too short to read.
        bottom = QTabWidget()
        bottom.addTab(objects, "Object dictionary")
        live = QWidget()
        live_l = QVBoxLayout(live)
        live_l.setContentsMargins(0, 0, 0, 0)
        live_l.addWidget(self.pdos)
        self._pdo_counts: dict[str, int] = {}
        self._pdo_last: dict[str, tuple[int, float]] = {}  # name -> (count, when)
        self._pdo_rate_timer = QTimer(self, interval=500, timeout=self._refresh_pdo_rates)
        self._pdo_rate_timer.start()
        pdo_bar = QHBoxLayout()
        pdo_bar.addStretch()
        clear_pdos = icons.beside(QPushButton("Clear"), icons.CLEAR)
        clear_pdos.setToolTip("Forget the counts and rates collected so far")
        clear_pdos.clicked.connect(self.clear_live_pdos)
        pdo_bar.addWidget(clear_pdos)
        live_l.addLayout(pdo_bar)
        bottom.addTab(live, "Live PDOs")
        bottom.addTab(self.pdo_config, "PDO configuration")

        self.emcy = QTreeWidget()
        text_colours.follow(self.emcy)
        self.emcy.setAccessibleName("Emergencies")
        self.emcy.setHeaderLabels(
            ["Time / node", "Code", "Description", "State", "Register", "Data", "Manufacturer"]
        )
        # A row per node with its emergencies under it, rather than one flat
        # arrival log. An arrival log answers "what happened"; somebody with
        # a machine that will not run is asking "what is still wrong", and
        # that question is per node.
        self.emcy.setRootIsDecorated(True)
        self.emcy.setFont(mono)
        self.emcy_widths = ColumnWidths(self.emcy, ctx.settings, "canopen.emcy")
        emcy_box = QWidget()
        emcy_l = QVBoxLayout(emcy_box)
        emcy_l.setContentsMargins(0, 0, 0, 0)
        emcy_l.addWidget(self.emcy)
        self.emcy.setToolTip(
            "Emergencies as the nodes report them (CiA 301).\n"
            "The five manufacturer bytes mean whatever the maker says they do,\n"
            "so they are decoded by hooks/canopen.py::emcy_manufacturer."
        )
        emcy_bar = QHBoxLayout()
        emcy_bar.addStretch()
        save_emcy = icons.beside(QPushButton("Save..."), icons.SAVE_AS)
        save_emcy.setToolTip(
            "Write what has arrived to a CSV file, each emergency with what it\n"
            "is now: active, or cleared by a later reset from the same node."
        )
        save_emcy.clicked.connect(self._save_emergencies)
        emcy_bar.addWidget(save_emcy)
        clear_emcy = icons.beside(QPushButton("Clear"), icons.CLEAR)
        clear_emcy.setToolTip(
            "Empty this list. It is pycangui's record of what it heard, so this\n"
            "does not touch what the nodes themselves kept -- see the Faults tab."
        )
        clear_emcy.clicked.connect(self.clear_emergencies)
        emcy_bar.addWidget(clear_emcy)
        emcy_l.addLayout(emcy_bar)
        self.emcy_tab_index = bottom.addTab(emcy_box, "Emergencies")
        # Beside the arrival log rather than in it: one holds what was
        # broadcast while pycangui was listening, the other what the node
        # says when asked. Plugging in after a fault is the case that needs
        # both.
        self.faults = FaultsView(manager, ctx)
        bottom.addTab(self.faults, "Faults")
        self.lss = LssView(manager, ctx)
        bottom.addTab(self.lss, "LSS")
        # A program downloaded to the node selected above: CiA 302-3, or the
        # maker's own sequence from the firmware hooks.
        self.firmware = FirmwareTab(manager, hooks, ctx, self.selected_node, confirm)
        bottom.addTab(self.firmware, "Firmware")
        self.log = CanopenLogView(manager, ctx, self.selected_node)
        bottom.addTab(self.log, "CANopen log")
        self.bottom_tabs = bottom
        splitter = QSplitter(Qt.Vertical)
        for w, stretch in ((top, 1), (bottom, 4)):
            splitter.addWidget(w)
            splitter.setStretchFactor(splitter.count() - 1, stretch)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.addWidget(splitter)

        # --- wiring ------------------------------------------------------------
        manager.node_seen.connect(self.on_node_seen)
        manager.access_level.connect(self.on_access_level)
        manager.node_lost.connect(self.on_node_lost)
        manager.scan_progress.connect(self._on_scan_progress)
        manager.scan_finished.connect(self._on_scan_finished)
        manager.parameters_done.connect(self._on_parameters_done)
        manager.node_back.connect(self.on_node_back)
        manager.identified.connect(self.on_identified)
        manager.eds_loaded.connect(self.on_eds_loaded)
        manager.stored_eds.connect(self._on_stored_eds)
        manager.stored_eds_progress.connect(self._on_stored_eds_progress)
        manager.stored_eds_failed.connect(self._on_stored_eds_failed)
        manager.sdo_result.connect(self.on_sdo_result)
        manager.sdo_progress.connect(self._on_sdo_progress)
        manager.read_progress.connect(self._on_read_progress)
        manager.read_finished.connect(self._on_read_finished)
        manager.dcf_progress.connect(self._on_dcf_progress)
        manager.dcf_finished.connect(self._on_dcf_finished)
        manager.pdo_update.connect(self.on_pdo_update)
        manager.fault_state.connect(self.on_fault_state)
        manager.emcy.connect(manager.remember_emcy)
        manager.emcy.connect(self.on_emcy)
        manager.message.connect(ctx.log)
        manager._bus.disconnected.connect(self.clear)
        self.reopen_files()

    # --- node list -------------------------------------------------------------
    def _node_item(self, node_id: int) -> QTreeWidgetItem | None:
        for i in range(self.nodes.topLevelItemCount()):
            item = self.nodes.topLevelItem(i)
            if item.data(0, ROLE_INDEX) == node_id:
                return item
        return None

    def compare(self) -> CompareView:
        """Open the compare window with what is selected here on its left.

        A window of this pane's own, there while it is wanted: not a pane, so
        not in the View menu and not part of the arrangement that is saved.
        The one there is comes to the front again; what its two sides were
        set to is remembered between times. With nothing selected it opens
        all the same: both sides can be chosen there, and two files need no
        node at all.
        """
        if self._compare_window is None:
            self._compare_window = CompareWindow(self.manager, self.ctx, self)
        source = self.selected_file()
        self._compare_window.view.start_with(
            None if source is not None else self.selected_node(),
            str(source.path) if source is not None else "",
        )
        self._compare_window.show()
        self._compare_window.raise_()
        self._compare_window.activateWindow()
        return self._compare_window.view

    def selected_node(self) -> int | None:
        item = self.nodes.currentItem()
        return None if item is None else item.data(0, ROLE_INDEX)

    def selected_file(self) -> FileSource | None:
        """The DCF or EDS on the selected row, if the row is a file rather than a node."""
        item = self.nodes.currentItem()
        path = None if item is None else item.data(0, ROLE_FILE)
        return self._files.get(path) if path else None

    # --- a DCF or EDS as a row of the list ----------------------------------------------
    def _open_file_dialog(self) -> None:
        path = folders.open_file(
            self,
            self.ctx,
            folders.EDS,
            "Open a device configuration",
            "Device configuration (*.dcf *.eds);;All files (*)",
            self.ctx.eds_dir,
        )
        if path:
            self.open_file(path)

    def open_file(self, path: str | Path, select: bool = True) -> FileSource | None:
        """Put a DCF or EDS in the list and, by default, show it in the tree."""
        key = str(Path(path).resolve())
        if key not in self._files:
            if not Path(key).is_file():
                self.ctx.warn(f"Configuration file not found: {path}")
                return None
            source = FileSource(key, hooks=self.hooks)
            if source.object_dictionary is None:
                self.ctx.warn(f"{Path(key).name}: not a DCF or EDS pycangui can read")
                return None
            self._files[key] = source
            self.manager.check_file(key)
            item = QTreeWidgetItem(["File", source.label, "", Path(key).name])
            item.setData(0, ROLE_FILE, key)
            item.setToolTip(3, key)
            self.nodes.addTopLevelItem(item)
            source.modified.connect(lambda _on, s=source: self._show_file_state(s))
            source.value.connect(
                lambda key, raw, error, s=source: self._on_file_value(s, *key, raw, error)
            )
            self._show_file_state(source)
            self._remember_files()
        if select:
            self.nodes.setCurrentItem(self._file_item(self._files[key]))
        return self._files[key]

    def _file_item(self, source: FileSource) -> QTreeWidgetItem | None:
        for i in range(self.nodes.topLevelItemCount()):
            item = self.nodes.topLevelItem(i)
            if item.data(0, ROLE_FILE) and self._files.get(item.data(0, ROLE_FILE)) is source:
                return item
        return None

    def _show_file_state(self, source: FileSource) -> None:
        if (item := self._file_item(source)) is not None:
            item.setText(1, source.label)
            item.setText(2, "edited" if source.unsaved else "offline")
        if source is self.selected_file():
            self._offer_file_actions()
            self.pdo_config.offer_save()

    def _remember_files(self) -> None:
        self.ctx.settings.set(FILES_KEY, [str(s.path) for s in self._files.values()])

    def reopen_files(self) -> None:
        """The files open when the workspace was last closed, those still there."""
        for path in self.ctx.settings.get(FILES_KEY, []) or []:
            if Path(path).is_file():
                self.open_file(path, select=False)

    def save_file(self, source: FileSource | None) -> bool:
        """Write the file's changes. False if they were not written."""
        if source is None:
            return True
        if source.needs_new_name:
            return self.save_file_as(source)
        return self._save_file_to(source, None)

    def save_file_as(self, source: FileSource | None) -> bool:
        if source is None:
            return True
        path = folders.save_file(
            self,
            self.ctx,
            folders.EDS,
            "Save configuration as",
            "Device configuration (*.dcf);;All files (*)",
            self.ctx.eds_dir,
            suggested=source.path.stem + ".dcf",
        )
        return bool(path) and self._save_file_to(source, path)

    def _save_file_to(self, source: FileSource, path: str | None) -> bool:
        old = next((k for k, s in self._files.items() if s is source), None)
        item = self._file_item(source)  # found by its old path, so before it changes
        try:
            written = source.save(path)
        except OSError as exc:
            messages.warning(self, "The configuration was not saved", str(exc))
            return False
        new = str(Path(written).resolve())
        if old is not None and new != old:
            # Saved as another file, the row is that file now.
            self._files[new] = self._files.pop(old)
            if item is not None:
                item.setData(0, ROLE_FILE, new)
                item.setText(3, Path(new).name)
                item.setToolTip(3, new)
            self._remember_files()
        self._show_file_state(source)
        if source is self._od_file:
            self._populate_od(None, source)
        self.ctx.log(f"Saved {written}")
        return True

    def _may_drop(self, source: FileSource) -> bool:
        """Whether a file's changes can go: saved, thrown away, or none. False is Cancel."""
        if not source.unsaved:
            return True
        answer = messages.question(
            self,
            f"Save the changes to {source.label}?",
            f"Values changed in {source.label} have not been saved. Discard throws them away.",
            messages.Button.Save | messages.Button.Discard | messages.Button.Cancel,
            messages.Button.Save,
        )
        if answer == messages.Button.Save:
            return self.save_file(source)
        return answer == messages.Button.Discard

    def close_file(self, source: FileSource | None) -> bool:
        if source is None or not self._may_drop(source):
            return False
        item = self._file_item(source)
        self._files = {k: s for k, s in self._files.items() if s is not source}
        if item is not None:
            self.nodes.takeTopLevelItem(self.nodes.indexOfTopLevelItem(item))
        if self._od_file is source:
            self._od_file = None
            self.od.clear()
        self._remember_files()
        return True

    def may_discard(self) -> bool:
        """Whether every open file's changes can go, asking about each. False is Cancel."""
        return all(self._may_drop(source) for source in list(self._files.values()))

    def _on_file_value(self, source: FileSource, index: int, sub: int, raw, error) -> None:
        if source is not self._od_file:
            return
        if (item := self._od_item(index, sub)) is not None:
            self._show_file_value(item, source, index, sub, raw, error)

    def _show_file_value(self, item, source: FileSource, index: int, sub: int, raw, error) -> None:
        was, self._updating = self._updating, True
        display = source.display((index, sub))
        item.setText(COL_VALUE, str(error) if error else _cell_text(display, raw))
        edited = source.unsaved_at(index, sub)
        edited_look.mark_row(item, range(COL_VALUE + 1), edited)
        edited_look.spoken(item, COL_VALUE, edited, edited_look.NOT_SAVED)
        tip = self._describe(display, source.extras(index, sub), index, sub, None if error else raw)
        item.setToolTip(COL_VALUE, tip)
        item.setToolTip(COL_NAME, tip)
        self._updating = was

    def _file_write(self, source: FileSource, item, text: str) -> None:
        """A value typed into the tree, into the file: checked, then held in memory."""
        index, sub = item.data(0, ROLE_INDEX), item.data(0, ROLE_SUB) or 0
        var = source._variable(index, sub)
        raw, why = _typed_value(var, source.display((index, sub)), text)
        if why:
            self.ctx.warn(f"{source.label}: {index:04X}:{sub:02X} not changed, {why}")
            self._show_file_value(item, source, index, sub, *source.current(index, sub))
            return
        source.write((index, sub), raw)

    # --- a node by hand, and its access level --------------------------------------
    def _node_menu(self, at) -> None:
        """Everything the buttons under the list do, on the node clicked.

        Right-clicking a node and finding three of the eight things that can
        be done to it is worse than finding none: it reads as a list of what
        is possible here. The separators are the same grouping as the menus
        under the list -- the node, access to it, its EDS, its DCF.
        """
        item = self.nodes.itemAt(at)
        if item is not None and item.data(0, ROLE_FILE):
            self.nodes.setCurrentItem(item)
            self.file_menu(self.selected_file()).exec(self.nodes.viewport().mapToGlobal(at))
            return
        node_id = None if item is None else item.data(0, ROLE_INDEX)
        self.node_menu(node_id).exec(self.nodes.viewport().mapToGlobal(at))

    def file_menu(self, source: FileSource) -> QMenu:
        menu = QMenu(self.nodes)
        icons.beside(menu.addAction("Save", lambda: self.save_file(source)), icons.SAVE).setEnabled(
            source.unsaved
        )
        icons.beside(menu.addAction("Save as...", lambda: self.save_file_as(source)), icons.SAVE_AS)
        # A DCF only: an EDS says what a device can do, not how a node is set up.
        as_dbc = icons.beside(
            menu.addAction("Save as DBC...", lambda: canopen_dbc.save(self, [], [source], False)),
            icons.EXPORT,
        )
        as_dbc.setEnabled(canopen_dbc.is_configuration(source))
        menu.addSeparator()
        icons.beside(menu.addAction("Close file", lambda: self.close_file(source)), icons.CLOSE)
        return menu

    def node_menu(self, node_id: int | None) -> QMenu:
        """Built apart from being shown, so what it offers can be looked at."""
        menu = QMenu(self.nodes)
        icons.beside(menu.addAction("Add node...", self._add_node), icons.ADD)
        icons.beside(menu.addAction("Scan for nodes...", self.scan_for_nodes), icons.SEARCH)
        icons.beside(
            menu.addAction("Remove node", lambda: self.remove_node(node_id)), icons.REMOVE
        ).setEnabled(node_id is not None)
        on_a_node = self._can_act_on(node_id)
        for group in (
            (("Read PDO config", self._read_pdos),),
            (
                ("Identify", self._identify),
                ("Store", self._store),
                ("Restore defaults", self._restore),
            ),
            (
                ("Login...", self._login),
                ("Read access level", self._read_level),
            ),
            (
                ("Load EDS...", self._load_eds_clicked),
                ("Read EDS from node", self._read_stored_eds),
            ),
            (
                ("Save DCF...", self._save_dcf),
                ("Apply DCF...", self._apply_dcf),
            ),
        ):
            menu.addSeparator()
            for text, slot in group:
                usable = (
                    self._can_give_eds(node_id) if slot == self._load_eds_clicked else on_a_node
                )
                action = menu.addAction(text, slot)
                action.setEnabled(usable)
                if text in NODE_MENU_ICONS:
                    icons.beside(action, NODE_MENU_ICONS[text])
        # Not asked of the node, so there whether or not it answers.
        icons.beside(
            menu.addAction("Save as DBC...", lambda: canopen_dbc.save(self, [node_id], [], False)),
            icons.EXPORT,
        ).setEnabled(node_id is not None)
        return menu

    def save_network_dbc(self) -> None:
        """DBC > Save network as DBC...: every node and every file in the list."""
        canopen_dbc.save(self, self.manager.nodes(), list(self._files.values()), True)

    def save_selected_dbc(self) -> None:
        """DBC > Save node as DBC...: the selected node, or the selected DCF."""
        if (source := self.selected_file()) is not None:
            if canopen_dbc.is_configuration(source):
                canopen_dbc.save(self, [], [source], False)
        elif (node_id := self.selected_node()) is not None:
            canopen_dbc.save(self, [node_id], [], False)

    def _offer_selected_dbc(self) -> None:
        """Name what *Save ... as DBC* will save, and offer it only when there is one."""
        source = self.selected_file()
        node_id = self.selected_node()
        if source is not None:
            text, usable = f"Save {source.label} as DBC...", canopen_dbc.is_configuration(source)
        elif node_id is not None:
            text, usable = f"Save node {node_id} as DBC...", True
        else:
            text, usable = "Save node as DBC...", False
        self.selected_dbc_action.setText(text)
        self.selected_dbc_action.setEnabled(usable)

    def _add_node(self) -> None:
        if self.manager.network is None:  # said before a node id is asked for, not after
            self.ctx.warn(f"Add node: {NOT_CONNECTED}")
            messages.warning(self, "No node added", NOT_CONNECTED[:1].upper() + NOT_CONNECTED[1:])
            return
        node_id, chose = QInputDialog.getInt(
            self, "Add node", "Node id, 1 to 127:", self.selected_node() or 1, 1, 127
        )
        if not chose:
            return
        if self._node_item(node_id) is None and not self.manager.add_node(node_id):
            return
        if (item := self._node_item(node_id)) is not None:
            self.nodes.setCurrentItem(item)

    def scan_for_nodes(self) -> None:
        """Add / Open > Scan for nodes...: asked first, then a bar with Stop."""
        if self.manager.network is None:
            self.ctx.warn(f"Scan: {NOT_CONNECTED}")
            messages.warning(self, "No scan", NOT_CONNECTED[:1].upper() + NOT_CONNECTED[1:])
            return
        wanted = self.manager.scan_ids()
        if not wanted:
            messages.information(
                self,
                "Scan for nodes",
                "Every node id in Settings... > Node ids is heard from already.",
            )
            return
        seconds = len(wanted) * SCAN_TIMEOUT_S
        answer = messages.question(
            self,
            "Scan for nodes",
            f"Read object 0x1000 from node ids {node_ids.text(wanted)} "
            f"({len(wanted)} id{'s' if len(wanted) != 1 else ''}), to find nodes that send no "
            f"heartbeat? It takes up to about {max(1, round(seconds))} s; "
            "Stop ends it at any time.",
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes or not self.manager.scan():
            return
        self._close_scan_progress()
        self._scan_progress = self._progress_box(
            "Scan for nodes", "Starting the scan...", self.manager.stop_scan
        )
        self._scan_progress.setMaximum(len(wanted))

    @Slot(int, int, int)
    def _on_scan_progress(self, node_id: int, done: int, total: int) -> None:
        if (box := getattr(self, "_scan_progress", None)) is None:
            return
        box.setMaximum(total)
        box.setValue(done)
        box.setLabelText(f"Asking node id {node_id} ({done + 1} of {total})...")

    @Slot(list, int, bool)
    def _on_scan_finished(self, found: list, asked: int, stopped: bool) -> None:
        """Said in a box as well as the Event Log: it was asked for, and waited for."""
        self._close_scan_progress()
        if found and (item := self._node_item(found[0])) is not None:
            self.nodes.setCurrentItem(item)
        ended = "Stopped part way. " if stopped else ""
        if found:
            text = f"{ended}Nodes answering: {node_ids.text(found)}."
        else:
            text = f"{ended}No node answered, of {asked} id{'s' if asked != 1 else ''} asked."
        messages.information(self, "Scan for nodes", text)

    def _close_scan_progress(self) -> None:
        box, self._scan_progress = getattr(self, "_scan_progress", None), None
        if box is not None:
            box.canceled.disconnect(self.manager.stop_scan)
            box.close()
            box.deleteLater()

    def _remove_selected(self) -> None:
        if (source := self.selected_file()) is not None:
            self.close_file(source)
        else:
            self.remove_node(self.selected_node())

    def remove_node(self, node_id: int | None) -> None:
        """Take a node out of the list, and out of what the manager knows."""
        if node_id is None or (item := self._node_item(node_id)) is None:
            return
        self.manager.remove_node(node_id)
        self._lost.discard(node_id)
        self._stopped.discard(node_id)
        self._identities.pop(node_id, None)
        self.nodes.takeTopLevelItem(self.nodes.indexOfTopLevelItem(item))
        if self._od_node == node_id and self._od_file is None:
            self._populate_od(self.selected_node(), self.selected_file())
        self._offer_node_buttons()
        self.ctx.log(f"Node {node_id}: removed from the list")

    def _login(self) -> None:
        node_id = self.selected_node()
        if node_id is None:
            self.ctx.warn("Login: no node selected")
            return
        dialog = canopen_login.LoginDialog(
            self, node_id, canopen_login.remembered_level(self.ctx.settings)
        )
        if dialog.exec() != QDialog.Accepted:
            return
        level, password = dialog.chosen()
        self.ctx.settings.set(canopen_login.LEVEL_KEY, level)  # the level, never the password
        self.manager.login(node_id, level, password)

    def _identify(self) -> None:
        """Ask the selected node who it is, again if need be.

        Nothing else re-reads 0x1018. A node is identified once, when its
        row appears, so one that has been reflashed -- or that was added by
        hand before it was powered -- keeps whatever it said then, and with
        automatic identification switched off it never said anything.
        """
        node_id = self.selected_node()
        if node_id is None:
            self.ctx.warn("Identify: no node selected")
            return
        self.manager.identify(node_id)

    def _on_node_double_clicked(self, item, column: int) -> None:
        """A double click on a node's access level asks the node for it."""
        if column != COL_LEVEL or item.data(0, ROLE_FILE):
            return
        if self._can_act_on(item.data(0, ROLE_INDEX)):
            self.nodes.setCurrentItem(item)
            self._read_level()

    def _read_level(self) -> None:
        node_id = self.selected_node()
        if node_id is None:
            self.ctx.warn("Read access level: no node selected")
            return
        self.manager.read_level(node_id)

    @Slot(int, object)
    def on_access_level(self, node_id: int, level) -> None:
        if (item := self._node_item(node_id)) is not None:
            item.setText(COL_LEVEL, "" if level is None else str(level))

    @Slot(object)
    def on_fault_state(self, state) -> None:
        """The Error column: what the node's own error register says.

        What is wrong now, and only when it was read. Where a hook lists
        the active faults that is what is shown, because "which fault" is
        a better answer than "some category is set"; otherwise the error
        register's categories. An emergency that arrived and went is not a
        fault now, and a node nobody has asked gets an empty cell rather
        than a reassuring one.
        """
        item = self._node_item(state.node_id)
        if item is None:
            return
        item.setText(COL_ERROR, state.active_text)
        red = text_colours.colour(text_colours.ERROR, self.nodes.palette())
        item.setForeground(COL_ERROR, red if state.faulted else ALIVE_BRUSH)

    def _open_settings(self) -> None:
        before = canopen_settings.load(self.ctx)
        dialog = canopen_settings.CanopenSettingsDialog(self, before, self.selected_node())
        if dialog.exec() != QDialog.Accepted:
            return
        chosen = dialog.settings()
        said = canopen_settings.changes(before, chosen)
        if not said:
            return  # OK on what was already there
        canopen_settings.save(self.ctx, chosen)
        canopen_settings.apply(self.manager, chosen)
        self.ctx.log("CANopen settings: " + "; ".join(said))
        # Heard before the node ids left them out: their heartbeats are now
        # ignored, and they would only be reported lost.
        for node_id in self.manager.nodes():
            if not self.manager.listens_to(node_id):
                self.remove_node(node_id)
        if self.time_btn.isChecked() and canopen_settings.changed(
            before, chosen, canopen_settings.TIME_FIELDS
        ):
            # A new period or zone, from now on: TIME carries no state, so
            # starting it again costs a node nothing.
            self.manager.start_time(chosen.time_period_s, chosen.time_local)
        if self.sync_btn.isChecked() and canopen_settings.changed(
            before, chosen, canopen_settings.SYNC_FIELDS
        ):
            self._offer_sync_restart()

    def _offer_sync_restart(self) -> None:
        """SYNC goes on as it was until it is started again; ask whether now.

        Asked rather than done: the counter starts again from 1 when SYNC
        does, and a device checking the count may see that as a fault.
        """
        answer = messages.question(
            self,
            "Restart SYNC with the new settings?",
            "The SYNC producer is running, and carries on at the old period and "
            "counter until it is started again. Restarting it now starts the "
            "counter from 1.",
            messages.Button.Yes | messages.Button.No,
            messages.Button.Yes,
        )
        if answer == messages.Button.Yes:
            self.manager.stop_sync()
            self._toggle_sync(True)
            self.ctx.log("SYNC producer restarted with the new settings")
        else:
            self.ctx.log("SYNC producer left as it was: untick and tick it to use the new settings")

    @Slot(int, str)
    def on_node_seen(self, node_id: int, state: str) -> None:
        # A boot-up is the node entering Pre-operational, and is shown as that.
        state = settled(state)
        was_stopped = node_id in self._stopped
        if state == NODE_STOPPED:
            self._stopped.add(node_id)
        else:
            self._stopped.discard(node_id)
            self._stopped_said.discard(node_id)
        if was_stopped != (node_id in self._stopped):
            self._offer_node_buttons()
        item = self._node_item(node_id)
        if item is None:
            item = QTreeWidgetItem([str(node_id), f"Node {node_id}", state, ""])
            item.setData(0, ROLE_INDEX, node_id)
            item.setToolTip(2, NO_HEARTBEAT_TIP if state in NOT_HEARD else "")
            self.nodes.addTopLevelItem(item)
            if self.nodes.currentItem() is None:
                self.nodes.setCurrentItem(item)
            # The one thing pycangui sends a node unasked, so it is the one
            # thing worth being able to stop. Off, the row keeps its number
            # and waits for Identify or Load EDS. A stopped node is asked
            # once it is out of Stopped.
            if canopen_settings.load(self.ctx).identify:
                self.manager.identify_unasked(node_id)
        else:
            item.setText(2, state)  # a fresh heartbeat replaces any "lost" text
            item.setToolTip(2, NO_HEARTBEAT_TIP if state in NOT_HEARD else "")

    @Slot(int)
    def on_node_lost(self, node_id: int) -> None:
        self._lost.add(node_id)
        self._offer_node_buttons()  # nothing can be asked of it now
        item = self._node_item(node_id)
        if item is not None:
            item.setText(2, f"lost ({item.text(2)})")
            grey = text_colours.colour(text_colours.FAINT, self.nodes.palette())
            for column in range(item.columnCount()):
                item.setForeground(column, grey)

    @Slot(int)
    def on_node_back(self, node_id: int) -> None:
        self._lost.discard(node_id)
        self._offer_node_buttons()
        self._ask_the_hooks_again(node_id)
        item = self._node_item(node_id)
        if item is not None:
            for column in range(item.columnCount()):
                item.setForeground(column, ALIVE_BRUSH)

    def _ask_the_hooks_again(self, node_id: int) -> None:
        """A node that went away and came back may not be what it was.

        A controller is reflashed by dropping off the bus and returning, and
        what comes back can want a different EDS or a different name. Its
        row is never removed while that happens -- which node went is the
        news -- so nothing would otherwise reconsider either.

        pycangui does not re-read 0x1018 here. Probing a node that has just
        recovered is precisely the behaviour worth being able to switch off,
        and it would be pycangui deciding to do it. The hooks are asked
        again instead: they can reach the device themselves if they want to,
        and whether a reflashed controller needs looking at again is
        knowledge about that device, which is what a hook is for.

        Only the hooks. The remembered choice, the search of the EDS folder
        and the file dialog are for a node nobody has an answer for yet, and
        a dialog opening every time a heartbeat came back would be a way of
        making people unplug things.
        """
        identity = self._identities.get(node_id, NodeIdentity(node_id))
        if (name := self.hooks.call("canopen", "node_name", identity)) and (
            item := self._node_item(node_id)
        ):
            item.setText(1, name)
        path = self.hooks.call("canopen", "eds_for_node", identity)
        if not path or str(path) == self.manager.eds_path(node_id):
            return  # the same file it already has, so nothing to do
        if Path(path).exists():
            self.ctx.log(f"Node {node_id}: back, and the hook now says {Path(path).name}")
            self.manager.load_eds(node_id, str(path))
        else:
            self.ctx.warn(f"Node {node_id}: EDS not found: {path}")

    @Slot(object)
    def on_identified(self, identity: NodeIdentity) -> None:
        self._identities[identity.node_id] = identity
        self.ctx.log(
            f"Node {identity.node_id}: vendor {_hex(identity.vendor_id)} "
            f"product {_hex(identity.product_code)} rev {_hex(identity.revision)} "
            f"serial {_hex(identity.serial)}"
        )
        if name := self.hooks.call("canopen", "node_name", identity):
            self._node_item(identity.node_id).setText(1, name)
        path = self.hooks.call("canopen", "eds_for_node", identity)
        if path is None:
            path = self._remembered_eds(identity)
        if path is None:
            path = find_eds(identity, [self.ctx.eds_dir, resources.path("")])
        if path is None:
            path = self._ask_for_eds(identity)
        if path:
            if Path(path).exists():
                self.manager.load_eds(identity.node_id, str(path))
            else:
                self.ctx.warn(f"Node {identity.node_id}: EDS not found: {path}")

    def _remembered_eds(self, identity: NodeIdentity) -> Path | None:
        """The EDS remembered for this device, if it is still there.

        Remembered relative to the workspace when it is in it, so an imported
        workspace finds it. One that is not there -- a link made on another
        computer, a file moved since -- is said, and the usual search of the
        EDS folder carries on rather than stopping at a path that goes nowhere.
        """
        eds_map = self.ctx.settings.get("canopen.eds_map", {})
        value = eds_map.get(identity.key) if isinstance(eds_map, dict) else None
        if not isinstance(value, str) or not value:
            return None
        path = workspace_files.resolve(value, self.ctx.workspace_dir)
        if path.is_file():
            return path
        self.ctx.warn(
            f"Node {identity.node_id}: the EDS remembered for it is not there ({value}); "
            "looking in the EDS folder instead"
        )
        return None

    def _ask_for_eds(self, identity: NodeIdentity) -> str | None:
        """Ask for this device's EDS, once -- and, once cancelled, never again here.

        A bootloader that sends a CANopen boot-up for a processor with no EDS
        had the file dialog open in the middle of a flash, every time pycangui
        was started. So a cancel is kept with the workspace, and the device is
        then only said in the Event Log, once a run. *Load EDS...* on the node
        gives it one and forgets the cancel.
        """
        if identity.key in self._asked:
            return None
        self._asked.add(identity.key)
        device = (
            f"vendor {_hex(identity.vendor_id)}, product {_hex(identity.product_code)}, "
            f"revision {_hex(identity.revision)}"
        )
        if identity.key in self._declined():
            self.ctx.log(
                f"Node {identity.node_id} ({device}): no EDS, and not asked for one: "
                "asking was cancelled before. Load EDS... on the node gives it one."
            )
            return None
        path = folders.open_file(
            self,
            self.ctx,
            folders.EDS,
            f"EDS file for node {identity.node_id} "
            f"(vendor {_hex(identity.vendor_id)}, product {_hex(identity.product_code)})",
            "EDS / DCF files (*.eds *.dcf);;All files (*)",
            self.ctx.eds_dir,
        )
        if not path:
            # Kept only for a device that can be told apart: with no vendor,
            # every such device would be covered by this one cancel.
            if identity.vendor_id is not None:
                self._set_declined(identity.key, True)
                self.ctx.log(
                    f"Node {identity.node_id} ({device}): no EDS chosen. Not asked again in "
                    "this workspace; Load EDS... on the node gives it one."
                )
            return None
        if identity.vendor_id is not None:
            answer = messages.question(
                self,
                "Remember EDS",
                "Use this EDS automatically for every device with this "
                "vendor / product / revision?",
            )
            if answer == QMessageBox.Yes:
                eds_map = dict(self.ctx.settings.get("canopen.eds_map", {}))
                eds_map[identity.key] = keep_file.offer(self, self.ctx, path, workspace_files.EDS)
                self.ctx.settings.set("canopen.eds_map", eds_map)
                # The copy, if one was made: it is the file that will be used from now on.
                return str(workspace_files.resolve(eds_map[identity.key], self.ctx.workspace_dir))
        return path

    def _load_eds_clicked(self) -> None:
        node_id = self.selected_node()
        if node_id is None:
            return
        path = folders.open_file(
            self,
            self.ctx,
            folders.EDS,
            f"EDS file for node {node_id}",
            "EDS / DCF files (*.eds *.dcf)",
            self.ctx.eds_dir,
        )
        if path:
            if (identity := self._identities.get(node_id)) is not None:
                self._set_declined(identity.key, False)  # somebody chose one after all
            self.manager.load_eds(node_id, path)

    def _declined(self) -> set[str]:
        saved = self.ctx.settings.get(EDS_DECLINED_KEY, [])
        return {str(key) for key in saved} if isinstance(saved, list) else set()

    def _set_declined(self, key: str, declined: bool) -> None:
        keys = self._declined()
        if (key in keys) == declined:
            return
        keys = keys | {key} if declined else keys - {key}
        self.ctx.settings.set(EDS_DECLINED_KEY, sorted(keys))

    # --- the EDS a node keeps (0x1021) ------------------------------------------
    def _read_stored_eds(self) -> None:
        node_id = self.selected_node()
        if node_id is None:
            return
        self._close_eds_progress()
        self._eds_progress = self._progress_box(
            "Read EDS from node",
            f"Reading the EDS node {node_id} keeps (object 0x1021)...",
            self.manager.stop_reading_stored_eds,
        )
        self.manager.read_stored_eds(node_id)

    def _progress_box(self, title: str, text: str, stop) -> QProgressDialog:
        """A box for a job that takes a while, with Stop, until it is over."""
        box = QProgressDialog(text, "Stop", 0, 0, self)
        box.setWindowTitle(title)
        box.setWindowModality(Qt.WindowModal)
        box.setMinimumDuration(0)
        box.setAutoClose(False)
        box.setAutoReset(False)
        box.canceled.connect(stop)
        box.show()
        return box

    def _close_eds_progress(self) -> None:
        box, self._eds_progress = getattr(self, "_eds_progress", None), None
        if box is not None:
            box.canceled.disconnect(self.manager.stop_reading_stored_eds)
            box.close()
            box.deleteLater()

    @Slot(int, int, int)
    def _on_stored_eds_progress(self, node_id: int, done: int, total: int) -> None:
        box = getattr(self, "_eds_progress", None)
        if box is None:
            return
        size = f"{done:,} of {total:,} bytes" if total else f"{done:,} bytes"
        box.setLabelText(f"Reading the EDS node {node_id} keeps (object 0x1021): {size}")
        if total:
            box.setMaximum(total)
            box.setValue(min(done, total))

    @Slot(int, str)
    def _on_stored_eds_failed(self, node_id: int, why: str) -> None:
        self._close_eds_progress()
        if why == STOPPED:
            self.ctx.log(f"Node {node_id}: reading its EDS was stopped")
            return
        self.ctx.warn(f"Node {node_id}: its EDS could not be read: {why}")
        # A box as well as the line: this answers a button just pressed, and
        # the Event Log can be behind the window it was pressed in.
        messages.warning(self, "The EDS was not read", f"Node {node_id}: {why}")

    @Slot(int, object, int)
    def _on_stored_eds(self, node_id: int, data: bytes, kind: int) -> None:
        """Keep what the node sent as a file, and use it for the node."""
        self._close_eds_progress()
        # A device pads the object to the size of the memory it is kept in.
        text = data.rstrip(b"\x00\xff")
        if not text:
            self.ctx.warn(f"Node {node_id}: its EDS object (0x1021) is empty")
            messages.warning(
                self,
                "The EDS was not read",
                f"Node {node_id} has object 0x1021, but nothing is kept in it.",
            )
            return
        if kind != 0:
            # 0x1022 other than 0 is a compression of the maker's own, and
            # guessing at one is how a file of noise gets loaded as an EDS.
            self.ctx.warn(
                f"Node {node_id} keeps its EDS in a format of its maker's own "
                f"(0x1022 is {kind}), which pycangui cannot read. It can be saved as it came."
            )
            path = folders.save_file(
                self,
                self.ctx,
                folders.EDS,
                f"Save what node {node_id} sent, as it came",
                "All files (*)",
                self.ctx.eds_dir,
                f"node{node_id}_eds_format{kind}.bin",
            )
            if path:
                Path(path).write_bytes(data)
            return
        path = folders.save_file(
            self,
            self.ctx,
            folders.EDS,
            f"Save the EDS read from node {node_id}",
            "EDS files (*.eds)",
            self.ctx.eds_dir,
            self._stored_eds_name(node_id),
        )
        if not path:
            return
        Path(path).write_bytes(text)
        try:
            load_od(path)
        except Exception as exc:
            self.ctx.warn(
                f"Node {node_id}: what it keeps in 0x1021 is saved as {Path(path).name}, "
                f"but is not an EDS pycangui can read ({exc})"
            )
            return
        self.ctx.log(
            f"Node {node_id}: EDS read from the node, {len(text):,} bytes, saved as {path}"
        )
        self.manager.load_eds(node_id, path)

    def _stored_eds_name(self, node_id: int) -> str:
        """Vendor and product where the node has said them: what tells one
        device's file from another's in a folder of them."""
        identity = self._identities.get(node_id)
        if identity and identity.vendor_id is not None and identity.product_code is not None:
            return f"{identity.vendor_id:08X}_{identity.product_code:08X}.eds"
        return f"node{node_id}.eds"

    @Slot(int, str, str)
    def on_eds_loaded(self, node_id: int, path: str, product_name: str) -> None:
        item = self._node_item(node_id)
        if item is None:
            return
        item.setText(3, Path(path).name)
        identity = self._identities.get(node_id, NodeIdentity(node_id))
        name = self.hooks.call("canopen", "node_name", identity) or product_name
        if name:
            item.setText(1, name)
        where = workspace_files.shown(path, self.ctx.workspace_dir)
        self.ctx.log(f"EDS loaded for node {node_id}: {where}")
        if self.selected_node() == node_id:
            self._populate_od(node_id)
            self.pdo_config.set_node(node_id)

    def _send_nmt(self) -> None:
        self._nmt(self.nmt_command.currentData())

    def _read_pdos(self) -> None:
        node_id = self.selected_node()
        if node_id is not None:
            self.manager.read_pdo_config(node_id)

    def _store(self) -> None:
        node_id = self.selected_node()
        if node_id is not None:
            self.manager.store_parameters(node_id)

    def _restore(self) -> None:
        node_id = self.selected_node()
        if node_id is not None:
            self.manager.restore_parameters(node_id)

    @Slot(int, str, str, bool)
    def _on_parameters_done(self, node_id: int, which: str, said: str, ok: bool) -> None:
        """What came of Store or Restore defaults, where it cannot be missed."""
        if ok:
            messages.information(self, which, f"Node {node_id}: {said}.")
            return
        text = f"Node {node_id}: {which} failed.\n\n{said}"
        if REFUSED_IN_STATE in said:
            state = self.manager.nmt_states.get(node_id)
            text += "\n\n" + REFUSED_WHY.format(state=state or "not known: no heartbeat")
        messages.warning(self, which, text)

    def _save_dcf(self) -> None:
        node_id = self.selected_node()
        if node_id is None:
            return
        path = folders.save_file(
            self,
            self.ctx,
            folders.EDS,
            f"Save node {node_id} configuration",
            "Device configuration (*.dcf);;All files (*)",
            self.ctx.eds_dir,
            suggested=f"node{node_id}.dcf",
        )
        if path:
            self.ctx.log(f"Node {node_id}: reading all parameters, this can take a while...")
            self._start_dcf("Save DCF", f"Reading every parameter of node {node_id}...")
            self.manager.save_dcf(node_id, path)

    def _apply_dcf(self) -> None:
        node_id = self.selected_node()
        if node_id is None:
            return
        path = folders.open_file(
            self,
            self.ctx,
            folders.EDS,
            f"Apply a configuration to node {node_id}",
            "Device configuration (*.dcf *.eds);;All files (*)",
            self.ctx.eds_dir,
        )
        if path and pre_operational.offer(self, self.manager, node_id, "parameter and PDO changes"):
            self._start_dcf("Apply DCF", f"Writing {Path(path).name} into node {node_id}...")
            self.manager.apply_dcf(node_id, path)

    def _start_dcf(self, title: str, text: str) -> None:
        self._close_dcf_progress()
        self._dcf_progress = self._progress_box(title, text, self.manager.stop_batch)
        self._dcf_title = title

    def _close_dcf_progress(self) -> None:
        box, self._dcf_progress = getattr(self, "_dcf_progress", None), None
        if box is not None:
            box.canceled.disconnect(self.manager.stop_batch)
            box.close()
            box.deleteLater()

    @Slot(int, int)
    def _on_dcf_progress(self, done: int, total: int) -> None:
        if (box := getattr(self, "_dcf_progress", None)) is not None and total:
            box.setMaximum(total)
            box.setValue(min(done, total))

    @Slot(int, str, bool)
    def _on_dcf_finished(self, node_id: int, said: str, wrong: bool) -> None:
        if getattr(self, "_dcf_progress", None) is None:
            return  # not one this pane started: a script's, or the console's
        self._close_dcf_progress()
        if wrong:
            if self._dcf_title == "Apply DCF":
                said += pre_operational.state_note(self.manager, node_id)
            messages.warning(self, f"{self._dcf_title}: node {node_id}", said)

    @Slot(bool)
    def _toggle_sync(self, on: bool) -> None:
        if on:
            # The rate comes from the settings rather than a box beside the
            # button: it is a fact about the bus, agreed once.
            # So does the counter, for the devices that use one.
            chosen = canopen_settings.load(self.ctx)
            if chosen.sync_counter_overflow:
                self.manager.start_sync(chosen.sync_period_ms / 1000, chosen.sync_counter_overflow)
            else:
                self.manager.start_sync(chosen.sync_period_ms / 1000)
        else:
            self.manager.stop_sync()

    @Slot(bool)
    def _toggle_time(self, on: bool) -> None:
        if on:
            chosen = canopen_settings.load(self.ctx)
            self.manager.start_time(chosen.time_period_s, chosen.time_local)
        else:
            self.manager.stop_time()

    def stop_producers(self) -> None:
        """Stop all: SYNC and TIME unticked, as though by hand."""
        self.sync_btn.setChecked(False)
        self.time_btn.setChecked(False)

    def _send_time(self) -> None:
        self.manager.send_time(canopen_settings.load(self.ctx).time_local)

    def _nmt(self, command: str) -> None:
        self.manager.nmt(self.selected_node() or 0, command)

    @Slot()
    def clear(self) -> None:
        """The bus went: its nodes go from the list. Files stay -- they were never on it."""
        for i in reversed(range(self.nodes.topLevelItemCount())):
            if not self.nodes.topLevelItem(i).data(0, ROLE_FILE):
                self.nodes.takeTopLevelItem(i)
        if self._od_file is None:
            self.od.clear()
        self.clear_live_pdos()
        self.clear_emergencies()
        self._identities.clear()
        self._asked.clear()
        self._lost.clear()
        self._stopped.clear()
        self._stopped_said.clear()
        if self.selected_file() is None:  # a file's PDOs are not the bus's to take
            self.pdo_config.set_node(None)
        self.sync_btn.setChecked(False)
        self.time_btn.setChecked(False)
        self._offer_node_buttons()  # nothing in the list, so nothing selected

    # --- emergencies ----------------------------------------------------------------
    def _emcy_parent(self, node_id: int) -> QTreeWidgetItem:
        """The row this node's emergencies hang under, made if it is new."""
        parent = self._emcy_nodes.get(node_id)
        if parent is None:
            parent = QTreeWidgetItem([f"Node {node_id}"])
            self._emcy_nodes[node_id] = parent
            self.emcy.addTopLevelItem(parent)
            parent.setExpanded(True)
        return parent

    def _say_how_many(self, node_id: int) -> None:
        """The node's own row says how much of this is still a problem."""
        parent = self._emcy_nodes.get(node_id)
        if parent is None:
            return
        children = [parent.child(i) for i in range(parent.childCount())]
        active = sum(1 for child in children if child.text(COL_EMCY_STATE) == emcy_mod.ACTIVE)
        parent.setText(COL_EMCY_DESCRIPTION, f"{active} active" if active else "all clear")
        kind = text_colours.ERROR if active else text_colours.GOOD
        parent.setForeground(COL_EMCY_DESCRIPTION, text_colours.colour(kind, self.emcy.palette()))

    @Slot(object)
    def on_emcy(self, emergency) -> None:
        """One arrival, under its node, and what it does to the others.

        A reset clears what that node had outstanding and nothing else: one
        drive recovering says nothing about another. The rule is
        ``emcy.states``, which is also what the CSV export uses, so the two
        cannot drift apart.
        """
        parent = self._emcy_parent(emergency.node_id)
        state = emcy_mod.RESET if emergency.is_reset else emcy_mod.ACTIVE
        item = QTreeWidgetItem(
            [
                f"{emergency.timestamp:.3f}" if emergency.timestamp else "",
                f"{emergency.code:04X}",
                emergency.description,
                state,
                f"{emergency.register:02X} ({emergency.register_text})",
                emergency.data_hex,
                emergency.manufacturer_text,
            ]
        )
        kind = text_colours.GOOD if emergency.is_reset else text_colours.ERROR
        item.setForeground(COL_EMCY_DESCRIPTION, text_colours.colour(kind, self.emcy.palette()))
        if emergency.is_reset:
            for position in range(parent.childCount()):
                child = parent.child(position)
                if child.text(COL_EMCY_STATE) == emcy_mod.ACTIVE:
                    child.setText(COL_EMCY_STATE, emcy_mod.CLEARED)
                    child.setForeground(
                        COL_EMCY_DESCRIPTION,
                        text_colours.colour(text_colours.FAINT, self.emcy.palette()),
                    )
        parent.addChild(item)
        self._emcy_rows.append(item)
        self._say_how_many(emergency.node_id)
        self.emcy.scrollToBottom()
        self._trim_emergencies()
        # An emergency is an error, and an emergency reset is the one line
        # in the log that is good news: it says the fault that filled the
        # screen a moment ago has gone.
        self.ctx.log(f"EMCY {emergency}", GOOD if emergency.is_reset else ERROR)

    def _trim_emergencies(self) -> None:
        """Oldest first, across every node, and a node row goes with its last one."""
        while len(self._emcy_rows) > MOST_EMERGENCIES:
            oldest = self._emcy_rows.pop(0)
            parent = oldest.parent()
            if parent is None:
                continue
            parent.removeChild(oldest)
            if parent.childCount() == 0:
                node_id = next(n for n, row in self._emcy_nodes.items() if row is parent)
                self.emcy.takeTopLevelItem(self.emcy.indexOfTopLevelItem(parent))
                self._emcy_nodes.pop(node_id, None)

    def _save_emergencies(self) -> None:
        """Write the history to CSV, each entry with what it is now.

        From the history rather than from the tree: the tree is a view of
        it, and what somebody attaches to a report should be the record.
        """
        history = self.manager.emcy_history
        if not history:
            self.ctx.warn("No emergencies to save.")
            return
        path = folders.save_file(
            self, self.ctx, "emergencies", "Save emergencies", "CSV (*.csv)", "emergencies.csv"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                csv.writer(handle).writerows(emcy_mod.as_rows(history))
        except OSError as exc:
            self.ctx.error(f"Could not write {path}: {exc}")
            return
        self.ctx.log(f"{len(history)} emergencies written to {path}")

    @Slot()
    def clear_emergencies(self) -> None:
        self.emcy.clear()
        self._emcy_nodes.clear()
        self._emcy_rows.clear()
        self.manager.clear_emcy_history()

    # --- object dictionary -------------------------------------------------------
    def _can_act_on(self, node_id: int | None) -> bool:
        """Whether there is a node there to be asked anything over SDO."""
        return node_id is not None and self._why_not(node_id) is None

    def _can_give_eds(self, node_id: int | None) -> bool:
        """Load EDS asks the node nothing, so a stopped node can be given one;
        a lost one cannot, since it may not be what it was when it is back."""
        return node_id is not None and node_id not in self._lost

    def _why_not(self, node_id: int) -> str | None:
        """Why nothing can be asked of this node over SDO, or None if it can be.

        A lost node is one whose heartbeat has stopped: it is still in the
        list, and every request to it would sit there until the SDO timeout
        gave up. A stopped one answers NMT and not SDO, and what is asked of
        it is refused at once (sdo_log), so is not offered either.
        """
        if node_id in self._lost:
            return WHY_LOST.format(node_id=node_id)
        if node_id in self._stopped:
            return WHY_STOPPED.format(node_id=node_id)
        return None

    def _offer_node_buttons(self) -> None:
        """Only with a node to act on. See _node_buttons. A file has its own."""
        node_id = self.selected_node()
        on_a_node = self._can_act_on(node_id)
        for button in self._node_buttons:
            button.setEnabled(on_a_node)
        self._load_eds_action.setEnabled(self._can_give_eds(node_id))
        if hasattr(self, "selected_dbc_action"):
            self._offer_selected_dbc()
            self._offer_file_actions()
        for button in getattr(self, "_menu_buttons", []):
            button.follow()
        why = (
            None if node_id is None or self.selected_file() is not None else self._why_not(node_id)
        )
        for control, usual in getattr(self, "_usual_tips", []):
            greyed = why is not None and not control.isEnabled()
            control.setToolTip(f"{usual}\n\n{why}" if greyed else usual)
        if hasattr(self, "remove_btn"):
            if self.selected_file() is not None:
                self.remove_btn.setToolTip(CLOSE_FILE_TIP)
                self.remove_btn.setEnabled(True)
            else:
                self.remove_btn.setToolTip(REMOVE_NODE_TIP)
                # A lost node most of all, so not _can_act_on.
                self.remove_btn.setEnabled(self.selected_node() is not None)
        if hasattr(self, "read_bar"):
            self._show_reading(not self.read_bar.isHidden())

    def _offer_file_actions(self) -> None:
        """DCF > Save DCF for a node or a file; DCF > Save, named for the file.

        What belongs to the other kind of row is not there at all, where it
        would only be one more line to read past: Save is a file's, so not
        there for a node, and Apply writes into a node, so not there for a
        file. What belongs to this row and cannot be done now is greyed: Save,
        until something in the file has changed."""
        source = self.selected_file()
        self.save_file_action.setText("Save file" if source is None else f"Save {source.label}")
        self.save_file_action.setVisible(source is not None)
        self.save_file_action.setEnabled(source is not None and source.unsaved)
        self.apply_dcf_action.setVisible(source is None)
        self.save_dcf_action.setEnabled(
            source is not None or self._can_act_on(self.selected_node())
        )

    def _save_dcf_of_selected(self) -> None:
        if (source := self.selected_file()) is not None:
            self.save_file_as(source)
        else:
            self._save_dcf()

    def _show_nmt_target(self) -> None:
        node_id = self.selected_node()
        self.send_nmt.setText("Send to all" if node_id is None else f"Send to node {node_id}")

    def _on_node_selected(self, current: QTreeWidgetItem | None, _previous) -> None:
        self._show_nmt_target()
        if hasattr(self, "log"):  # made after the list, which can select a node first
            self.log.node_changed()
        self._offer_node_buttons()
        node_id = None if current is None else current.data(0, ROLE_INDEX)
        self.faults.set_node(node_id)
        if hasattr(self, "firmware"):
            self.firmware.node_changed()
        self.clear_live_pdos()
        if (source := self.selected_file()) is not None:
            self.pdo_config.set_file(source)
        else:
            self.pdo_config.set_node(node_id)
        self._populate_od(node_id, source)

    def _populate_od(self, node_id: int | None, source: FileSource | None = None) -> None:
        """The dictionary of the selected node -- or of the selected file, with its values."""
        self._updating = True
        self._od_node = node_id
        self._od_file = source
        self.od.clear()
        node = None if node_id is None else self.manager.node(node_id)
        od = (
            source.object_dictionary
            if source is not None
            else getattr(node, "object_dictionary", None)
        )
        bookmarked = self._bookmarked(node_id)
        polled = self.sdo_poll.polled(node_id) if node_id is not None else set()
        if od is not None:
            parent_items: dict[int, QTreeWidgetItem] = {}
            for index, sub, var, name in od_entries(od):
                if sub is None:
                    item = QTreeWidgetItem([f"{index:04X}", name, type_name(var), _access(var), ""])
                    self.od.addTopLevelItem(item)
                    parent_items[index] = item
                else:
                    item = QTreeWidgetItem([f"{sub:02X}", name, type_name(var), _access(var), ""])
                    parent_items[index].addChild(item)
                item.setData(0, ROLE_INDEX, index)
                item.setData(0, ROLE_SUB, sub)
                # What a row can be searched by, worked out once: a dictionary
                # runs to fifteen hundred rows and filtering happens on every
                # keystroke. The parent's name is folded into each child so
                # that searching for a record reveals what is inside it.
                parent_name = "" if sub is None else parent_items[index].text(1)
                sub_text = "" if sub is None else f"{sub:02X}"
                item.setData(
                    0,
                    ROLE_SEARCH,
                    f"{index:04X} {sub_text} {name} {parent_name}".lower(),
                )
                if var is not None and source is None:
                    # Bookmarks are kept per device, and a file is not one.
                    item.setCheckState(
                        COL_BOOKMARK,
                        Qt.Checked if (index, sub or 0) in bookmarked else Qt.Unchecked,
                    )
                    if getattr(var, "readable", True):
                        item.setCheckState(
                            COL_POLL,
                            Qt.Checked if (index, sub or 0) in polled else Qt.Unchecked,
                        )
                if var is not None and var.writable:
                    item.setFlags(item.flags() | Qt.ItemIsEditable)
                if var is not None and source is not None:
                    where = (index, sub or 0)
                    self._show_file_value(item, source, *where, *source.current(*where))
        self._updating = False
        self._apply_od_filter()

    # --- finding one of fifteen hundred -------------------------------------------
    def _bookmark_key(self, node_id: int | None) -> str:
        """Which device a list of bookmarks belongs to.

        The identity where the node has told us one, so the same kind of
        controller opens with the same list next time; the node id only as a
        fallback, since two different devices can sit at the same address on
        different days.
        """
        if node_id is None:
            return ""
        identity = self._identities.get(node_id)
        return identity.key if identity is not None else f"node{node_id}"

    def _bookmarked(self, node_id: int | None) -> set[tuple[int, int]]:
        key = self._bookmark_key(node_id)
        if not key:
            return set()
        # Stored under the name the column had before it was called Bookmark,
        # so lists made then are still there.
        stored = self.ctx.settings.get("canopen.watch", {}).get(key, [])
        return {(int(i), int(s)) for i, s in stored}

    def _save_bookmarks(self, node_id: int, bookmarked: set[tuple[int, int]]) -> None:
        all_lists = dict(self.ctx.settings.get("canopen.watch", {}))
        key = self._bookmark_key(node_id)
        if bookmarked:
            all_lists[key] = sorted([index, sub] for index, sub in bookmarked)
        else:
            all_lists.pop(key, None)  # an empty list is the same as no list
        self.ctx.settings.set("canopen.watch", all_lists)

    def _on_bookmark_toggled(self, item: QTreeWidgetItem) -> None:
        node_id = self._od_node
        if node_id is None:
            return
        where = (item.data(0, ROLE_INDEX), item.data(0, ROLE_SUB) or 0)
        bookmarked = self._bookmarked(node_id)
        if item.checkState(COL_BOOKMARK) == Qt.Checked:
            bookmarked.add(where)
        else:
            bookmarked.discard(where)
        self._save_bookmarks(node_id, bookmarked)
        if self.bookmarked_only.isChecked():
            self._apply_od_filter()

    def _apply_od_filter(self) -> None:
        """Hide what does not match. Nothing is discarded and nothing is read.

        A record is shown when any of its sub-indices is -- and every child
        carries its parent's name in what it is searched by, so a search for
        the record shows the whole of it.
        """
        needles = self.od_search.text().lower().split()
        only_bookmarked = self.bookmarked_only.isChecked()

        def keep(item: QTreeWidgetItem) -> bool:
            if only_bookmarked and item.checkState(COL_BOOKMARK) != Qt.Checked:
                return False
            haystack = item.data(0, ROLE_SEARCH) or ""
            return all(needle in haystack for needle in needles)

        for i in range(self.od.topLevelItemCount()):
            top = self.od.topLevelItem(i)
            if top.childCount() == 0:
                top.setHidden(not keep(top))
                continue
            shown = 0
            for j in range(top.childCount()):
                child = top.child(j)
                child.setHidden(not keep(child))
                shown += not child.isHidden()
            top.setHidden(shown == 0)

    # --- onto a pane ------------------------------------------------------------
    def _od_menu(self, at) -> None:
        """Add what is selected to a custom pane.

        Here rather than in a dialog with an index box in it, because this is
        where the objects can be searched for and where their names already
        are. Typing 0x2001 into a form is what these exist to avoid.
        """
        chosen = self._picked_fields()
        if not chosen:
            return
        menu = QMenu(self.od)
        how_many = "object" if len(chosen) == 1 else f"{len(chosen)} objects"
        add = menu.addMenu(f"Add {how_many} to a custom pane")
        panes = custom_names(CANOPEN)  # a pane for XCP or UDS has no use for an index
        for name in panes:
            add.addAction(name, lambda n=name: self.add_to_custom_pane.emit(n, chosen))
        if panes:
            add.addSeparator()
        icons.beside(
            add.addAction("New custom pane...", lambda: self.add_to_custom_pane.emit("", chosen)),
            icons.NEW,
        )
        menu.exec(self.od.viewport().mapToGlobal(at))

    def _picked_fields(self) -> list[PaneField]:
        """The selected rows, as fields shown the way their access suggests.

        A writable object is offered as one that can be typed into and a
        read-only one as a reading, since that is what they are. Either can
        be changed afterwards in the pane's own editor.
        """
        out: list[PaneField] = []
        for item in self.od.selectedItems():
            index = item.data(0, ROLE_INDEX)
            if index is None:
                continue
            writable = "w" in (item.text(COL_ACCESS) or "").lower()
            out.append(
                PaneField(
                    index=int(index),
                    sub=int(item.data(0, ROLE_SUB) or 0),
                    kind="number" if writable else "value",
                    label=item.text(COL_NAME),
                )
            )
        return out

    def _od_item(self, index: int, sub: int) -> QTreeWidgetItem | None:
        for i in range(self.od.topLevelItemCount()):
            top = self.od.topLevelItem(i)
            if top.data(0, ROLE_INDEX) != index:
                continue
            if top.data(0, ROLE_SUB) is None and top.childCount() == 0:
                return top
            for j in range(top.childCount()):
                child = top.child(j)
                if child.data(0, ROLE_SUB) == sub:
                    return child
        return None

    def _on_od_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if column == 4 and item.flags() & Qt.ItemIsEditable:
            return  # editing the value column, not a read request
        if self._od_file is not None and item.childCount() == 0:
            self._od_file.request((item.data(0, ROLE_INDEX), item.data(0, ROLE_SUB) or 0))
            return
        node_id = self.selected_node()
        if node_id is not None and item.childCount() == 0:
            where = (item.data(0, ROLE_INDEX), item.data(0, ROLE_SUB) or 0)
            self.sdo_poll.note_read(node_id, *where)
            self.manager.sdo_read(node_id, *where)

    def _on_od_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating:
            return
        if column == COL_BOOKMARK:
            self._on_bookmark_toggled(item)
            return
        if column == COL_POLL:
            if self._od_node is not None:
                where = (item.data(0, ROLE_INDEX), item.data(0, ROLE_SUB) or 0)
                on = item.checkState(COL_POLL) == Qt.Checked
                self.sdo_poll.set_polled(self._od_node, where, on)
            return
        if column != COL_VALUE:
            return
        if self._od_file is not None:
            self._file_write(self._od_file, item, item.text(COL_VALUE))
            return
        node_id = self.selected_node()
        if node_id is None:
            return
        index, sub = item.data(0, ROLE_INDEX), item.data(0, ROLE_SUB) or 0
        display = self.manager.display(node_id, index, sub)
        # "Run (1)" is how a named value is shown, so it is how one comes
        # back when the cell is edited: the number is what is written.
        text = plain(item.text(4), display.choices)
        # A scaled object is shown in its own units, so it has to be *read*
        # in them too, or typing what you see back would write a number the
        # factor away from what you meant.
        if display.scaled:
            try:
                text = str(display.raw(float(text.split()[0])))
            except (ValueError, IndexError):
                self.ctx.warn(f"Node {node_id}: {item.text(4)!r} is not a number")
                return
        raw = as_number(text)
        if raw is not None and (why := out_of_range(display, raw)):
            # The EDS states limits for nearly every object on a real device,
            # and a node is free to clamp a bad value silently -- which reads
            # as a parameter that took when it did not.
            self.ctx.warn(f"Node {node_id}: {index:04X}:{sub:02X} not written, {why}")
            return
        self.manager.sdo_write(node_id, index, sub, text)

    def _object_tooltip(self, node_id: int, index: int, sub: int, raw=None) -> str:
        """Everything the EDS said about this object that the columns cannot.

        Including the value as it came off the wire, when the cell above is
        showing a converted one -- a scaled reading is a claim made in a hook,
        and the number it was made from should be somewhere.

        And the vendor's own fields, listed exactly as the file wrote them.
        That is what tells somebody which field holds their units, which is
        what they need before they can write a line of
        hooks/canopen.py::object_display; without it the mechanism is only
        usable by whoever already knew the answer.
        """
        return self._describe(
            self.manager.display(node_id, index, sub),
            self.manager.extras(node_id, index, sub),
            index,
            sub,
            raw,
        )

    @staticmethod
    def _describe(display, extras: dict, index: int, sub: int, raw=None) -> str:
        """The tooltip for one object, from a node or from a file alike."""
        lines = [f"{index:04X}:{sub:02X}  {display.name}".rstrip()]
        if display.description:
            lines.append(display.description)
        if raw is not None and display.scaled:
            lines.append(f"Raw: {format_number(raw, None)}")
        if limits := limits_text(display):
            lines.append(f"Range: {limits}")
        for value, meaning in sorted(display.choices.items()):
            lines.append(f"  {value} = {meaning}")
        if extras:
            lines.append("")
            lines.append("From the EDS:")
            lines += [f"  {key} = {value}" for key, value in extras.items()]
        return "\n".join(lines)

    def _read_all(self) -> None:
        if self._od_file is not None:
            self._populate_od(None, self._od_file)  # from the file, as it stands
            return
        node_id = self.selected_node()
        if node_id is None:
            messages.information(self, "Nothing to read", "Select a node or a file first.")
            return
        node = self.manager.node(node_id)
        wanted = [
            (index, sub or 0)
            for index, sub, var, _name in od_entries(getattr(node, "object_dictionary", {}))
            if var is not None and var.readable and self.manager.reads(var)
        ]
        if not wanted:
            messages.information(
                self,
                "Nothing to read",
                f"Node {node_id} has no EDS loaded, so there is no list of objects to read. "
                "Load EDS or Read EDS from node first.",
            )
            return
        self.read_bar.setRange(0, len(wanted))
        self.read_bar.setValue(0)
        self._show_reading(True)
        #: Read all's node, and why each object it could not read failed:
        #: counted rather than a warning each, which on a real device is
        #: hundreds of lines in the Event Log for objects it does not have.
        self._reading_node, self._read_failures = node_id, []
        self.manager.read_many(node_id, wanted)

    def _show_reading(self, on: bool) -> None:
        # Not for a file: there is nothing to read, its values are all there.
        self.read_all_btn.setVisible(not on and self.selected_file() is None)
        self.read_bar.setVisible(on)
        self.stop_read_btn.setVisible(on)

    @Slot(int, int, int)
    def _on_read_progress(self, node_id: int, done: int, total: int) -> None:
        self.read_bar.setMaximum(total)
        self.read_bar.setValue(done)

    @Slot(int, int, int, bool)
    def _on_read_finished(self, node_id: int, done: int, total: int, stopped: bool) -> None:
        self._show_reading(False)
        failures, self._read_failures = getattr(self, "_read_failures", []), []
        self._reading_node = None
        if stopped:
            self.ctx.log(f"Node {node_id}: Read all stopped, {done} of {total} objects read")
        if not failures:
            return
        self.ctx.warn(
            f"Node {node_id}: Read all, {len(failures)} of {done} objects could not be read:\n"
            + self.manager.failures_text(node_id, failures)
        )
        totals = totals_text(reason for _index, _sub, reason in failures)
        messages.warning(
            self,
            f"Read all: node {node_id}",
            f"{done - len(failures)} of {done} objects read. "
            f"{len(failures)} could not be read:\n{totals}\n\n"
            "The Event Log lists each one, by name.",
        )

    @Slot(int, int, int, int, int)
    def _on_sdo_progress(self, node_id: int, index: int, sub: int, done: int, total: int) -> None:
        """Say in the cell that a block is being read, and how far it has got."""
        if node_id != self.selected_node() or (item := self._od_item(index, sub)) is None:
            return
        self._updating = True
        item.setText(4, reading_text(done, total))
        self._updating = False

    @Slot(int, int, int, object, object)
    def on_sdo_result(self, node_id: int, index: int, sub: int, value, error) -> None:
        if self.sdo_poll.answer(node_id, index, sub, value, error):
            self._note_poll_result(node_id, index, sub, error)
        elif error and node_id == getattr(self, "_reading_node", None):
            self._read_failures.append((index, sub, error))  # said when Read all is over
        elif error and self.manager.is_stopped(node_id):
            # Refused at once rather than timed out, so a custom pane polling
            # a stopped node would say it many times a second. Once is enough.
            if node_id not in self._stopped_said:
                self._stopped_said.add(node_id)
                self.ctx.warn(
                    f"Node {node_id}: SDO {index:04X}:{sub:02X} failed: {error}. "
                    "Said once while it is stopped."
                )
        elif error:
            self.ctx.warn(f"Node {node_id}: SDO {index:04X}:{sub:02X} failed: {error}")
        if node_id != self.selected_node():
            return
        item = self._od_item(index, sub)
        if item is None:
            return
        self._updating = True
        display = self.manager.display(node_id, index, sub)
        item.setText(4, "error" if error else _cell_text(display, value))
        tip = self._object_tooltip(node_id, index, sub, None if error else value)
        item.setToolTip(4, tip)
        item.setToolTip(1, tip)
        self._updating = False

    def _note_poll_result(self, node_id: int, index: int, sub: int, error) -> None:
        """A failing polled read is said once, and again only after it has read."""
        where = (node_id, index, sub)
        if not error:
            self._poll_failing.discard(where)
        elif where not in self._poll_failing:
            self._poll_failing.add(where)
            self.ctx.warn(
                f"Node {node_id}: polling SDO {index:04X}:{sub:02X} failed: {error}. "
                "Said once until it reads again."
            )

    def _on_poll_ticked(self, on: bool) -> None:
        self.sdo_poll.start() if on else self.sdo_poll.stop()

    # --- PDOs -----------------------------------------------------------------
    @Slot(int, str, dict)
    def on_pdo_update(self, node_id: int, pdo_name: str, values: dict) -> None:
        """A PDO's values into the Live PDOs tab: what the node sends, and what
        it is sent, since another master may be the one sending its RPDOs."""
        if node_id != self.selected_node():
            return
        parent = self._pdo_items.get((pdo_name, None))
        if parent is None:
            direction = direction_text(node_id, self.manager.pdo_direction(node_id, pdo_name))
            parent = QTreeWidgetItem([pdo_name, "", "0", "", direction])
            self.pdos.addTopLevelItem(parent)
            parent.setExpanded(True)
            self._pdo_items[(pdo_name, None)] = parent
            self._pdo_last[pdo_name] = (0, time.monotonic())
        count = self._pdo_counts.get(pdo_name, 0) + 1
        self._pdo_counts[pdo_name] = count
        parent.setText(2, str(count))
        for var_name, value in values.items():
            key = (pdo_name, var_name)
            item = self._pdo_items.get(key)
            if item is None:
                item = QTreeWidgetItem([var_name, "", "", ""])
                parent.addChild(item)
                self._pdo_items[key] = item
            item.setText(1, value_text(Display(), value))

    def _refresh_pdo_rates(self) -> None:
        """Rate over the refresh interval, so the figure reads steadily."""
        now = time.monotonic()
        for pdo_name, count in self._pdo_counts.items():
            last_count, last_time = self._pdo_last.get(pdo_name, (0, now))
            dt = now - last_time
            if dt < 0.45:
                continue
            item = self._pdo_items.get((pdo_name, None))
            if item is not None:
                item.setText(3, f"{(count - last_count) / dt:.1f} Hz")
            self._pdo_last[pdo_name] = (count, now)

    @Slot()
    def clear_live_pdos(self) -> None:
        self.pdos.clear()
        self._pdo_items.clear()
        self._pdo_counts.clear()
        self._pdo_last.clear()


def direction_text(node_id: int, direction: str | None) -> str:
    """Which way a PDO goes, for the Live PDOs tab."""
    if direction == "TPDO":
        return f"TPDO, sent by node {node_id}"
    if direction == "RPDO":
        return f"RPDO, received by node {node_id}"
    return ""


def _hex(value: int | None) -> str:
    return "?" if value is None else f"0x{value:08X}"


def _access(var) -> str:
    return "" if var is None else var.access_type


#: The most bytes of a block shown in a cell. A DOMAIN can be kilobytes, and
#: a row thirty thousand characters wide is a tree nobody can use.
MOST_BYTES_SHOWN = 32


def reading_text(done: int, total: int) -> str:
    """``reading...``, then how far, while a block comes in."""
    if not done:
        return "reading..."
    if total:
        return f"reading... {100 * done // total}% ({done:,} of {total:,} bytes)"
    return f"reading... {done:,} bytes"


def _cell_text(display, value) -> str:
    """A value as the tree shows it, a long block of bytes cut short.

    Cut short it says how long it is, and it is not hex any more, so an edit
    of what is shown is refused rather than written back as the whole block.
    """
    if isinstance(value, bytes | bytearray) and len(value) > MOST_BYTES_SHOWN:
        start = bytes(value[:MOST_BYTES_SHOWN]).hex(" ").upper()
        return f"{start} ... ({len(value):,} bytes)"
    return value_text(display, value)


def _typed_value(var, display, text: str):
    """(raw value, None) for what was typed into a file's tree, or (None, why not).

    What a node would be sent, checked the way a write to a node is: in the
    units shown, and against the limits the file itself declares.
    """
    from canopen.objectdictionary import datatypes

    if var is None:
        return None, "not in this file"
    kind = var.data_type
    text = text.strip()
    if kind not in (datatypes.VISIBLE_STRING, datatypes.UNICODE_STRING):
        text = plain(text, display.choices)  # "Run (1)", or "Run": the number
    if kind in (datatypes.VISIBLE_STRING, datatypes.UNICODE_STRING):
        return text, None
    if kind in (datatypes.OCTET_STRING, datatypes.DOMAIN):
        try:
            return bytes.fromhex(text.replace(" ", "")), None
        except ValueError:
            return None, f"{text!r} is not hex bytes"
    number = as_number(text.split()[0]) if text else None
    if number is None:
        return None, f"{text!r} is not a number"
    raw = display.raw(number) if display.scaled else number
    if why := out_of_range(display, raw):
        return None, why
    if kind in datatypes.FLOAT_TYPES:
        return float(raw), None
    if not float(raw).is_integer():
        return None, f"{text} is not a whole number"
    return int(raw), None
