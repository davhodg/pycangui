# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Main window: connect bar, dockable panes, persistent layout."""

from __future__ import annotations

import shutil
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEventLoop, QSettings, QSignalBlocker, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QDesktopServices,
    QFont,
    QKeySequence,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QInputDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QStatusBar,
)

from pycangui import APP_NAME, __version__
from pycangui.canopen import emcy
from pycangui.canopen.manager import CanopenManager
from pycangui.core import (
    cli,
    file_types,
    rx_checks,
    script_run,
    shortcut,
    timing,
    tx_fields,
    udp_reach,
    workspace_files,
    workspaces,
)
from pycangui.core.channels import ActiveBus, Channels
from pycangui.core.components import COMPONENTS, carry_over, write_readme
from pycangui.core.context import Context
from pycangui.core.dbc import DbcDecoder
from pycangui.core.detect import DEMO_CHANNEL, summarise
from pycangui.core.device import Devices
from pycangui.core.events import ERROR, GOOD, PROBLEMS, EventLog, with_level, with_time
from pycangui.core.excepthook import ExceptionLogger
from pycangui.core.export import write_csv
from pycangui.core.hooks import Hooks
from pycangui.core.logbridge import LogBridge
from pycangui.core.logging import WRITE_FILTER, Recorder
from pycangui.core.pause import described
from pycangui.core.plugins import Plugins
from pycangui.core.signal_share import SignalSender
from pycangui.core.signals import BYTES_PER_SAMPLE, LIMITS, SignalHub, stored_text
from pycangui.core.simnodes import SimulatedNodes
from pycangui.custom_panes import model as custom_model
from pycangui.j1939.manager import J1939Manager
from pycangui.nodes import DEMO, DEMO_NAME
from pycangui.uds.manager import UdsManager
from pycangui.ui import (
    announce,
    clear_menu,
    column_widths,
    event_colours,
    explain,
    folders,
    icons,
    keep_file,
    message_filter,
    messages,
    recording_question,
    text_colours,
    theme,
)
from pycangui.ui.ascii_view import AsciiView, Stream
from pycangui.ui.bus_status import BusStatus
from pycangui.ui.canopen_view import CanopenView
from pycangui.ui.confirm import Confirmations, Remembered, is_real
from pycangui.ui.connect_bar import ConnectBar
from pycangui.ui.console_view import ConsoleView
from pycangui.ui.custom_pane_view import CustomPaneView
from pycangui.ui.database_view import DatabaseView
from pycangui.ui.dbc_watch import DbcWatch
from pycangui.ui.diagnostics import RECENT_PROBLEMS
from pycangui.ui.help_menu import HelpMenu
from pycangui.ui.j1939_view import J1939View
from pycangui.ui.panes import PaneKind, Panes
from pycangui.ui.pause_status import PauseStatus
from pycangui.ui.plugin_app import PluginApp
from pycangui.ui.plugin_manager import (
    INACTIVE_TIP,
    ManagePlugins,
    PluginActions,
)
from pycangui.ui.replay_action import ReplayAction
from pycangui.ui.restore_supplied import RestoreSupplied
from pycangui.ui.scope_view import ScopeView
from pycangui.ui.scripts_menu import ScriptsMenu
from pycangui.ui.simnode_dialog import SimulatedNodeDialog
from pycangui.ui.trace_view import TraceView
from pycangui.ui.tx_fields_dialog import TxFieldsDialog
from pycangui.ui.tx_view import TxView
from pycangui.ui.uds_view import UdsView
from pycangui.ui.workspace_menu import SWITCH_WHILE_CONNECTED, WorkspaceMenu
from pycangui.ui.xcp_view import XcpView
from pycangui.xcp.manager import XcpManager


def window_title() -> str:
    """The workspace is named only when it is not the one everybody has.

    Somebody with a single product should not be able to tell from the window
    that workspaces were built, and a title bar reading "default" would be the
    one place that gave it away.
    """
    name = workspaces.active()
    return f"{APP_NAME} {__version__}" + ("" if name == workspaces.DEFAULT else f" - {name}")


#: A custom pane's dock is named after the pane it shows, so that reopening a
#: workspace reopens the same ones and two of them are two docks.
#: What the Event Log is called in Save all's dialog, and the start of the file name offered.
LOG_NAME = "Event Log"
CUSTOM_PREFIX = "custom:"


def custom_instance(name: str) -> str:
    return f"{CUSTOM_PREFIX}{name}"


def custom_name(instance: str) -> str:
    return instance[len(CUSTOM_PREFIX) :] if instance.startswith(CUSTOM_PREFIX) else instance


# Bumped whenever the set of docks changes. restoreState declines a state
# saved under a different version, so an old layout is replaced by the current
# default instead of being restored with panes missing.
LAYOUT_VERSION = 4

#: Open on a first run. Everything else is one click away in the View menu:
#: nine panes at once is a wall, and which of the protocol panes you want
#: depends entirely on what you have plugged in. These four are the ones
#: that apply whatever is on the bus.
DEFAULT_VISIBLE = ("trace", "tx", "scope", "log")

#: What a protocol pane opens at when it is asked for. A tree beside a
#: table of values, with a toolbar above and a log below, needs room: the
#: 620x460 a new pane gets by default is enough for a trace and not for
#: these.
PROTOCOL_PANE_SIZE = (1000, 700)
#: Set once a workspace's layout has been opened by a version that notes
#: each pane as it is first placed. See _restore_layout.
PLACES_KNOWN_KEY = "panes.places_known"
#: The console is typed into, so it wants width for a line of Python and
#: enough height to see what the last few commands said.
CONSOLE_PANE_SIZE = (900, 520)
#: The sort of pane every custom pane is an instance of.
CUSTOM_KIND = "custom"

#: How near the bottom of the Event Log still counts as being at the bottom,
#: in scrollbar steps. Exactly at the end is too strict: a line arriving
#: while the last one is part-scrolled would then stop following.
AT_END = 4

#: What the window opens at, and what Reset layout puts it back to. Wide,
#: because the trace and the panes beside it are read across rather than down.
#: In QSettings, not the workspace: whether this person has been told, on
#: this machine, where a shortcut is made.
SHORTCUT_TOLD_KEY = "shortcut/told"
#: In QSettings: how far UDP multicast goes -- one of udp_reach.CHOICES.
UDP_REACH_KEY = "udp/reach"
#: Before there were three choices: whether it reached the local network.
OLD_UDP_NETWORK_KEY = "udp/local_network"
#: In QSettings: Signals for pyscopegui, whether signals may be sent to it.
SEND_SIGNALS_KEY = "udp/send_signals"
#: In the workspace: which signals are ticked to send.
SENT_KEY = "signals.sent"
UDP_TIP = (
    "How far pycangui's UDP multicast goes, sent and received alike: udp_multicast\n"
    "channels, and the signals sent to pyscopegui. For this computer, not a\n"
    "workspace; a channel already connected is connected again to follow it."
)
UDP_CHOICES = (
    (
        udp_reach.OFF,
        "Off",
        "No UDP multicast at all: a udp_multicast channel does not connect, one\n"
        "already connected is disconnected, and no signals are sent.",
    ),
    (
        udp_reach.COMPUTER,
        "This computer only",
        "Between programs on this computer. Nothing pycangui sends leaves it, and\n"
        "what another computer sends is dropped.",
    ),
    (
        udp_reach.NETWORK,
        "Local network",
        "This computer and the local network, and no further: every computer on it\n"
        "that has joined a group hears pycangui -- and can send frames into a\n"
        "udp_multicast channel. Use it on a network you trust.",
    ),
)
UDP_SAID = {
    udp_reach.OFF: "UDP multicast is off: udp_multicast channels do not connect, and no "
    "signals are sent.",
    udp_reach.COMPUTER: "UDP multicast stays on this computer: nothing is sent beyond it, "
    "and frames from other computers are dropped.",
    udp_reach.NETWORK: "UDP multicast reaches the local network: every computer on it "
    "that has joined a group hears it, and can send frames into a udp_multicast channel.",
}
SEND_SIGNALS_TIP = (
    "Shows a UDP out column in Signals and Plot: the signals ticked there are sent\n"
    "to pyscopegui, to show beside its instruments and to trigger on. Until one is\n"
    "ticked, only a short note that pycangui is there goes, once a second. Greyed\n"
    "while UDP multicast is off. For this computer; which signals is kept with\n"
    "the workspace."
)
#: In QSettings, like the theme: how somebody likes to read the log, not
#: something about a workspace.
LOG_TIMES_KEY = "event_log/times"
LOG_TIMES_TIP = (
    "The time of day each Event Log line was written, to the second, in front\n"
    "of it: 14:03:27 Warning: ... From the next line on; kept when lines are\n"
    "copied."
)
#: Who holds the pause while a UDS download or upload runs.
UDS_TRANSFER = "UDS transfer"
HISTORY_KEY = "signals.history"
HISTORY_TIP = (
    "How many samples of each decoded signal are kept, for the plot and for\n"
    "Export. Past it the oldest are dropped, so a long trace loses its start:\n"
    "raise it for one that runs longer. It is all held in memory, and only a\n"
    "signal fast enough to fill it uses it."
)
WIDTHS_TIP = "How wide the columns of the lists are, and whether they can be dragged."
WIDTHS_AUTO_TIP = (
    "Every column is as wide as what is in it. Nothing to set, and nothing\n"
    "can be dragged: a long name takes the room it needs."
)
WIDTHS_MANUAL_TIP = (
    "A column fits what is in it up to a limit, and can be dragged to any\n"
    "width, which is remembered. Double-click a column's edge to have it\n"
    "fit its contents again."
)
#: How many clashing names a warning lists before it counts the rest.
MOST_CLASHES = 5
#: Where each database copied into the workspace was copied from: its value in
#: dbc.paths -> the original, so that a newer version of it is noticed.
DBC_SOURCES_KEY = "dbc.sources"
DBCS_CHANGED_TITLE = "A database has changed"
DBCS_CHANGED_TEXT = (
    "{names} {verb} been changed on disk since {pronoun} loaded.\n"
    "\n"
    "Read {pronoun2} again? Frames are decoded by the new version from then on,\n"
    "and a message it no longer has leaves Signals and Plot."
)
DEFAULT_WIDTH = 1400
DEFAULT_HEIGHT = 900

RESET_EVERYTHING = (
    "There is no reset that undoes everything in place, and that is on "
    "purpose: it would mean deleting hook files, simulated nodes and plugins -- "
    "code you wrote -- as a side effect of putting window sizes back.\n\n"
    "A new workspace is the clean slate. It starts with pycangui's own "
    "settings, layout and hook files, and the workspace you are in now is "
    "left exactly as it is, to switch back to whenever you like.\n\n"
    "Two things are yours rather than the workspace's and carry over: the "
    "questions you have told pycangui not to ask again, and the back ends "
    "folder. Both have their own entries in this menu."
)


def saved_udp_reach() -> str:
    """Tools > Settings > UDP multicast as last chosen on this computer."""
    settings = QSettings()
    saved = settings.value(UDP_REACH_KEY, "", type=str)
    if saved in udp_reach.CHOICES:
        return saved
    # Before there were three choices, the network was on or off.
    if settings.value(OLD_UDP_NETWORK_KEY, False, type=bool):
        return udp_reach.NETWORK
    return udp_reach.COMPUTER


class MainWindow(QMainWindow):
    #: Open this workspace instead. Emitted rather than acted on, because a
    #: switch is a full reload and the window that asks is the one that goes:
    #: something outside it has to close it and open the next.
    reopen_requested = Signal(str)
    #: The window is going. Emitted before anything is torn down and while the
    #: buses are still open, because something that has left equipment in a
    #: state needs one last chance to take it back -- and a signal sent after
    #: the channels had closed would be a chance in name only.
    closing = Signal()
    #: Straight after ``closing``, once every slot of it has run: plugins'
    #: helpers stop here, so a last write sent on ``closing`` through another
    #: plugin's helper still gets there.
    closing_last = Signal()
    #: Up, and the startup hook has run: what ``--run`` waits for, so that a
    #: script finds the channels the workspace or the hook connected.
    started = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(window_title())
        self.resize(DEFAULT_WIDTH, DEFAULT_HEIGHT)
        self.setDockNestingEnabled(True)  # full grid layouts, not just the four edges

        #: Every channel. ``self.bus`` is whichever one is selected, wearing a
        #: single bus's interface, so the protocol stacks need not know about
        #: channels at all.
        self.channels = Channels()
        self.bus = ActiveBus(self.channels)

        # --- log pane first: everything else reports into it -----------------
        #: True from the moment the window starts closing, so that what is
        #: torn down on the way out is not reported as if somebody did it.
        self._closing = False
        self.log = QPlainTextEdit()
        text_colours.follow_lines(self.log)
        self.log.setAccessibleName("Event Log")
        self.log.setReadOnly(True)
        # Everything is kept, however long the session: the line that matters
        # is often the first of a thousand, and a log that drops its oldest
        # lines drops exactly that one. Clear all, on the right-click, empties it.
        self.log.setMaximumBlockCount(0)
        #: Every line said to the user arrives here with a level, and this is
        #: the only thing that writes to the pane. Warnings and errors open it
        #: if it has been closed; notes do not.
        self.events = EventLog()
        #: The last warnings and errors, for Help > Diagnostics: (time, level, text).
        self.recent_problems: deque[tuple[str, str, str]] = deque(maxlen=RECENT_PROBLEMS)
        self._log_times = QSettings().value(LOG_TIMES_KEY, False, type=bool)
        self._surfacing = False
        self.events.posted.connect(self._on_event)
        self.announcer = announce.Announcer(self)
        self.events.announced.connect(self.announcer.say)

        # --- user context, hooks, protocol managers -------------------------
        self.ctx = Context(events=self.events)
        # Once there is somewhere to save to: Save all is on it too.
        clear_menu.add(self.log, self.ctx, LOG_NAME)
        #: python-can says everything through the logging module and nothing
        #: through return values -- a wrong bitrate is reported there and
        #: nowhere else, so without this it looks like an idle bus.
        self.log_bridge = LogBridge(self.events.post)
        #: Started with pythonw, which has no console, so a traceback from a
        #: Qt slot would otherwise go nowhere at all -- see the module.
        self.exceptions = ExceptionLogger(self.events.post)
        self.exceptions.install()
        timing.mark("log bridge")
        self.hooks = Hooks(self.ctx)
        timing.mark("hook files")
        #: Shared so that agreeing once covers connecting, transmitting and
        #: replaying rather than each asking again.
        self.confirm = Confirmations(Remembered())
        #: The rest of the bus, written in Python. Reachable from the console
        #: and from a startup hook, because standing up the devices a test
        #: needs is setup, and setup belongs in a file.
        self.nodes = SimulatedNodes(
            self.ctx,
            channels=self.channels,
            may_transmit=self._nodes_may_transmit,
            parent=self,
        )
        #: What it was called until the rename, and what a hook file or a
        #: console habit written before it still says. An alias costs a
        #: line; breaking somebody's startup hook costs them an evening.
        self.vnodes = self.nodes
        timing.mark("simulated nodes")
        # Before anything is built from them: the Connect bar lists the CAN
        # interfaces, and the UDS and XCP managers build their component
        # straight away, so one of yours has to be registered by then.
        for said in carry_over(self.ctx.user_dir, self.ctx.settings):
            self.events.information(f"Components: {said}")
        COMPONENTS.load_user_components(
            self.ctx.components_dir, self.events.information, self.events.warning
        )
        write_readme(self.ctx.components_dir)
        timing.mark("components")

        # --- toolbar ---------------------------------------------------------
        self.connect_bar = ConnectBar(self.channels, self.ctx)
        self.addToolBar(self.connect_bar)
        self.connect_bar.connect_requested.connect(self._connect_active)
        self.connect_bar.disconnect_requested.connect(self._disconnect_active)
        self.record_action = icons.beside(self.connect_bar.addAction("Record"), icons.RECORD)
        self.record_action.setCheckable(True)
        self.record_action.setToolTip("Record every connected channel to a log file")
        self.record_action.toggled.connect(self._toggle_record)
        # Reached with Tab like the buttons beside it: a toolbar's own are not.
        self.connect_bar.widgetForAction(self.record_action).setFocusPolicy(Qt.TabFocus)
        self.replay = ReplayAction(self.connect_bar, self.channels, self.ctx, self.confirm)

        self.canopen = CanopenManager(self.bus, self.hooks)
        #: Names plugins have put in the Python Console and scripts: ``ecat``.
        self.plugin_names: dict[str, object] = {}
        #: What plugins drive: CANopen nodes, and a plugin's own later.
        self.devices = Devices(self.canopen)
        self.uds = UdsManager(self.bus, self.hooks, self.ctx)
        self.j1939 = J1939Manager(self.bus, self.hooks)
        self.signals = SignalHub()
        self.dbc = DbcDecoder()
        # Before the panes, so each Signals and Plot list can show what is sent.
        self.sender = SignalSender(self.signals, self.bus.now, self._signal_limits, self)
        self.sender.set_all_sent(self.ctx.settings.get(SENT_KEY, []) or [])
        self.sender.sent_changed.connect(self._on_sent_changed)
        self.sender.said.connect(
            lambda text, warn: (self.events.warning if warn else self.events.information)(text)
        )
        self.xcp = XcpManager(self.bus, self.hooks, self.signals, self.ctx)
        # What the hook files' examples reach for, and what the Python
        # Console has under the same names. A hook is handed ctx and
        # nothing else, so anything it is shown doing has to be on it.
        self.ctx.bus = self.bus
        self.ctx.channels = self.channels
        self.ctx.canopen = self.canopen
        self.ctx.uds = self.uds
        self.ctx.j1939 = self.j1939
        self.ctx.xcp = self.xcp
        # pycangui's own traffic: a pause holds back what it sends by itself
        # and Stop all ends everything that repeats (core/pause.py). The
        # panes, the XCP manager, simulated nodes and plugins hear it from
        # ctx.pause themselves; these are what has no ctx to hear it from.
        pause = self.ctx.pause
        pause.changed.connect(self.canopen.set_paused)
        pause.changed.connect(self._say_paused)
        pause.stop_all_requested.connect(self._stop_all_transmits)
        pause.stop_all_requested.connect(self._say_stopped_all)
        self.uds.transferring.connect(self._uds_transferring)
        self.recorder = Recorder(self.channels)  # every connected channel
        # The window's own, so destroyed with it. Each is a QObject with no
        # parent, with signals connected to lambdas that hold the window: Qt
        # keeps those, Python cannot see them, and so it could never free the
        # loop -- every window closed, by a workspace switch or by a test,
        # stayed in memory for good, and a test run slowed to a crawl.
        for owned in (
            self.channels,
            self.bus,
            self.canopen,
            self.uds,
            self.j1939,
            self.signals,
            self.xcp,
            self.recorder,
            self.ctx.pause,
        ):
            owned.setParent(self)
        # Not the Event Log or the exception hook: Python's and Qt's hooks are
        # set to them, and a window put away without closing -- a test's --
        # would leave the hooks calling into an object Qt had destroyed.

        # --- panes -----------------------------------------------------------
        #: Every dock, and how many of each kind there can be. The window
        #: names a pane to open it and then leaves it alone: a second trace
        #: costs a registration rather than a rewrite, and a plugin or a
        #: workspace opens one through the same door.
        #: What names a frame in the trace. A list rather than four calls
        #: on each trace, so that a plugin can join in and every trace --
        #: including one opened later -- agrees about what things are called.
        # In order of who knows best: a database somebody loaded names what
        # it was written to name, and each protocol speaks only where it has
        # been told what it is looking at.
        self._labellers = [
            self.dbc.message_name,
            self.canopen.classify,
            self.uds.classify,
            self.j1939.classify,
            self.xcp.classify,
        ]
        # Counters and checksums of received messages, checked first: a frame
        # found wrong is marked before any trace is given it, so connected
        # before the first trace is made -- slots run in the order connected.
        self.rx_checks = rx_checks.Checker(
            message_by_name=self.dbc.message_by_name,
            hook=lambda name, can_id, data: self.hooks.call(
                "transmit", "checksum", name, can_id, data
            ),
        )
        for problem in self.rx_checks.load(self.ctx.settings.get(rx_checks.SETTING, [])):
            self.events.warning(problem)
        self.channels.frames.connect(self._check_frames)
        self.panes = Panes(self, self.ctx)
        self.panes.pane_shown.connect(self._on_pane_shown)
        self._register_panes()
        #: pycangui's own sorts of pane, told apart in the View menu from the
        #: ones plugins add and the custom ones you build.
        self._own_kinds = set(self.panes.kinds) - {CUSTOM_KIND}
        # The first of each kind is named after its kind, so every layout and
        # setting written before any of this existed still names its own pane.
        self.trace = self.panes.view(self.panes.add("trace"))
        self.scope = self.panes.view(self.panes.add("scope"))
        # The two halves stay reachable by name: the Python console and the
        # docs refer to window.signals_view and window.plot.
        self.signals_view = self.scope.signals_view
        self.plot = self.scope.plot
        # Opened in the order the View menu should list them, which is by what
        # they are for: what is on the bus and what you put on it, then the
        # protocol panes, then what the tool has to say for itself.
        self.tx = self.panes.view(self.panes.add("tx"))
        self.database_view = self.panes.view(self.panes.add("database"))
        self._canopen_pane = self.panes.add("canopen")
        self.canopen_view = self.panes.view(self._canopen_pane)
        self.canopen_view.add_to_custom_pane.connect(self._add_to_custom_pane)
        self.uds_view = self.panes.view(self.panes.add("uds"))
        self.j1939_view = self.panes.view(self.panes.add("j1939"))
        self.xcp_view = self.panes.view(self.panes.add("xcp"))
        self.panes.add("log")
        self._open_ascii_panes()
        self.console = self.panes.view(self.panes.add("console"))
        self._arrange_default()

        self.setStatusBar(QStatusBar())
        self.bus_status = BusStatus(self.channels, ctx=self.ctx)
        self.statusBar().addWidget(self.bus_status, 1)
        self.pause_status = PauseStatus(self.ctx.pause)
        self.statusBar().addPermanentWidget(self.pause_status)
        self._frame_count = 0
        self._status_timer = QTimer(self, interval=500, timeout=self._update_status)
        self._status_timer.start()

        # --- wiring ----------------------------------------------------------
        self.channels.frames.connect(self._decode_frames)
        # A channel gets back the filter this workspace last put on it, and
        # a new one gets whatever was saved under its name before.
        message_filter.restore(self.ctx, self.channels)
        self.channels.channel_added.connect(self._restore_filter)
        # One clock for both places a filter is shown, so the toolbar button
        # and the status bar dot are never caught in opposite phases.
        self.bus_status.blinked.connect(self.connect_bar.refresh_filter)
        self.recorder.state.connect(self._on_record_state)
        self.recorder.error.connect(self.events.error)
        self.recorder.note.connect(self.events.information)
        self.canopen.rpdos_read.connect(lambda _n: self._refresh_transmit_sources())
        self.canopen.pdo_update.connect(self._on_pdo_update)
        self.canopen.emcy.connect(self._on_emcy)
        self.channels.frames.connect(self._count_frames)
        self.channels.state_changed.connect(self._on_channel_state)
        # Queued: disconnected is emitted *before* the bus is torn down, so
        # asking straight away would still see it connected.
        self.channels.state_changed.connect(lambda *_a: self._sync_demo(), Qt.QueuedConnection)
        self.nodes.changed.connect(self._demo_nodes_changed)
        self.channels.error.connect(self._on_error)
        self.channels.note.connect(self.events.information)
        self.channels.warning.connect(self.events.warning)

        timing.mark("panes built")
        # --- menus & layout persistence --------------------------------------
        file_menu = self.menuBar().addMenu("&File")
        icons.beside(file_menu.addAction("Load DBC...", self._load_dbc_dialog), icons.OPEN)
        # Built as it opens: which databases are loaded changes while the
        # window is up, and a list made once at startup would name the wrong
        # files. Remove all is the last item rather than the only one, so a
        # database that has moved can be dropped without losing the others.
        self.dbc_menu = icons.beside(file_menu.addMenu("Remove DBC"), icons.REMOVE)
        explain.in_menu(self.dbc_menu)
        self.dbc_menu.aboutToShow.connect(self._build_dbc_menu)
        file_menu.addSeparator()
        imported = icons.beside(
            file_menu.addAction("Import signals...", self._import_signals), icons.OPEN
        )
        imported.setToolTip(
            "Read the signals out of a measurement file -- MDF or MF4 -- and\n"
            "put them on the plot beside the live ones. A CAN log holds\n"
            "frames and is replayed instead; this holds signals somebody has\n"
            "already decoded."
        )
        export = icons.beside(
            file_menu.addAction("Export signals...", self._export_signals), icons.EXPORT
        )
        export.setToolTip(
            "Write every decoded signal to a CSV: DBC signals, CANopen PDO\n"
            "values and XCP measurements alike. Recording writes raw CAN,\n"
            "which means decoding it again elsewhere to get back what is\n"
            "already on screen here."
        )
        # Here as well as on the toolbar, which at large text runs out of
        # room and puts it behind its arrow. Its words change instead of a
        # tick: no menu has both ticks and icons.
        self.record_item = icons.beside(
            file_menu.addAction("Record...", self.record_action.toggle), icons.RECORD
        )
        file_menu.addSeparator()
        self.scripts_menu = ScriptsMenu(self, self.ctx)
        self.scripts_menu.install(file_menu)
        self.scripts_menu.run_wanted.connect(self.run_script_in_console)
        self.console.ran.connect(self.scripts_menu.remember)
        file_menu.addSeparator()
        self.workspace_menu = WorkspaceMenu(self, self.ctx)
        self.workspace_menu.install(file_menu)
        self.workspace_menu.switch_requested.connect(self._switch_workspace)
        self.workspace_menu.arrangement_wanted.connect(self.save_arrangement)
        file_menu.addSeparator()
        quit_action = icons.beside(file_menu.addAction("Exit", self.close), icons.EXIT)
        quit_action.setMenuRole(QAction.QuitRole)  # the Apple menu, where there is one
        quit_action.setShortcut(QKeySequence.Quit)
        # Resolved against the workspace: a file kept in it is remembered
        # relative to it, so that it is found wherever the workspace is.
        workspace = self.ctx.workspace_dir
        #: Notices a database being changed on disk, and asks whether to read it again.
        self.dbc_watch = DbcWatch(self)
        self.dbc_watch.changed.connect(self._dbcs_changed)
        for value in self.ctx.settings.get("dbc.paths", []):
            self._load_dbc(str(workspace_files.resolve(value, workspace)))
        self._watch_dbcs()
        timing.mark("databases")
        if a2l := self.ctx.settings.get("xcp.a2l"):
            a2l = workspace_files.resolve(a2l, workspace)
            if not a2l.exists():
                # Said, like a database that has moved, rather than passed
                # over in silence: the XCP pane opens with no parameters and
                # nothing to explain where they went.
                self.events.warning(f"A2L not found: {a2l}. Remove A2L in the XCP pane clears it.")
            else:
                try:
                    self.xcp.load_a2l(str(a2l))
                except Exception as exc:
                    self.events.warning(f"A2L load failed: {exc}")
        timing.mark("A2L")

        #: One action in two menus. The View menu is where you reach for it
        #: while arranging panes; Tools > Reset is where you reach for it
        #: when putting things back, beside the other two. Parented to the
        #: window rather than to either menu, because the View menu is
        #: rebuilt and clear() deletes the actions a menu owns.
        self.reset_layout_action = QAction("Reset layout", self)
        self.reset_layout_action.setToolTip(
            "Put every pane back where it starts, hide the ones that start\n"
            "hidden, and put the window back to the size it opens at.\n"
            "Nothing else is touched."
        )
        self.reset_layout_action.triggered.connect(self._reset_layout)
        # No icon: it is in the View menu, whose panes are ticks, and Qt gives
        # a menu with both a column for each -- and in Tools > Reset it would
        # be the only entry with one.
        self.view_menu = self.menuBar().addMenu("&View")
        #: Pane name -> its entry in the View menu. See ``_pane_action``.
        self._view_actions: dict[str, QAction] = {}
        self.view_menu.aboutToShow.connect(self._tick_view_menu)
        self._build_view_menu()
        # Deferred by a turn of the loop: adding or removing a pane is usually
        # this menu's own action doing it, and clearing a menu while it is
        # delivering a click is not somewhere to be.
        self.panes.changed.connect(lambda: QTimer.singleShot(0, self, self._build_view_menu))

        #: The demo device: the shipped example nodes, running while a
        #: channel is connected to the bus the demo is advertised on.
        self._demo: list = []
        #: Set when somebody stops one from the Simulated nodes dialog, so
        #: that the next channel event does not helpfully start it again.
        #: Cleared when the channel goes, because reconnecting is asking.
        self._demo_stopped_by_hand = False
        tools_menu = self.menuBar().addMenu("&Tools")
        explain.in_menu(tools_menu)
        # Each section is the thing itself first and its folder second, in
        # every menu, so the folder is always found in the same place.
        reload_hooks = icons.beside(
            tools_menu.addAction("Reload hooks", self._reload_hooks), icons.RELOAD
        )
        reload_hooks.setToolTip(
            "Read the hook files again, so that an edit takes effect without\n"
            "restarting. Nothing on disk is changed."
        )
        icons.beside(
            tools_menu.addAction("Open hooks folder", self._open_hooks_folder), icons.FOLDER
        )
        # Components are the other user folder, and nothing to do with hooks:
        # a separate section so the two are not read as one list.
        tools_menu.addSeparator()
        listed = icons.beside(
            tools_menu.addAction("List components", self._list_components), icons.LIST
        )
        listed.setToolTip(
            "Print to the Event Log every component pycangui is using or could\n"
            "use -- CAN interfaces you have added, ISO-TP transports, XCP and\n"
            "CCP engines -- with where each came from and which is in use."
        )
        folder = icons.beside(
            tools_menu.addAction("Open custom components folder", self._open_components_folder),
            icons.FOLDER,
        )
        folder.setToolTip(
            "Where a component of your own goes: a Python file here adds one,\n"
            "or replaces a built-in one by registering the same name. The\n"
            "built-in ones are part of pycangui and are not in this folder, so\n"
            "it is empty until you put something in it. Read at startup."
        )
        tools_menu.addSeparator()
        simulated = icons.beside(
            tools_menu.addAction("Simulated nodes...", self._simulated_nodes), icons.MANAGE
        )
        simulated.setToolTip(
            "Devices pycangui pretends to be, so a real one has something\n"
            "to talk to. Each is a Python file in the workspace you can edit."
        )
        nodes = icons.beside(
            tools_menu.addAction("Open nodes folder", self._open_nodes_folder), icons.FOLDER
        )
        nodes.setToolTip(
            "The Python files the simulated nodes are made from, one per\n"
            "kind of device. Kept in the workspace, beside the hooks."
        )
        # Also on the status bar's right-click, where what they do is shown;
        # here for the keyboard.
        tools_menu.addSeparator()
        tools_menu.addAction(self.pause_status.pause_action)
        tools_menu.addAction(self.pause_status.stop_action)
        tools_menu.addSeparator()
        # Together, because "put something back the way it was" is one thing
        # to go looking for, and entries scattered down a menu are
        # names to remember instead of one.
        self.reset_menu = icons.beside(tools_menu.addMenu("Reset"), icons.RESET)
        explain.in_menu(self.reset_menu)
        self.reset_menu.addAction(self.reset_layout_action)
        forget = self.reset_menu.addAction("Forget remembered folders", self._forget_folders)
        forget.setToolTip(
            "A file dialog opens where that sort of file was last used -- an EDS\n"
            "where the last EDS was, a firmware image where the last image was.\n"
            "This puts them all back to pycangui's own folders."
        )
        ask_again = self.reset_menu.addAction("Re-enable all confirmations", self._ask_again)
        ask_again.setToolTip(
            "Bring back every confirmation you told pycangui not to ask again:\n"
            "joining a bus, transmitting and replaying."
        )
        restore = self.reset_menu.addAction("Restore supplied files...", self._restore_supplied)
        restore.setToolTip(
            "Put pycangui's own version of a hook or simulated node file back --\n"
            "to undo an edit, or to take a newer one over your changes. Yours is\n"
            "renamed rather than deleted, so nothing you wrote is lost."
        )
        stubs = self.reset_menu.addAction("Restore deleted hooks", self._update_hook_stubs)
        stubs.setToolTip(
            "Hooks a new version adds arrive by themselves, so this is only\n"
            "for getting back one you deleted: it appends every hook your\n"
            "files do not have, leaving what you have written alone."
        )
        self.reset_menu.addSeparator()
        everything = self.reset_menu.addAction("Reset everything...", self._reset_everything)
        everything.setToolTip(
            "Which is a new workspace, rather than anything undone in place --\n"
            "so the one you are in now is still there to go back to."
        )
        # What is set and left, apart from what is done: Tools had grown a
        # mixture of the two. A submenu rather than a menu of its own on the
        # bar, because most of pycangui's settings live where they are used
        # -- a channel's on the connect bar, CANopen's in its pane -- and a
        # menu called Settings would look like the place for all of them.
        self.settings_menu = settings_menu = icons.beside(
            QMenu("Settings", tools_menu), icons.SETTINGS
        )
        explain.in_menu(settings_menu)
        tools_menu.insertMenu(self.reset_menu.menuAction(), settings_menu)
        verbose = settings_menu.addAction("Verbose CAN logging")
        verbose.setCheckable(True)
        verbose.setToolTip("Relay the CAN libraries' info messages to the event log too")
        verbose.toggled.connect(self._set_verbose_logging)
        self.log_times = settings_menu.addAction("Time on Event Log lines")
        self.log_times.setCheckable(True)
        self.log_times.setChecked(self._log_times)
        self.log_times.setToolTip(LOG_TIMES_TIP)
        self.log_times.toggled.connect(self._set_log_times)
        self.strict_dbc = settings_menu.addAction("Strict DBC checks")
        self.strict_dbc.setCheckable(True)
        self.strict_dbc.setChecked(bool(self.ctx.settings.get("dbc.strict", True)))
        self.strict_dbc.setToolTip(
            "Check that a database is well formed -- no overlapping signals, none "
            "running past the end of its message -- and ask before loading one that "
            "is not. Turn it off to load them without being asked."
        )
        self.strict_dbc.toggled.connect(self._set_strict_dbc)
        # In QSettings, with this computer: whether its frames may leave it is
        # about the machine and the network it is on, not about a workspace.
        self.udp_menu = self._udp_menu()
        settings_menu.addMenu(self.udp_menu)
        self.theme_menu = theme.menu(self)
        settings_menu.insertMenu(verbose, self.theme_menu)
        self.icons_action = QAction(icons.TITLE, settings_menu)
        self.icons_action.setCheckable(True)
        self.icons_action.setChecked(icons.shown())
        self.icons_action.setToolTip(icons.TIP)
        self.icons_action.toggled.connect(icons.set_shown)
        icons.on_standard_menus(QApplication.instance())  # Qt's own text menus too
        settings_menu.insertAction(verbose, self.icons_action)
        self.history_menu = self._history_menu()
        settings_menu.addMenu(self.history_menu)
        self.widths_menu = self._widths_menu()
        settings_menu.addMenu(self.widths_menu)
        # Below the line: not how pycangui behaves, but how this copy of it
        # is set up on this machine. Neither is offered on macOS.
        if shortcut.start() is not None or file_types.command() is not None:
            settings_menu.addSeparator()
        # For a source folder and for pip: the installer makes its own entries.
        self.shortcut_action = self.desktop_action = None
        if shortcut.start() is not None:
            for place in shortcut.places():
                name = shortcut.place_name(place)
                action = settings_menu.addAction(
                    f"Add shortcut to {name}", lambda place=place: self._add_shortcut(place)
                )
                action.setToolTip(
                    f"Start pycangui from the {name}. From a source folder the entry\n"
                    "starts the launcher, so after a pull it still picks up new\n"
                    "libraries, as double-clicking the launcher does. Replaces one\n"
                    "made before."
                )
                if place == shortcut.ON_DESKTOP:
                    self.desktop_action = action
                else:
                    self.shortcut_action = action
        # For every way of getting pycangui: the installer offers it as a
        # task, and this is for a source folder, pip, or a task left unticked.
        self.file_types_action = None
        if file_types.command() is not None:
            self.file_types_action = settings_menu.addAction(
                "Open .dcf, .eds and .dbc files with pycangui", self._register_file_types
            )
            self.file_types_action.setToolTip(
                "Offer this pycangui in Open with for CANopen DCF and EDS files and\n"
                "CAN databases, so double-clicking one opens it in the CANopen pane\n"
                "or loads it. For you only, and not made the default: another tool\n"
                "that has them keeps them."
            )

        #: A menu of its own rather than a corner of Tools: a plugin adds
        #: screens and commands, and Tools is where the tool's own settings
        #: live. It is also the answer to "what have I got installed", which
        #: is not a question Tools would ever be asked.
        self.plugins_menu = self.menuBar().addMenu("&Plugins")
        explain.in_menu(self.plugins_menu)

        self.help_menu = HelpMenu(self)
        # Loaded after the menus exist, because a plugin may add entries to
        # them, and before the layout is restored, because a plugin's pane has
        # to exist for restoreState to be able to put it back where it was.
        self._plugin_menus: dict[str, QMenu] = {}
        #: What _mirror_panes put in each plugin's menu, taken out again next time.
        self._pane_mirrors: dict[str, list[QAction]] = {}
        self.plugins_menu.aboutToShow.connect(self._mirror_all_panes)
        self.plugins = Plugins(
            folder=self.ctx.workspace_dir / "plugins",
            disabled=self._disabled_plugins(),
            make_app=lambda name: PluginApp(self, name),
            log=self.events.information,
            warn=self.events.warning,
        )
        self.plugin_actions = PluginActions(self, self.ctx, self.plugins)
        self.plugin_actions.changed.connect(self._plugins_changed)
        self._manage_dialog: ManagePlugins | None = None  # made the first time it is asked for
        for said in self.plugin_actions.retire_built_in():
            self.events.information(said)
        self.plugins.load_all()
        timing.mark("plugins")
        self._build_plugins_menu()
        self._say_how_to_add_a_shortcut()
        self.panes.restore_instances()
        self._build_view_menu()
        self._restore_layout()
        self.panes.restore_state()
        timing.mark("layout restored")
        # Last, and deferred until the window is actually on screen: a startup
        # hook that connects a real bus raises the bitrate question, and a
        # modal dialog in front of a window that has not been shown yet is a
        # dialog with nothing behind it.
        QTimer.singleShot(0, self._run_startup_hook)
        # The detached windows were put back before this one was shown, so
        # it came up in front of them: a pane left on a second screen, hidden
        # behind the main window, might as well have been closed.
        QTimer.singleShot(0, self.panes.raise_detached)

    # --- helpers -------------------------------------------------------------
    def _run_startup_hook(self) -> None:
        """Tell a workspace's own code that the window is up.

        The one hook that answers no question: it is the setup somebody would
        otherwise do by hand every morning. Nothing it does can stop pycangui
        starting -- ``hooks.call`` reports a traceback to the Event Log and
        carries on -- because the tool needed to fix a broken startup hook is
        the one that would not have started.
        """
        if self._closing:  # closed again before the event loop got here
            return
        self.hooks.call("startup", "on_startup", self)
        self.started.emit()

    def open_files(self, files: list[Path]) -> None:
        """Files from the command line, or double-clicked while this was open.

        A DCF or EDS goes to the CANopen pane as a row of its own; a database
        is loaded as File > Load DBC loads one, and the Database pane shown.
        The window comes forward: somebody double-clicked it to look at it.
        """
        opened = loaded = False
        for path in files:
            if path.suffix.lower() in cli.CANOPEN_FILES:
                opened = self.canopen_view.open_file(path) is not None or opened
            elif path.suffix.lower() in cli.DATABASES:
                loaded = self.load_dbc_file(str(path)) or loaded
            else:
                self.events.warning(
                    f"{path.name}: pycangui opens a DCF, an EDS or a CAN database, not this"
                )
        if opened:
            self.panes.show(self._canopen_pane)
        if loaded:
            self.panes.show("database")
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        self.raise_()
        self.activateWindow()

    def run_script(self, path: Path) -> int:
        """Run a script given with ``--run``, saying so in the Event Log. Returns
        its exit code."""
        self.events.information(f"Running {path}")
        code = script_run.run(
            path, self._console_namespace(), self.events.information, self.events.warning
        )
        said = self.events.good if code == 0 else self.events.error
        said(f"{path.name} finished: exit code {code}")
        return code

    def connect_channel(
        self,
        name: str,
        interface: str,
        channel: str,
        bitrate: int,
        fd: bool = False,
        data_bitrate: int = 0,
        extra: dict | None = None,
    ) -> bool:
        """Join a bus on a named channel, exactly as the Connect button does.

        The sanctioned way for a hook or a plugin to connect, and the reason it
        exists is the question rather than the connection: joining a real bus
        asks about the bitrate once a session, and code reaching for
        ``channels.get(name).connect_bus(...)`` would go round that. A
        workspace is a folder that gets copied and handed to someone else, so
        one that silently joined a live bus when they opened it is exactly the
        thing to make the awkward path rather than the easy one.
        """
        bus = self.channels.get(name)
        if bus is None:
            self.events.warning(f"No channel called {name!r}")
            return False
        if not self._may_connect(name, interface, channel, bitrate, fd, extra):
            return False
        bus.connect_bus(interface, channel, bitrate, fd, extra, data_bitrate)
        if bus.is_connected and name == self.channels.active:
            self.connect_bar.set_connected(True)
        return bus.is_connected

    def _simulated_nodes(self) -> None:
        """Tools > Simulated nodes. Not modal: a node started here is meant to
        be watched in the trace, and a dialog held over the top of it would be
        an odd way to arrange that."""
        if getattr(self, "_simnode_dialog", None) is None:
            self._simnode_dialog = SimulatedNodeDialog(self, self.nodes, self.channels)
        self._simnode_dialog.refresh()
        self._simnode_dialog.show()
        self._simnode_dialog.raise_()

    def _nodes_may_transmit(self, channels: list[str]) -> bool:
        """Ask before a simulated node goes onto real equipment.

        A node transmits, and transmitting onto a real bus is the thing
        pycangui asks about everywhere else; one that joined quietly would be
        the hole in that. Asked once for the whole node rather than once per
        channel, because a gateway stands on two and a dialog that appears
        twice for one action is one people learn to dismiss.

        A virtual channel asks nothing, as everywhere else.
        """
        real = [
            name
            for name in channels
            if (bus := self.channels.get(name)) is not None and is_real(bus.interface)
        ]
        if not real:
            return True
        where = ", ".join(real)
        return self.confirm.ask(
            self,
            f"simnode:{where}",
            "Run a simulated node on a real CAN bus?",
            f"{where} is connected to real equipment.\n\n"
            "A simulated node transmits: it will put frames onto that bus, and "
            "the devices on it will act on them.\n\n"
            "Start the node here?",
        )

    def _console_namespace(self) -> dict:
        """What scripts and the console see. Keep names stable: users rely on them."""

        def send(can_id: int, data, ext: bool = False, fd: bool = False) -> None:
            self.bus.send(can_id, bytes(data), extended=ext, fd=fd)

        def wait(seconds: float) -> None:
            """A script's sleep: frames, answers and timers go on arriving,
            where time.sleep would stop the window and everything in it."""
            loop = QEventLoop()
            QTimer.singleShot(max(0, int(seconds * 1000)), loop.quit)
            loop.exec()

        return {
            **self.plugin_names,  # first, so that none of them can hide one of these
            "ctx": self.ctx,
            "bus": self.bus,  # the selected channel
            "channels": self.channels,
            "canopen": self.canopen,
            "uds": self.uds,
            "j1939": self.j1939,
            "xcp": self.xcp,
            "hooks": self.hooks,
            "nodes": self.nodes,
            "window": self,
            "recorder": self.recorder,
            "send": send,
            "wait": wait,
        }

    # --- panes ---------------------------------------------------------------
    def _register_panes(self) -> None:
        """What sorts of pane there are, and which of them there can be several of.

        The test for a second instance is what it would show. A trace filtered
        differently, a plot of other signals, another identifier read as text
        and a transmit list of other messages are each a different view or a
        different job; a second Event Log is the same log twice, and a second
        UDS pane is two faces on one session.

        The order here is the order of the View menu, and it is deliberate:
        the panes that work on any bus first (trace, transmit, signals, then
        the two logs), the protocol panes after them, and the two that are
        about pycangui rather than about the bus -- a custom pane and the
        console -- at the end. Somebody who has not chosen a protocol yet
        should not have to read past four of them to find the trace.
        """
        for kind in (
            PaneKind(
                # "CAN Trace" rather than "Trace": worth saying what is being
                # traced. Not "Raw", which would undersell a pane that names
                # the protocol and the DBC message of every frame; and not
                # "Message", because what it lists is frames -- error frames
                # included, and those are not messages at all.
                "trace",
                "CAN Trace",
                Qt.LeftDockWidgetArea,
                self._new_trace,
                several=True,
                shutdown=self._drop_trace,
            ),
            PaneKind(
                # "CAN Transmit" for the same reason as "CAN Trace", and next
                # to it in the menu: sending frames is the other half of
                # watching them, and the two belong together rather than with
                # a signal plot in between.
                "tx",
                "CAN Transmit",
                Qt.BottomDockWidgetArea,
                self._new_transmit,
                several=True,
                shutdown=self._close_transmit,
            ),
            PaneKind(
                "scope",
                "Signals and Plot",
                Qt.LeftDockWidgetArea,
                self._new_scope,
                several=True,
            ),
            PaneKind(
                # After the three it serves, and before the logs: it is about
                # what is on the bus, where they are about what happened.
                "database",
                "Database",
                Qt.RightDockWidgetArea,
                self._new_database,
                detached_first=True,
                floating_size=PROTOCOL_PANE_SIZE,
            ),
            PaneKind("log", "Event Log", Qt.BottomDockWidgetArea, lambda _name: self.log),
            PaneKind(
                "ascii",
                "ASCII Log",
                Qt.BottomDockWidgetArea,
                self._new_ascii,
                several=True,
                shutdown=self._drop_ascii,
                floating_first=True,
            ),
            PaneKind(
                "canopen",
                "CANopen",
                Qt.RightDockWidgetArea,
                lambda _name: CanopenView(
                    self.canopen,
                    self.hooks,
                    self.ctx,
                    signals=self.signals,
                    now=self.bus.now,
                    confirm=self.confirm,
                ),
                detached_first=True,
                floating_size=PROTOCOL_PANE_SIZE,
            ),
            PaneKind(
                "uds",
                "UDS",
                Qt.RightDockWidgetArea,
                lambda _name: UdsView(self.uds, self.ctx, self.confirm, self.j1939),
                detached_first=True,
                floating_size=PROTOCOL_PANE_SIZE,
            ),
            PaneKind(
                "j1939",
                "J1939",
                Qt.RightDockWidgetArea,
                lambda _name: J1939View(self.j1939, self.ctx, self.confirm),
                detached_first=True,
                floating_size=PROTOCOL_PANE_SIZE,
            ),
            PaneKind(
                "xcp",
                # Named for both, since one pane drives either: the kind is
                # still "xcp" so that a layout or a setting written before
                # CCP existed still names its own pane.
                "XCP / CCP",
                Qt.RightDockWidgetArea,
                lambda _name: XcpView(self.xcp, self.ctx, self.confirm),
                detached_first=True,
                floating_size=PROTOCOL_PANE_SIZE,
            ),
            PaneKind(
                CUSTOM_KIND,
                "Custom pane",
                Qt.RightDockWidgetArea,
                self._new_custom_pane,
                several=True,
                named=True,
            ),
            PaneKind(
                "console",
                "Python Console",
                Qt.BottomDockWidgetArea,
                lambda _name: ConsoleView(self._console_namespace(), self.ctx),
                floating_first=True,
                floating_size=CONSOLE_PANE_SIZE,
            ),
        ):
            self.panes.register(kind)

    def run_script_in_console(self, path: str) -> None:
        """File > Run script... and Recent scripts: in the console, shown, so
        that what the script prints is there to be read."""
        self.panes.show("console")
        self.console.run_file(path)

    def _new_database(self, _name: str) -> DatabaseView:
        view = DatabaseView(self.dbc, self.signals, self.ctx)
        view.load_wanted.connect(self._load_dbc_dialog)
        view.transmit_wanted.connect(self._transmit_from_database)
        view.trace_wanted.connect(self._trace_from_database)
        view.plot_wanted.connect(self._plot_from_database)
        view.saved_as.connect(self._database_saved_as)
        # Its own writes are not changes made elsewhere to ask about.
        view.written.connect(lambda path: self.dbc_watch.written(path))
        return view

    def _database_saved_as(self, old: str, new: str, renames: dict) -> None:
        """Offer the file just written in place of the one it was made from.

        In its place in the list of databases, so that it is loaded again
        next time instead; and a transmit row that names a message by a name
        it no longer has is said, since that row can no longer be sent.
        """
        answer = messages.question(
            self,
            "Use the new file",
            f"Saved as {Path(new).name}.\n\nLoad it in place of {Path(old).name}? Frames are "
            "then decoded by it, and it is the one loaded next time.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            return
        workspace = self.ctx.workspace_dir
        paths = list(self.ctx.settings.get("dbc.paths", []))
        chosen = Path(old).resolve()
        stored = workspace_files.stored(new, workspace)
        at = next(
            (
                i
                for i, p in enumerate(paths)
                if workspace_files.resolve(p, workspace).resolve() == chosen
            ),
            None,
        )
        if at is None:
            paths.append(stored)
        else:
            paths[at] = stored
        before = {msg.name for msg in self.dbc.messages()}
        self.dbc.unload(old)
        self.ctx.settings.set("dbc.paths", paths)
        # The new file is nobody's copy: what the old one came from is not its source.
        self._forget_dbc_source("", before=old)
        if self._load_dbc(new):
            self._forget_decoded(before - {msg.name for msg in self.dbc.messages()})
        self._watch_dbcs()
        orphaned = sorted(
            {
                spec.get("message", "")
                for view in self._transmit_panes()
                for spec in (view._spec(row) for row in range(view.tree.topLevelItemCount()))
                if spec.get("kind") == "dbc" and spec.get("message", "") in renames
            }
        )
        for name in orphaned:
            self.events.warning(
                f"CAN Transmit: a row names {name}, which {Path(new).name} calls "
                f"{renames[name]}. Add it again from the database to send it."
            )

    def _transmit_from_database(self, name: str) -> None:
        """Database > Add to Transmit: as Add from DBC... there, with the message chosen."""
        self.tx.add_dbc_message(name)
        self.panes.show("tx")

    def _trace_from_database(self, name: str) -> None:
        """Database > Show in Trace: the trace's own filter box, filled in."""
        self.trace.search.setText(name)
        self.panes.show("trace")

    def _plot_from_database(self, key: str) -> None:
        self.signals_view.set_plotted(key, True)
        self.plot.set_plotted(key, True)
        self.panes.show("scope")

    def _new_trace(self, name: str) -> TraceView:
        """A trace, fed the capture and told which settings are its own."""
        view = TraceView(self.hooks, self.ctx, key=name)
        view.classifiers.extend(self._labellers)
        self.channels.frames.connect(view.on_frames)
        view.check_requested.connect(self.edit_rx_check)
        return view

    def add_trace_labeller(self, labeller) -> None:
        """Name frames in every trace, the ones open and the ones opened later.

        Kept here rather than on a trace, because a second trace showing
        different names from the first would be a puzzle rather than a feature.
        """
        if labeller in self._labellers:
            return
        self._labellers.append(labeller)
        for name in self.panes.instances("trace"):
            if (view := self.panes.view(name)) is not None:
                view.classifiers.append(labeller)

    def remove_trace_labeller(self, labeller) -> None:
        if labeller in self._labellers:
            self._labellers.remove(labeller)
        for name in self.panes.instances("trace"):
            view = self.panes.view(name)
            if view is not None and labeller in view.classifiers:
                view.classifiers.remove(labeller)

    def _new_custom_pane(self, instance: str) -> CustomPaneView:
        """One custom pane, by the name its file is kept under.

        The instance name carries it -- ``pane:Battery limits`` -- so that the
        workspace reopens the same ones it was closed with, and two of them
        are two docks rather than one pane with a selector in it.
        """
        name = custom_name(instance)
        pane = custom_model.load(name) or custom_model.CustomPane(title=name)
        view = CustomPaneView(
            name,
            pane,
            self.canopen,
            self.ctx,
            signals=self.signals,
            now=self.bus.now,
            xcp=self.xcp,
            open_table=self._open_xcp_table,
            uds=self.uds,
        )
        view.changed.connect(lambda n=name: self._on_custom_pane_changed(n))
        return view

    def _open_xcp_table(self, name: str) -> None:
        """A curve or a map from a custom pane: in the XCP pane's table window, read."""
        self.xcp_view.open_table(name)
        self.xcp.read(name)

    def open_custom_pane(self, name: str) -> str:
        """Open a custom pane by name, making an empty one if there is no file yet."""
        pane = custom_model.load(name)
        if pane is None:
            pane = custom_model.CustomPane(title=name)
            custom_model.save(name, pane)
        return self.panes.add(
            CUSTOM_KIND,
            name=custom_instance(name),
            title=pane.title or name,
            show=True,
            floating=True,
        )

    def _custom_pane_view(self, name: str) -> CustomPaneView | None:
        view = self.panes.view(custom_instance(name))
        return view if isinstance(view, CustomPaneView) else None

    def _custom_panes_may_close(self) -> bool:
        """Ask about every pane holding changes it has not written, one at a time.

        Custom panes, with values not written or a file not saved, and the
        CANopen pane, with a DCF or EDS edited and not saved. Cancel on any of
        them is Cancel for the whole close: the answer to "save these?" was
        "wait", and closing the rest anyway is not waiting.
        """
        for name in self.panes.names():
            view = self.panes.view(name)
            if callable(getattr(view, "may_discard", None)) and not view.may_discard():
                return False
        return True

    def _remove_pane(self, name: str) -> None:
        view = self.panes.view(name)
        if callable(getattr(view, "may_discard", None)) and not view.may_discard():
            return
        self.panes.remove(name)

    def _on_custom_pane_changed(self, name: str) -> None:
        """A custom pane renamed itself, so its dock should say so too."""
        view = self._custom_pane_view(name)
        if view is not None:
            self.panes.set_default_title(custom_instance(name), view.pane.title or name)

    def _new_custom_pane_dialog(self) -> None:
        name, chose = QInputDialog.getText(self, "New custom pane", "A name for it:")
        if not chose:
            return
        if (reason := custom_model.why_not(name)) != "":
            self.events.warning(f"New custom pane: {reason}")
            return
        self.open_custom_pane(name.strip())
        self.events.information(
            f"Custom pane {name.strip()} created. Add objects to it from the CANopen "
            "pane: select them in the object dictionary and use Add to a custom pane."
        )

    @Slot(str, object)
    def _add_to_custom_pane(self, name: str, chosen) -> None:
        """Put the objects picked in the object dictionary onto a custom pane.

        Asked once for the whole selection: somebody adding six related
        parameters means one pane, and being asked six times what to call it
        would be its own argument against the feature.
        """
        items = list(chosen or [])
        if not items:
            return
        if not name:
            new, chose = QInputDialog.getText(self, "New custom pane", "A name for it:")
            if not chose:
                return
            if (reason := custom_model.why_not(new)) != "":
                self.events.warning(f"New custom pane: {reason}")
                return
            name = new.strip()
        self.open_custom_pane(name)
        view = self._custom_pane_view(name)
        if view is None:
            return
        for item in items:
            view.add_field(item)
        how_many = "object" if len(items) == 1 else f"{len(items)} objects"
        self.events.information(f"Added {how_many} to {name}")

    def _open_ascii_panes(self) -> None:
        """One pane per id, moving over whatever the tabbed pane used to hold.

        The old pane kept a list of streams in the settings and showed them as
        tabs. Each becomes a pane, once: somebody who had three ids being read
        finds three panes rather than an empty one and a lost list.
        """
        saved = self.ctx.settings.get("ascii.streams", [])
        streams = [s for s in saved if isinstance(s, dict)] if isinstance(saved, list) else []
        for at, entry in enumerate(streams):
            stream = Stream.from_dict(entry)
            name = "ascii" if at == 0 else f"ascii {at + 1}"
            self.panes.set_config(name, stream.to_dict())
        if streams:
            self.ctx.settings.remove("ascii.streams")  # they live with their panes now

        # Whatever this pane was reading last time, which for the first one is
        # not in the list of extra panes -- that list holds the ones beyond the
        # first, and the first is opened by name here every time.
        first = Stream.from_dict(self.panes.config("ascii"))
        self.ascii = self.panes.view(self.panes.add("ascii", title=first.pane_title))
        for at in range(1, len(streams)):
            stream = Stream.from_dict(self.panes.config(f"ascii {at + 1}"))
            self.panes.add("ascii", name=f"ascii {at + 1}", title=stream.pane_title, show=False)

    def _new_ascii(self, name: str) -> AsciiView:
        """One pane, one identifier, taken from what the pane was opened with."""
        view = AsciiView(
            self.channels, self.ctx, Stream.from_dict(self.panes.config(name)), self.hooks
        )
        view.changed.connect(lambda stream, n=name: self._on_ascii_changed(n, stream))
        return view

    def _on_ascii_changed(self, name: str, stream) -> None:
        """Somebody pointed the pane at a different id.

        Written down against the pane rather than in a list of its own, so it
        travels with the pane it belongs to -- and the dock says which id it is
        showing, unless it has been given a name of its own.
        """
        self.panes.set_config(name, stream.to_dict())
        self.panes.set_default_title(name, stream.pane_title)
        self._build_view_menu()

    def _drop_ascii(self, view: AsciiView) -> None:
        self.channels.frames.disconnect(view.on_frames)

    def _new_transmit(self, name: str) -> TxView:
        """A transmit list, keeping its own messages.

        A second one is a real thing to want: the background traffic a rig
        needs left running, and a scratch list to try something in, without
        the two being the same list.
        """
        view = TxView(self.bus, self.ctx, self.dbc, self.canopen, self.confirm, key=name)
        view.stop_all_requested.connect(self._stop_all_transmits)
        return view

    @Slot(str, bool)
    def _on_pane_shown(self, name: str, shown: bool) -> None:
        """A transmit pane that has been put away stops transmitting.

        Frames arriving on a live bus from a pane nobody can see is the hardest
        sort of fault to find, because nothing on screen accounts for them. So
        closing one stops its cyclic messages -- and bringing it back does not
        start them again, since beginning to transmit onto a bus is not
        something to do without being asked.

        Being tabbed behind another pane is not being put away, and neither is
        being detached into a window of its own; both are still on screen, and
        stopping a rig's traffic because somebody looked at the trace would be
        its own kind of unpleasant surprise.
        """
        if shown or self._closing or self.panes.kind_of(name) != "tx":
            return
        view = self.panes.view(name)
        if not isinstance(view, TxView) or not (stopped := view.cyclic_count()):
            return
        view.stop_all()
        title = self.panes.docks[name].windowTitle() if name in self.panes.docks else name
        self.events.information(
            f"{title} was closed with {stopped} cyclic message(s) sending, so they were stopped."
        )

    @Slot(bool)
    def _uds_transferring(self, on: bool) -> None:
        """A UDS download or upload holds pycangui's other traffic back while it runs."""
        if on:
            self.ctx.pause.hold(UDS_TRANSFER)
        else:
            self.ctx.pause.release(UDS_TRANSFER)

    @Slot(bool)
    def _say_paused(self, on: bool) -> None:
        if on:
            self.events.information(
                f"Automatic traffic paused ({described(self.ctx.pause.holders)}): polling, "
                "CANopen SYNC and TIME, and CANopen's unasked reads wait. What is done by "
                "hand still goes out, as do UDS Tester Present and the J1939 DM13 hold."
            )
        else:
            self.events.information("Automatic traffic going again.")

    def _say_stopped_all(self) -> None:
        self.events.information(
            "Stopped all repeating traffic: cyclic messages, polling, CANopen SYNC and TIME, "
            "and what plugins keep doing. Each starts again only when asked."
        )

    def _close_transmit(self, view) -> None:
        """A transmit pane closed for good takes its cyclic messages with it.

        Put away, it stops them in _on_pane_shown; closed for good, it had
        already been forgotten as a transmit pane by the time it was hidden,
        and its messages went on with no row left anywhere to untick.
        """
        if not isinstance(view, TxView) or not (stopped := view.cyclic_count()):
            return
        view.stop_all()
        self.events.information(
            f"A CAN Transmit pane was closed with {stopped} cyclic message(s) sending, "
            "so they were stopped."
        )

    def _stop_all_transmits(self) -> None:
        """What Stop all promises: every list, not just the one pressed."""
        for view in self._transmit_panes():
            view.stop_all()

    def _transmit_panes(self) -> list[TxView]:
        return [
            view
            for name in self.panes.instances("tx")
            if isinstance(view := self.panes.view(name), TxView)
        ]

    def _refresh_transmit_sources(self) -> None:
        """A database or an RPDO configuration changed, so every list is stale."""
        for view in self._transmit_panes():
            view.refresh_sources()

    def _drop_trace(self, view: TraceView) -> None:
        """Stop feeding a trace that has been closed for good.

        Qt would drop the connection when the widget is deleted, but deletion
        is deferred: without this, frames go on arriving at a pane that is no
        longer on screen for as long as it takes the event loop to come round.
        """
        self.channels.frames.disconnect(view.on_frames)

    def _view_order(self) -> list[str]:
        """The panes, in the order the View menu should list them.

        The order they were *registered* in, which is the deliberate one --
        see _register_panes -- rather than the order they happened to be
        opened in. A workspace restores its panes in whatever order they
        were saved, so listing by that made the menu reshuffle itself from
        one machine to the next, and a menu you cannot learn the shape of
        is one you read every time.

        Extra instances follow the first of their kind, so "CAN Trace 2"
        sits under "CAN Trace" rather than at the end.
        """
        order = []
        for kind in self.panes.kinds:
            order.extend(name for name in self.panes.instances(kind) if name in self.panes.docks)
        # Anything whose kind has gone -- a plugin unloaded while its pane
        # was open -- is still a pane, and still belongs in the menu.
        order.extend(name for name in self.panes.names() if name not in order)
        return order

    def _pane_action(self, name: str) -> QAction:
        """A pane's entry in the View menu: ticked while it is on screen, anywhere.

        Not the dock's own show-and-hide action, which knows about the dock
        and nothing else. A pane out in a window of its own has its dock
        hidden, so that action showed it unticked while it was open -- and
        picking it did nothing anybody could see, when what was wanted was
        the window brought out from behind the one in front of it.
        """
        action = QAction(self.panes.docks[name].windowTitle(), self.view_menu)
        action.setCheckable(True)
        action.setChecked(self.panes.on_screen(name))
        action.triggered.connect(lambda _checked=False, n=name: self._view_picked(n))
        self._view_actions[name] = action
        return action

    def _view_picked(self, name: str) -> None:
        """Show a pane, bring its window to the front, or put a docked one away.

        A pane in a window of its own is brought forward and stays open: it
        has a close button of its own, and somebody reaching for the menu
        with the window buried is looking for it, not trying to be rid of it.
        """
        dock = self.panes.docks.get(name)
        if dock is None:
            return
        if name in self.panes.detached or not self.panes.on_screen(name):
            self.panes.show(name)
        else:
            dock.hide()
        self._tick_view_menu()

    def _tick_view_menu(self) -> None:
        """Tick the panes that are on screen, as the menu is opened."""
        for name, action in self._view_actions.items():
            if (dock := self.panes.docks.get(name)) is not None:
                action.setText(dock.windowTitle())
                action.setChecked(self.panes.on_screen(name))

    def _build_view_menu(self) -> None:
        """Every pane, and the two things you can do to the set of them.

        pycangui's own panes first, then the ones plugins add and the custom
        ones you built, each under a heading of its own. A heading rather than
        Qt's menu section: Windows 11's style draws a section as a bare line and
        drops its title, so a greyed entry is what says the same on every style.
        """
        self.view_menu.clear()
        self._view_actions = {}
        own, plugins, custom = [], [], []
        for name in self._view_order():
            kind = self.panes.kind_of(name)
            group = own if kind in self._own_kinds else custom if kind == CUSTOM_KIND else plugins
            group.append(name)
        for heading, names in ((None, own), ("Plugins", plugins), ("Custom panes", custom)):
            if not names:
                continue
            if heading:
                self.view_menu.addSeparator()
                self.view_menu.addAction(heading).setEnabled(False)
            for name in names:
                self.view_menu.addAction(self._pane_action(name))
        self.view_menu.addSeparator()

        # They are panes -- they open as docks and they are removed under
        # Remove pane -- and the only thing worth saying about them is that
        # you made them rather than the tool shipping them. Hence "custom",
        # and no second word for a second concept that does not exist.
        custom_menu = self.view_menu.addMenu("Custom panes")
        explain.in_menu(custom_menu)
        for name in custom_model.names():
            action = custom_menu.addAction(name, lambda n=name: self.open_custom_pane(n))
            action.setToolTip("Open this custom pane, as a dock like any other.")
        if custom_model.names():
            custom_menu.addSeparator()
        made = icons.beside(
            custom_menu.addAction("New custom pane...", self._new_custom_pane_dialog), icons.NEW
        )
        made.setToolTip(
            "A named group of objects laid out as a form. Objects are added\n"
            "from the CANopen pane: select them in the object dictionary and\n"
            "use Add to a custom pane."
        )

        # Paired with Custom panes above: the ones pycangui comes with, and the
        # ones you built. "Additional X" rather than "Add X" because the top
        # of this same menu is a list of panes shown by name, so "Add CAN
        # Trace" could be read as putting the one that exists on screen --
        # "Additional CAN Trace" can only mean a second one. It also leaves
        # both submenus listing things rather than one listing commands.
        standard = self.view_menu.addMenu("Standard panes")
        explain.in_menu(standard)
        # Only the ones there can be more than one of, so that the list is
        # things you can actually do. Every pane, one of a kind included, is
        # already named at the top of this menu.
        standard.setToolTip("The panes pycangui comes with that you can have more than one of.")
        for kind in self.panes.kinds.values():
            if not kind.several or kind.named:
                continue
            action = standard.addAction(
                f"Additional {kind.title}", lambda k=kind.name: self.panes.add(k, floating=True)
            )
            action.setToolTip(
                f"Open another {kind.title} pane, with settings of its own --\n"
                "its own filter, its own list, its own signals.\n"
                "It opens in a window of its own; drag it into the main window\n"
                "to dock it, or onto another pane to tab the two together."
            )

        # No icons in this menu: the panes above are ticks, and a menu with
        # both gets a column for each.
        rename = self.view_menu.addMenu("Rename pane")
        explain.in_menu(rename)
        rename.setToolTip("Call a pane something that says what you are using it for.")
        for name in self.panes.names():
            action = rename.addAction(
                self.panes.docks[name].windowTitle(), lambda n=name: self._rename_pane(n)
            )
            action.setToolTip("Two traces are much clearer as Drive bus and Errors.")

        extras = self.panes.extras()
        remove = self.view_menu.addMenu("Remove pane")
        remove.setEnabled(bool(extras))
        explain.in_menu(remove)
        for name in extras:
            action = remove.addAction(
                self.panes.docks[name].windowTitle(), lambda n=name: self._remove_pane(n)
            )
            action.setToolTip("Close this pane for good. Closing its window only puts it away.")

        self.view_menu.addSeparator()
        self.view_menu.addAction("Dock all panes", self.panes.dock_all)
        self.view_menu.addAction(self.reset_layout_action)

    def _arrange_default(self) -> None:
        """The layout a first run opens with, and what Reset layout goes back to.

        What is going on, above the plot:

            +---------------+----------------+
            |  CAN Trace    |                |
            +---------------+   Event Log    |
            |  CAN Transmit |                |
            +---------------+----------------+
            |      Signals and Plot          |
            +--------------------------------+

        Watching the bus and talking to it are the same job, so the trace and
        the transmit list share a column, with the log beside them: it is the
        thing you glance at rather than work in. The plot spans the bottom
        because a time axis wants every pixel of width there is.

        Everything else starts hidden rather than removed -- the View menu
        lists every pane, and showing one puts it back in the area it was
        added to, so the protocol panes still arrive on the right.

        Nested splits inside one area rather than the four edges, which is
        what setDockNestingEnabled buys.
        """
        trace, tx, scope, log = (self.panes.docks[n] for n in DEFAULT_VISIBLE)
        self.addDockWidget(Qt.LeftDockWidgetArea, trace)
        self.splitDockWidget(trace, scope, Qt.Vertical)  # the plot, full width
        self.splitDockWidget(trace, log, Qt.Horizontal)  # the log, to the right
        self.splitDockWidget(trace, tx, Qt.Vertical)  # transmit, under the trace
        for name, dock in self.panes.docks.items():
            dock.setVisible(name in DEFAULT_VISIBLE)
        # Two panes get less than an even share, and for the same reason:
        # the log's lines are short and the transmit list is a short list of
        # messages, where a trace is an endless one and a plot wants every
        # pixel of width there is. Dragging a splitter is the easiest thing
        # in the window to undo, so these are a starting point rather than
        # an opinion about what anybody is doing.
        #
        # Order and choice of dock both matter here, and neither is obvious.
        # resizeDocks acts on the splitter holding *both* docks named, so the
        # outer division has to be asked for through a dock that sits
        # directly in it -- the log, not the trace, which is one level deeper
        # -- and it has to come last, because an outer call re-divides what
        # an inner one settled. Getting either wrong leaves the plot about
        # eighty pixels tall, which is a strip rather than a plot.
        self.resizeDocks([trace, tx], [2, 1], Qt.Vertical)
        self.resizeDocks([trace, log], [7, 3], Qt.Horizontal)
        self.resizeDocks([log, scope], [6, 4], Qt.Vertical)

    def _restore_layout(self) -> None:
        # Where the window sits stays in QSettings: that belongs to this desk
        # and these monitors, and switching product should rearrange the panes
        # rather than move the window.
        if (geo := QSettings().value("geometry")) is not None:
            self.restoreGeometry(geo)
        state = self.ctx.layout.get("window")
        # restoreState declines a layout saved under an older LAYOUT_VERSION,
        # which leaves the default in place -- the same as never having run.
        restored = state is not None and self.restoreState(state, LAYOUT_VERSION)
        if restored:
            # A pane the saved layout puts on screen has a place already, and
            # must not be moved into a window of its own as a first time.
            self.panes.note_placed()
            if not self.ctx.settings.get(PLACES_KNOWN_KEY, False):
                # A layout from before pycangui noted which panes had been
                # opened: one docked and then closed looks the same as one
                # never opened, so every pane in it keeps the place it has.
                self.panes.note_placed(every=True)
        self.ctx.settings.set(PLACES_KNOWN_KEY, True)
        if state is not None and not restored:
            # Said rather than silently starting from the default: somebody
            # who had arranged the panes deserves to know why they moved,
            # and "it forgot my layout after an update" is otherwise a
            # mystery reported as a bug.
            self.events.information(
                "The saved pane arrangement is from a version with a different set "
                "of panes, so this window opens with the default one."
            )
            # Every pane is unplaced again, so each opens in front of the
            # window the first time rather than as a sliver on the right.
            self.panes.forget_arrangement()
        if not restored:
            hidden = [
                d.windowTitle() for n, d in self.panes.docks.items() if n not in DEFAULT_VISIBLE
            ]
            self.events.information(
                f"Panes for {', '.join(hidden)} are hidden to start with: "
                "turn any of them on in the View menu."
            )
            # The virtual channel is the default, and it is empty until
            # something fills it -- which is not obvious from looking at it.
            self.events.information(
                "No hardware? Connect on the virtual interface's port called "
                "Demo device and there will be something to look at."
            )
        self.panes.restore_view_states()

    @Slot(str)
    def _switch_workspace(self, name: str) -> None:
        """Open another workspace, once whoever is on a bus has agreed to it.

        A workspace holds which channels at what bitrate, so opening one means
        closing the channels this one has -- which is dropping off a live bus,
        and stopping whatever was being sent cyclically onto it. Worth a
        question, and only when there is something to lose.
        """
        if name == self.ctx.workspace or not workspaces.exists(name):
            return
        if self.channels.any_connected:
            connected = ", ".join(
                n
                for n in self.channels.names()
                if (bus := self.channels.get(n)) is not None and bus.is_connected
            )
            agreed = self.confirm.ask(
                self,
                "workspace-switch",  # agreed once a session: it is the same loss each time
                "Close the bus and open another workspace?",
                SWITCH_WHILE_CONNECTED.format(name=connected, target=name),
            )
            if not agreed:
                return
        self.reopen_requested.emit(name)

    def _rename_pane(self, name: str) -> None:
        """Call a pane whatever the job calls it.

        Only the label changes. What identifies a pane to the saved layout is
        its instance name, which nothing here touches -- so a rename cannot
        cost somebody the arrangement they were renaming.
        """
        dock = self.panes.docks.get(name)
        if dock is None:
            return
        title, chose = QInputDialog.getText(
            self,
            "Rename pane",
            f"A name for it, or nothing for {self.panes.default_title(name)}:",
            text=dock.windowTitle(),
        )
        if chose:
            self.panes.rename(name, title)

    def _reset_layout(self) -> None:
        """Put the panes back where they start, in a window the size it opens at.

        Arranged again rather than restored from a saved blob. The blob was
        captured during construction, before the window had ever been shown,
        and splitter sizes taken then are the ones Qt had not worked out yet
        -- restoring it gave a trace filling the window and everything else
        a strip. Arranging a window that is on screen is the only way
        resizeDocks means anything.

        The window itself is part of the arrangement: a layout put back
        inside a window somebody had dragged to a third of the screen is not
        the layout they were promised, and the proportions this reaches for
        assume something like the size it opens at.

        It moves panes and nothing else. A pane somebody added stays, and so
        does a name somebody gave one: those are kept apart from the dock
        arrangement, and a layout reset that deleted them would be a different
        promise. The window's size has no reset of its own -- the case for one
        is a window stranded on a monitor that has gone, and the menu that
        would put it back is on that window, out of reach.
        """
        self._reset_geometry()
        self._arrange_default()

    def _reset_geometry(self) -> None:
        """The size it opens at, in the middle of the screen it is on."""
        self.showNormal()  # maximised or full screen, resizing does nothing
        screen = self.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry()
        self.resize(min(DEFAULT_WIDTH, available.width()), min(DEFAULT_HEIGHT, available.height()))
        frame = self.frameGeometry()
        frame.moveCenter(available.center())
        self.move(frame.topLeft())

    def _restore_supplied(self) -> None:
        """Pycangui's own hook and node files back, with yours renamed beside them."""
        groups = {"hooks": self.hooks.supplied, "nodes": self.nodes.supplied}
        dialog = RestoreSupplied(self, groups)
        if dialog.exec() != QDialog.Accepted:
            return
        chosen = dialog.chosen()
        for label, name in chosen:
            kept = groups[label].restore(name)
            self.events.information(f"{label}/{name} restored; yours is now {kept.name}")
        labels = {label for label, _name in chosen}
        if "hooks" in labels:
            self._reload_hooks()
        if "nodes" in labels and self.nodes.running():
            self.events.information(
                "A simulated node that is already running keeps the code it started "
                "with; stop it and start it again to run the restored file."
            )

    def _reset_everything(self) -> None:
        """There is no reset-everything, and this says what there is instead.

        Everything that accumulates lives in the workspace, so a new one is
        already the clean slate -- and it is the non-destructive one, because
        the workspace being escaped from is still there afterwards. Building
        a second route that undid it all in place would mean deleting hook
        files as a side effect of tidying window geometry.
        """
        answer = QMessageBox(self)
        answer.setWindowTitle("Reset everything")
        answer.setIcon(QMessageBox.Information)
        answer.setText(RESET_EVERYTHING)
        fresh = icons.beside(
            answer.addButton("New workspace...", QMessageBox.AcceptRole), icons.NEW
        )
        answer.addButton(QMessageBox.Cancel)
        icons.on_buttons(answer).exec()
        if answer.clickedButton() is fresh:
            self.workspace_menu.new_empty()

    @Slot()
    def save_arrangement(self) -> None:
        """Write the pane arrangement into the workspace now.

        On the way out, and before the workspace in use is exported, so that
        the file carries the panes as they are on screen rather than as they
        were when pycangui started. Not where the window sits on the screen,
        which stays in QSettings with this machine.
        """
        self.ctx.layout.set("window", bytes(self.saveState(LAYOUT_VERSION)))
        self.panes.save_view_states()
        self.panes.save()

    def closeEvent(self, event) -> None:
        # A script waiting in the console is still inside this window: closing
        # under it would take away what it is about to use. Stop it first.
        if not self._closing and self.console.running:
            event.ignore()
            self.ctx.warn("A script is running in the Python Console: stop it, then close.")
            messages.warning(
                self,
                "A script is running",
                "A script is running in the Python Console.\n\nPress Stop, then close.",
            )
            return
        # Before anything is put away, because Cancel has to leave everything
        # exactly as it was: a file edited on a custom pane exists only here.
        if not self._closing and not self._custom_panes_may_close():
            event.ignore()
            return
        # Everything is about to be hidden, and reporting each pane going away
        # on the way out would be a paragraph nobody asked for.
        self._closing = True
        # First of all, and before anything is put away: whatever a plugin has
        # left running is still running, and this is the last moment at which
        # a write can still reach it.
        self.closing.emit()
        self.closing_last.emit()
        QSettings().setValue("geometry", self.saveGeometry())
        # Saved before they are closed: closing one puts its pane away, and
        # what is saved should be how things were left, not how they were
        # tidied up.
        self.save_arrangement()
        # Parentless windows of their own, so they would keep the application
        # running after the main window had gone.
        self.panes.close_detached()
        # After the layout has been written down, and without taking the panes
        # back off a window that is going anyway: what has to go is the code,
        # so that the next workspace runs its own plugins rather than these.
        self.plugins.forget_modules()
        self.replay.stop()
        self.help_menu.shutdown()
        self.plugin_actions.shutdown()
        self.connect_bar.shutdown()
        self.log_bridge.detach()
        self.exceptions.remove()
        self.recorder.stop()
        # Before the channels go: a node holding a bus open outlives the
        # window, and a process that will not exit is worse than a bug.
        self.nodes.stop_all()
        self._stop_demo()
        self.bus.close()  # stop the facade before its channels go away
        self.channels.shutdown()
        self.canopen.shutdown()
        self.uds.shutdown()
        self.j1939.shutdown()
        self.xcp.shutdown()
        super().closeEvent(event)

    # --- slots ---------------------------------------------------------------
    @Slot(str, str)
    def _on_event(self, message: str, level: str) -> None:
        """The only thing that writes to the Event Log pane.

        Which is what made giving each level a colour a change here and
        nowhere else. Written through a cursor rather than appendPlainText
        so the line can carry a format, and as text rather than as HTML so
        that a traceback keeps its indentation and nothing in a device's
        own message can be read as markup.

        The view is only dragged to the bottom if it was already there:
        somebody scrolled up reading the fault that just went past should
        not be pulled away from it by the next heartbeat.
        """
        bar = self.log.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - AT_END
        cursor = QTextCursor(self.log.document())
        cursor.movePosition(QTextCursor.End)
        if not self.log.document().isEmpty():
            cursor.insertBlock()
        shape = QTextCharFormat()
        if (colour := event_colours.colour_for(level, self._dark_log())) is not None:
            shape.setForeground(colour)
        if event_colours.bold_for(level):
            shape.setFontWeight(QFont.Bold)
        line = with_level(message, level)
        if self._log_times:
            line = with_time(line, datetime.now())
        cursor.insertText(line, shape)
        # Painted again as a whole. Written through a cursor, a line could be
        # drawn before its colour was laid out, and stayed in the plain text
        # colour until scrolling redrew it -- an error that did not look like one.
        self.log.viewport().update()
        if at_end:
            bar.setValue(bar.maximum())
        if level in PROBLEMS or level == GOOD:
            self.announcer.say(with_level(message, level), urgent=level == ERROR)
        if level in PROBLEMS:
            self.recent_problems.append((f"{datetime.now():%H:%M:%S}", level, message))
            self._surface_log()

    def log_menu(self):
        """Copy and Select All as usual, Save all and Clear all. Built apart from being shown."""
        return clear_menu.menu(self.log, self.ctx, LOG_NAME)

    def _dark_log(self) -> bool:
        """Which set of colours reads on the Event Log's own background."""
        return event_colours.dark_behind(self.log.palette())

    def _surface_log(self) -> None:
        """Open the Event Log, because something in it needs reading.

        Deferred by a turn of the event loop for two reasons: a problem raised
        while the window is still being built would otherwise be undone by the
        saved layout, which is restored afterwards; and a burst of them -- one
        per row, when Cyclic is ticked on a selection with no bus connected --
        should cost one show rather than twenty.
        """
        if self._surfacing:
            return
        self._surfacing = True
        QTimer.singleShot(0, self._show_log)

    def _show_log(self) -> None:
        self._surfacing = False
        panes = getattr(self, "panes", None)
        dock = None if panes is None else panes.docks.get("log")
        if dock is None or "log" in panes.detached:
            return  # too early to have a pane, or it has a window of its own
        if not dock.isVisible():
            dock.show()
        dock.raise_()  # it may be docked but tabbed behind another pane

    @Slot(str)
    def _on_error(self, text: str) -> None:
        self.events.error(f"ERROR: {text}")

    def _import_signals(self) -> None:
        """Read a measurement file's signals onto the plot.

        Deliberately not the Replay button. A log holds frames and is played
        back onto a channel so that everything downstream sees traffic; a
        measurement holds signals somebody already decoded, and playing those
        back would mean inventing frames they never came from. Two files, two
        doors.
        """
        import sys

        from pycangui.core import mdf
        from pycangui.ui.import_signals import ChannelPicker, ensure_available

        path = folders.open_file(
            self,
            self.ctx,
            folders.MEASUREMENT,
            "Import signals from a measurement file",
            mdf.FILTER,
            self.ctx.user_dir,
        )
        if not path:
            return
        if not mdf.looks_like_mdf(path):
            # Checked from the first eight bytes, before the library is asked
            # for: picking the wrong file should cost a sentence rather than a
            # sixty megabyte download and then a sentence.
            self.events.warning(f"{Path(path).name} is not an MDF file, whatever it is called")
            return
        if mdf.unfinalised(path):
            self.events.warning(
                f"{Path(path).name} was never closed by whatever wrote it. "
                "Reading it anyway; most other tools will refuse it."
            )
        if not ensure_available(self, self.ctx, frozen=getattr(sys, "frozen", False)):
            return

        try:
            summary = mdf.summarise(path)
            listed = mdf.channels(path)
        except Exception as exc:  # a file that is one and still will not parse
            self.events.error(f"{Path(path).name} could not be read: {exc}")
            return
        if not listed:
            self.events.warning(
                f"{Path(path).name} holds no channels with anything in them. "
                + ("It does hold raw frames: replay it instead." if summary.has_frames else "")
            )
            return

        picker = ChannelPicker(self, Path(path), summary, listed)
        if not picker.exec() or not (wanted := picker.chosen()):
            return
        self._read_signals(Path(path), wanted)

    def _read_signals(self, path: Path, wanted: list[str]) -> None:
        """Read the chosen signals in and hand them to the hub."""
        from pycangui.core import mdf

        try:
            series = mdf.read(path, names=wanted)
        except Exception as exc:
            self.events.error(f"{path.name} could not be read: {exc}")
            return
        group = path.stem
        points = 0
        for one in series:
            self.signals.set_series(group, one.name, one.times, one.values, one.unit)
            points += len(one)
        missing = len(wanted) - len(series)
        self.events.information(
            f"Imported {len(series)} signal(s), {points:,} points, from {path.name} as "
            f'"{group}". Set Time to All on the plot to see them: they sit '
            "at the times the file recorded, not at this window's clock."
            + (f"  {missing} held nothing readable." if missing else "")
        )

    def _history_menu(self) -> QMenu:
        """Tools > Settings > Signal history: how many samples of each signal to keep."""
        menu = QMenu("Signal history", self)
        explain.in_menu(menu)
        menu.menuAction().setToolTip(HISTORY_TIP)
        group = QActionGroup(menu)
        group.setExclusive(True)
        saved = self.ctx.settings.get(HISTORY_KEY)
        current = saved if saved in LIMITS else LIMITS[0]
        self.signals.set_limit(current)
        for limit in LIMITS:
            megabytes = limit * 1.5 * BYTES_PER_SAMPLE / 1_000_000
            action = menu.addAction(f"{limit:,} samples a signal")
            action.setCheckable(True)
            action.setChecked(limit == current)
            action.setData(limit)
            action.setToolTip(
                f"Up to about {megabytes:.0f} MB for each signal fast enough to fill it."
            )
            action.triggered.connect(lambda _=False, n=limit: self._set_history(n))
            group.addAction(action)
        return menu

    def _widths_menu(self) -> QMenu:
        """Tools > Settings > Column widths: fitted, or fitted until dragged."""
        menu = QMenu("Column widths", self)
        explain.in_menu(menu)
        menu.menuAction().setToolTip(WIDTHS_TIP)
        group = QActionGroup(menu)
        group.setExclusive(True)
        current = column_widths.mode(self.ctx.settings)
        for wanted, label, tip in (
            (column_widths.AUTO, "Automatic", WIDTHS_AUTO_TIP),
            (column_widths.MANUAL, "Manual", WIDTHS_MANUAL_TIP),
        ):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(wanted == current)
            action.setData(wanted)
            action.setToolTip(tip)
            action.triggered.connect(
                lambda _=False, w=wanted: column_widths.set_mode(self.ctx.settings, w)
            )
            group.addAction(action)
        return menu

    def _set_history(self, limit: int) -> None:
        self.ctx.settings.set(HISTORY_KEY, limit)
        self.signals.set_limit(limit)
        self.events.information(f"Signal history: {limit:,} samples of each signal are kept")

    def _new_scope(self, name: str) -> ScopeView:
        """A Signals and Plot pane, with its Export button wired to File > Export signals."""
        scope = ScopeView(self.signals, self.bus.now, self.ctx, key=name)
        scope.export_requested.connect(self._export_signals)
        listed = scope.signals_view
        listed.is_sent = lambda key: key in self.sender.sent
        for key in self.sender.sent:
            listed.set_sent(key, True)
        listed.show_send(self.sender.enabled)
        listed.send_toggled.connect(self.sender.set_sent)
        return scope

    def _scope_lists(self) -> list:
        return [self.panes.view(name).signals_view for name in self.panes.instances("scope")]

    def _on_sent_changed(self, key: str, on: bool) -> None:
        """Every list shows the tick, and the workspace keeps it."""
        for listed in self._scope_lists():
            listed.set_sent(key, on)
        self.ctx.settings.set(SENT_KEY, list(self.sender.sent))

    def _set_send_signals(self, on: bool, quietly: bool = False) -> None:
        if not quietly:
            QSettings().setValue(SEND_SIGNALS_KEY, on)
        self.sender.set_enabled(on)
        for listed in self._scope_lists():
            listed.show_send(on)

    def _signal_limits(self, key: str) -> tuple[float, float] | None:
        """A DBC signal's minimum and maximum, where its database gives them."""
        group, _, name = key.partition("/")
        if not group.startswith("DBC "):
            return None
        msg = self.dbc.message_by_name(group[4:])
        signal = None if msg is None else next((s for s in msg.signals if s.name == name), None)
        if signal is None or signal.minimum is None or signal.maximum is None:
            return None
        return float(signal.minimum), float(signal.maximum)

    def _export_signals(self) -> None:
        """Write the captured signal values where a spreadsheet can read them."""
        if not self.signals.keys():
            self.events.warning("Export signals: nothing has been decoded yet")
            return
        path = folders.save_file(
            self,
            self.ctx,
            folders.EXPORT,
            "Export signals",
            "CSV (*.csv);;All files (*)",
            self.ctx.user_dir,
            suggested=folders.stamped("signals", ".csv"),
        )
        if not path:
            return
        series = [s for key in self.signals.keys() if (s := self.signals.get(key)) is not None]
        try:
            count, rows = write_csv(path, series)
        except OSError as exc:
            self.events.warning(f"Export signals failed: {exc}")
            return
        if not count:
            # Signals exist but none has a value yet: an empty file with a row
            # of headings looks like a successful export of nothing.
            self.events.warning("Export signals: no samples to write yet")
            return
        self.events.information(f"Exported {count} signal(s), {rows} row(s) to {path}")

    def _udp_menu(self) -> QMenu:
        """Tools > Settings > UDP multicast: how far it goes, and sending signals."""
        menu = QMenu("UDP multicast", self)
        explain.in_menu(menu)
        menu.menuAction().setToolTip(UDP_TIP)
        group = QActionGroup(menu)
        group.setExclusive(True)
        current = saved_udp_reach()
        udp_reach.set_reach(current)
        self.sender.set_hop_limit(udp_reach.hop_limit())
        self.udp_choices: dict[str, QAction] = {}
        for value, label, tip in UDP_CHOICES:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(value == current)
            action.setData(value)
            action.setToolTip(tip)
            action.triggered.connect(lambda _=False, v=value: self._set_udp_reach(v))
            group.addAction(action)
            self.udp_choices[value] = action
        menu.addSeparator()
        # In QSettings too: whether this computer sends signals out is about
        # the machine, as sharing frames is; which signals is the workspace's.
        self.send_signals = menu.addAction("Signals for pyscopegui")
        self.send_signals.setCheckable(True)
        self.send_signals.setToolTip(SEND_SIGNALS_TIP)
        self._allow_sending(quietly=True)
        self.send_signals.toggled.connect(self._set_send_signals)
        return menu

    def _allow_sending(self, quietly: bool = False) -> None:
        """Signals go only while UDP multicast is on, ticked as they were left."""
        allowed = udp_reach.reach() != udp_reach.OFF
        wanted = allowed and QSettings().value(SEND_SIGNALS_KEY, False, type=bool)
        self.send_signals.setEnabled(allowed)
        with QSignalBlocker(self.send_signals):
            self.send_signals.setChecked(wanted)
        if wanted or self.sender.enabled:
            self._set_send_signals(wanted, quietly=True)

    def _set_udp_reach(self, value: str) -> None:
        if value == udp_reach.reach():
            return
        QSettings().setValue(UDP_REACH_KEY, value)
        udp_reach.set_reach(value)
        self.sender.set_hop_limit(udp_reach.hop_limit())
        self._allow_sending()
        self.events.information(UDP_SAID[value])
        # Sent and received alike, from now on: a channel left open as it was
        # would go on reaching wherever it reached before.
        for name in self.channels.names():
            bus = self.channels.get(name)
            if bus is None or not bus.is_connected or bus.interface != "udp_multicast":
                continue
            if value == udp_reach.OFF:
                bus.disconnect_bus()
            else:
                bus.reopen()

    @Slot(bool)
    def _set_log_times(self, on: bool) -> None:
        QSettings().setValue(LOG_TIMES_KEY, on)
        self._log_times = on
        self.events.information(
            "Event Log lines are written with the time of day."
            if on
            else "Event Log lines are written without the time."
        )

    def _set_strict_dbc(self, on: bool) -> None:
        self.ctx.settings.set("dbc.strict", on)
        self.events.information(
            "DBC files will be checked strictly, and you will be asked about one that fails."
            if on
            else "DBC files will be loaded without the strict checks."
        )

    @Slot(bool)
    def _set_verbose_logging(self, on: bool) -> None:
        self.log_bridge.set_verbose(on)
        self.events.information(
            f"Verbose CAN logging {'on' if on else 'off'}: the CAN libraries' "
            f"{'info messages are' if on else 'warnings and errors are still'} relayed here."
        )

    def _forget_folders(self) -> None:
        """Put every file dialog back to the folder it started life in."""
        how_many = folders.forget_all(self.ctx)
        self.events.information(
            f"Forgot {how_many} remembered folder(s): file dialogs will open in "
            "pycangui's own folders again."
            if how_many
            else "No folders were being remembered."
        )

    def _add_shortcut(self, place: str = shortcut.IN_MENU) -> None:
        """Tools > Settings > Add shortcut to Start menu, or to desktop."""
        name = shortcut.place_name(place)
        try:
            path = shortcut.create(place=place)
        except OSError as exc:
            self.events.error(f"Could not add pycangui to the {name}: {exc}")
            return
        self.events.good(f"Added pycangui to the {name}: {path}")

    def _say_how_to_add_a_shortcut(self) -> None:
        """Once for each person on a machine, for a source folder or pip: the
        launcher no longer asks, and pip never did, so say where it is done.
        Not where there is one already, nor for the installer, which made its own."""
        if shortcut.start() is None or QSettings().value(SHORTCUT_TOLD_KEY) is not None:
            return
        QSettings().setValue(SHORTCUT_TOLD_KEY, True)
        if shortcut.made():
            return
        names = " or the ".join(shortcut.place_name(place) for place in shortcut.places())
        self.events.information(
            f"To start pycangui from the {names}: Tools > Settings > Add shortcut. "
            "This is said once."
        )

    def _register_file_types(self) -> None:
        """Tools > Settings > Open .dcf, .eds and .dbc files with pycangui."""
        try:
            where = file_types.register()
        except OSError as exc:
            self.events.error(f"Could not register .dcf, .eds and .dbc files: {exc}")
            return
        self.events.good(f"pycangui added to Open with for .dcf, .eds and .dbc files, in {where}")

    def _ask_again(self) -> None:
        """Put back every question somebody has told pycangui to stop asking.

        The other half of the tick box. A setting that can be turned on and not
        off is a setting people are right to distrust, and this one turns off
        the questions asked before pycangui can disturb equipment.
        """
        how_many = self.confirm.forget_everything()
        self.events.information(
            f"Forgot {how_many} remembered answer(s): pycangui will ask again before "
            "joining a bus, transmitting or replaying."
            if how_many
            else "Nothing was being remembered; every confirmation is already on."
        )

    def _open_hooks_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.hooks_dir)))

    def _open_components_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.components_dir)))

    def _list_components(self) -> None:
        """Tools > List components: what is registered, into the Event Log."""
        in_use = {"isotp": self.uds.component_name, "xcp": self.xcp.component_name}
        channel = self.channels.active_bus()
        if channel is not None and channel.interface:
            in_use["interface"] = channel.interface
        report = COMPONENTS.report(in_use, self.ctx.components_dir)
        self.events.information("\n".join(report))

    def _open_nodes_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(workspaces.nodes_dir())))

    def plugin_menu(self, plugin: str) -> QMenu:
        """Where a plugin's menu entries go: Plugins > its own name.

        Grouped by plugin rather than pooled, so that a menu entry says whose
        it is -- which matters most when one of them is misbehaving. Parented
        to the window rather than to the Plugins menu, because that menu is
        cleared and rebuilt and would take the submenus with it.
        """
        menu = self._plugin_menus.get(plugin)
        if menu is None:
            menu = self._plugin_menus[plugin] = QMenu(plugin, self)
            explain.in_menu(menu)
        return menu

    def _mirror_panes(self, plugin: str) -> None:
        """A plugin's panes at the top of its own menu, as in the View menu.

        The same entries, ticked while on screen and doing the same thing
        when picked, so a plugin's screen is found under its name as well as
        among every other pane. Made again each time the menu opens, since
        a pane can be added, closed or renamed in between.

        A plugin with no pane and no entry of its own gets its description,
        greyed, so the menu is not empty: it is still the answer to what is
        installed.
        """
        menu = self._plugin_menus.get(plugin)
        if menu is None:
            return
        for action in self._pane_mirrors.pop(plugin, []):
            menu.removeAction(action)
            action.deleteLater()
        own = menu.actions()
        names = [n for n in self._view_order() if self.panes.kind_of(n).startswith(f"{plugin}:")]
        made = []
        for name in names:
            action = QAction(self.panes.docks[name].windowTitle(), menu)
            action.setCheckable(True)
            action.setChecked(self.panes.on_screen(name))
            action.triggered.connect(lambda _checked=False, n=name: self._view_picked(n))
            menu.insertAction(own[0] if own else None, action)
            made.append(action)
        if made and own:
            made.append(menu.insertSeparator(own[0]))
        if not made and not own:
            record = self.plugins.loaded.get(plugin)
            note = menu.addAction((record and record.description) or "Adds no menu entries.")
            note.setEnabled(False)
            made.append(note)
        self._pane_mirrors[plugin] = made

    def _mirror_all_panes(self) -> None:
        for plugin in self._plugin_menus:
            self._mirror_panes(plugin)

    def drop_plugin_menu(self, plugin: str) -> None:
        self._pane_mirrors.pop(plugin, None)
        menu = self._plugin_menus.pop(plugin, None)
        if menu is not None:
            self.plugins_menu.removeAction(menu.menuAction())
            menu.deleteLater()

    def _build_plugins_menu(self) -> None:
        """What is installed, how to get more, and how to reload them.

        Every installed plugin appears whether or not it added a menu entry,
        because this menu is also the answer to what is installed -- one that
        is switched off appears too, and so does one that failed to load, since
        a plugin that is silently absent is the hardest kind of missing to
        notice.
        """
        self.plugins_menu.clear()
        for record in sorted(self.plugins.loaded.values(), key=lambda r: r.label.lower()):
            if not record.active:
                off = self.plugins_menu.addAction(f"{record.label} (switched off)")
                off.setEnabled(False)
                off.setToolTip(INACTIVE_TIP)
                continue
            if not record.ok:
                failed = self.plugins_menu.addAction(f"{record.label} (failed to load)")
                failed.setEnabled(False)
                failed.setToolTip("Why is in the Event Log.")
                continue
            menu = self.plugin_menu(record.name)
            menu.setTitle(record.label)
            self._mirror_panes(record.name)
            menu.menuAction().setToolTip(record.description)
            self.plugins_menu.addMenu(menu)
        if not self.plugins.loaded:
            none = self.plugins_menu.addAction("No plugins installed")
            none.setEnabled(False)
            none.setToolTip("Install one below, or see the manual for writing your own.")

        self.plugins_menu.addSeparator()
        # The plugin lists first: they are where most plugins come from. A zip
        # on disk is the less common way in, and says so in its name.
        manage = icons.beside(
            self.plugins_menu.addAction("Install and manage plugins...", self._manage_plugins),
            icons.MANAGE,
        )
        manage.setToolTip(
            "Find plugins to install, and update, switch off, remove or export the ones here."
        )
        install = icons.beside(
            self.plugins_menu.addAction("Install from file...", self._install_plugin), icons.OPEN
        )
        install.setToolTip(
            "A plugin package: a zip with a plugin.py in it. It is unpacked into\n"
            "this workspace, and you are told what is in it before it is."
        )

        # Reload first and the folder second, as in the Tools menu.
        self.plugins_menu.addSeparator()
        reload_action = icons.beside(
            self.plugins_menu.addAction("Reload plugins", self._reload_plugins), icons.RELOAD
        )
        reload_action.setToolTip(
            "Load the plugin files again. Whatever a plugin added last time is\n"
            "taken away first, so editing one and reloading is how it gets\n"
            "written -- there is no need to restart."
        )
        folder = icons.beside(
            self.plugins_menu.addAction("Open plugins folder", self._open_plugins_folder),
            icons.FOLDER,
        )
        folder.setToolTip("Where this workspace's plugins live.")

    # --- installing and switching them off ------------------------------------------------
    def _disabled_plugins(self) -> set[str]:
        stored = self.ctx.settings.get("plugins.disabled", [])
        return {str(name) for name in stored} if isinstance(stored, list) else set()

    def _install_plugin(self) -> None:
        self.plugin_actions.install_file(self)

    def _manage_plugins(self) -> None:
        """Open the plugins dialog, or bring it forward if it is open already.

        Not modal: a plugin just installed opens its pane, and somebody who
        has asked for it should be able to use it without closing the dialog
        first -- or go on to install the next with the first in view.
        """
        if self._manage_dialog is None:
            self._manage_dialog = ManagePlugins(self, self.plugin_actions)
            # A plugin installed from the menu while it is open is listed too.
            self.plugin_actions.changed.connect(lambda _name: self._manage_dialog.refresh())
        else:
            self._manage_dialog.refresh()
        self._manage_dialog.show()
        self._manage_dialog.raise_()
        self._manage_dialog.activateWindow()

    @Slot(str)
    def _plugins_changed(self, bring_forward: str) -> None:
        """Something was installed, removed or switched off: load them again.

        Whatever was just installed is then shown, because somebody who has
        asked for a plugin should be shown what they got rather than being left
        to find it in the View menu.
        """
        self._reload_plugins()
        record = self.plugins.loaded.get(bring_forward) if bring_forward else None
        if record is not None and record.app is not None:
            record.app.show_panes()

    def _reload_plugins(self) -> None:
        """Load the plugins again, their panes left open and where they were.

        Loading again takes every plugin's panes away and makes them anew, so
        what the window looked like is taken first and put back after: without
        it, installing a second plugin closed the first one's pane, and opened
        again it docked on the right rather than where it had been.
        """
        state = self.saveState(LAYOUT_VERSION)
        detached = set(self.panes.detached)
        on_top = set(self.panes.on_top)
        self.plugins.load_all()
        # The extra panes of a plugin's kinds, which went with it.
        self.panes.restore_instances()
        self.restoreState(state, LAYOUT_VERSION)
        self.panes.put_back(detached, on_top)
        bad = self.plugins.errors()
        say = self.events.warning if bad else self.events.information
        say(
            f"Plugins reloaded ({len(self.plugins.working())} working"
            + (f", {len(bad)} failed, see above)" if bad else ")")
        )
        self._build_plugins_menu()
        self._build_view_menu()

    def _open_plugins_folder(self) -> None:
        folder = self.ctx.workspace_dir / "plugins"
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _reload_hooks(self) -> None:
        self.hooks.reload()
        self.hooks.report()
        bad = self.hooks.errors()
        say = self.events.warning if bad else self.events.information
        say("Hooks reloaded" + (f" ({len(bad)} file(s) failed, see above)" if bad else ""))

    def _update_hook_stubs(self) -> None:
        added = self.hooks.update_stubs()
        if added:
            for module, names in added.items():
                self.events.information(f"hooks/{module}.py: added {', '.join(names)}")
            self.hooks.reload()
            self.hooks.report()
        else:
            self.events.information("Hook files already up to date")

    def _sync_demo(self) -> None:
        """Run the demo device exactly while a channel is connected to its bus.

        Selecting the channel is the switch. A separate on/off somewhere in a
        menu meant connecting to the virtual bus and finding it empty, with
        nothing on screen to say why or what to do about it.
        """
        where = self._demo_channel()
        if where is None:
            self._stop_demo()
            self._demo_stopped_by_hand = False  # off the channel, so offer it again
            return
        if self._demo or self._demo_stopped_by_hand:
            return
        for kind in DEMO:
            try:
                self._demo.append(self.nodes.start(kind, where))
            except Exception as exc:
                self.events.warning(f"{DEMO_NAME}: {kind} did not start: {exc}")
        if self._demo:
            self.events.information(
                f"{DEMO_NAME} running on {where}: {len(self._demo)} nodes, "
                "answering CANopen, UDS, J1939 and XCP. "
                "Tools > Simulated nodes to see or stop them."
            )

    def _demo_channel(self) -> str | None:
        """The channel the demo belongs on, if one is connected to it.

        Matched on the adapter channel the demo is advertised under in the
        connect bar, so picking that entry is what opts in. Named channels
        are the application's namespace and the demo does not get to own a
        name in it.
        """
        for name in self.channels.names():
            bus = self.channels.get(name)
            if bus is not None and bus.is_connected and bus.channel == DEMO_CHANNEL:
                if is_real(bus.interface):
                    continue  # somebody's adapter that happens to share a name
                return name
        return None

    def _stop_demo(self) -> None:
        going, self._demo = self._demo, []  # emptied first, so the watcher
        for node in going:  # below does not read this as somebody's doing
            self.nodes.stop(node)

    @Slot()
    def _demo_nodes_changed(self) -> None:
        """Notice a demo node stopped from the Simulated nodes dialog.

        Without this the next channel event would helpfully start it again,
        and a Stop button that undoes itself a second later is worse than
        no Stop button. Reconnecting the channel is how to ask for it back.
        """
        running = {id(node) for node in self.nodes.running()}
        still = [node for node in self._demo if id(node) in running]
        if len(still) != len(self._demo):
            self._demo = still
            self._demo_stopped_by_hand = True

    # --- channels ------------------------------------------------------------
    def _connect_active(
        self,
        interface: str,
        channel: str,
        bitrate: int,
        fd: bool,
        data_bitrate: int = 0,
        extra: dict | None = None,
    ) -> None:
        bus = self.channels.active_bus()
        if bus is None:
            self.events.warning("No channel selected")
            return
        if not self._may_connect(bus.channel_name, interface, channel, bitrate, fd, extra):
            self.connect_bar.set_connected(False)
            return
        bus.connect_bus(interface, channel, bitrate, fd, extra, data_bitrate)
        if not bus.is_connected:
            # connect_bus reports the reason and returns; without this the
            # button stays reading "Disconnect" for a bus we never joined.
            self.connect_bar.set_connected(False)

    def _may_connect(
        self,
        name: str,
        interface: str,
        channel: str,
        bitrate: int,
        fd: bool,
        extra: dict | None = None,
    ) -> bool:
        """Ask before joining a real bus, because the bitrate has to be right.

        A CAN controller at the wrong bitrate cannot read a frame correctly, so
        it signals an error on every one it sees. That is not a quiet failure
        on our side: those error frames go out on the wire, and the nodes that
        are working can be driven error passive and then bus off by them, which
        on a live machine means the machine stops talking to itself.

        Keyed on the bitrate, so changing it asks again -- getting it wrong is
        the whole reason for the question.
        """
        if not is_real(interface):
            return True
        # The whole configuration goes into the key, since that is what makes
        # two otherwise identical adapters different and nobody has to read it.
        # What is *shown* is the few words that tell them apart: a Vector
        # reports its entire channel configuration, and printing that put a
        # dozen lines of ctypes enums in front of the question being asked.
        identity = ":".join(f"{k}={v}" for k, v in sorted((extra or {}).items()))
        shown = summarise(extra or {})
        where = f"{interface}:{channel}" + (f" [{shown}]" if shown else "")
        return self.confirm.ask(
            self,
            f"connect:{name}:{interface}:{channel}:{identity}:{bitrate}:{fd}",
            "Connect to a real CAN bus?",
            f"{name} is about to join {where} at "
            f"{bitrate // 1000} kbit/s.\n\n"
            "If that is not the bitrate the bus is running at, this adapter cannot "
            "read the traffic, and signals an error on every frame it sees. Those "
            "errors go out on the bus, and can stop the working nodes on it from "
            "communicating.\n\n"
            "Check the bitrate before continuing.",
        )

    @Slot()
    def _disconnect_active(self) -> None:
        bus = self.channels.active_bus()
        if bus is None:
            return
        if self.recorder.is_recording and self._last_connected(bus):
            answer = recording_question.ask(self, self.recorder.path)
            if answer == recording_question.CANCEL:
                self.connect_bar.set_connected(bus.is_connected)  # the button had toggled
                return
            bus.disconnect_bus()
            if answer == recording_question.STOP:
                self.recorder.stop()  # after, so the last frames are in the file
            return
        bus.disconnect_bus()

    def _last_connected(self, bus) -> bool:
        """Whether ``bus`` is the only channel still connected."""
        others = (self.channels.get(name) for name in self.channels.names())
        return not any(other.is_connected for other in others if other is not bus)

    @Slot(str, bool)
    def _on_channel_state(self, name: str, connected: bool) -> None:
        bus = self.channels.get(name)
        if connected and bus is not None:
            self.events.information(f"{name} connected: {bus.description}")
            self.events.announce(f"{name} connected")
        else:
            self.events.information(f"{name} disconnected")
            self.events.announce(f"{name} disconnected")

    # --- recording -----------------------------------------------------------
    @Slot(bool)
    def _toggle_record(self, on: bool) -> None:
        if not on:
            self.recorder.stop()
            return
        path = folders.save_file(
            self,
            self.ctx,
            folders.LOG,
            "Record to a log file",
            WRITE_FILTER,
            self.ctx.user_dir,
            suggested=folders.stamped("capture", ".blf"),
        )
        if not path or not self.recorder.start(path):
            self.record_action.setChecked(False)

    @Slot(bool, str)
    def _on_record_state(self, recording: bool, path: str) -> None:
        self.record_action.blockSignals(True)
        self.record_action.setChecked(recording)
        self.record_action.setText("Recording..." if recording else "Record")
        self.record_action.blockSignals(False)
        self.record_item.setText("Stop recording" if recording else "Record...")
        if recording:
            self.events.information(f"Recording to {path}")
            self.events.announce("Recording")
        else:
            self.events.announce("Recording stopped")
            self.events.information(
                f"Recording stopped: {self.recorder.path}, {self.recorder.summary()}"
            )

    # --- DBC / signals -------------------------------------------------------
    def _dbc_entries(self) -> list[tuple[str, str, bool]]:
        """Every database this workspace knows of: (remembered, resolved, loaded).

        The union of what is remembered and what is loaded, because the two
        can differ: a file that has moved is remembered and not loaded, and a
        database a hook loaded is loaded and not remembered. Both should be
        removable, and a list of only one of them would hide the other.
        """
        workspace = self.ctx.workspace_dir
        entries: list[tuple[str, str, bool]] = []
        seen: set[str] = set()
        for value in self.ctx.settings.get("dbc.paths", []):
            resolved = str(workspace_files.resolve(str(value), workspace))
            seen.add(resolved)
            entries.append((str(value), resolved, resolved in self.dbc.databases))
        for path in self.dbc.databases:
            if path not in seen:
                entries.append((path, path, True))
        return entries

    def _build_dbc_menu(self) -> None:
        """One entry per database, and Remove all under them."""
        self.dbc_menu.clear()
        entries = self._dbc_entries()
        for remembered, resolved, loaded in entries:
            name = Path(resolved).name
            if not loaded:
                # Said in the menu rather than only in the log: this is where
                # somebody comes looking after a database has moved, and the
                # entry that has to go is the one that cannot be loaded.
                label = f"{name} (missing)"
            else:
                count = len(self.dbc.databases[resolved].messages)
                label = f"{name} ({count} messages)"
            action = self.dbc_menu.addAction(
                label, lambda r=remembered, p=resolved: self._remove_dbc(r, p)
            )
            action.setToolTip(resolved)
        if not entries:
            nothing = self.dbc_menu.addAction("No databases loaded")
            nothing.setEnabled(False)
            return
        self.dbc_menu.addSeparator()
        icons.beside(self.dbc_menu.addAction("Remove all", self._unload_dbcs), icons.REMOVE)

    def _remove_dbc(self, remembered: str, resolved: str) -> None:
        """Drop one database, from what is loaded and from what is remembered."""
        if not self.database_view.may_discard(resolved):
            return
        before = {msg.name for msg in self.dbc.messages()}
        self.dbc.unload(resolved)
        paths = [p for p in self.ctx.settings.get("dbc.paths", []) if str(p) != remembered]
        self.ctx.settings.set("dbc.paths", paths)
        self._forget_dbc_source(remembered)
        self._forget_decoded(before - {msg.name for msg in self.dbc.messages()})
        self._refresh_transmit_sources()
        self._watch_dbcs()
        self.events.information(f"Removed {Path(resolved).name}")

    def _forget_decoded(self, message_names) -> None:
        """Take a removed database's signals out of Signals and Plot.

        Only the messages no database still defines: two files can both have
        a message of one name, and removing one of them leaves it decoded.
        What was captured goes with them -- it stays in the trace and in any
        recording, and is decoded again if the database comes back.
        """
        self.signals.forget_groups(f"DBC {name}" for name in message_names)

    def _load_dbc_dialog(self) -> None:
        path = folders.open_file(
            self,
            self.ctx,
            folders.DBC,
            "Load CAN database",
            "CAN databases (*.dbc *.kcd *.sym *.arxml)",
            self.ctx.user_dir,
        )
        if path:
            self.load_dbc_file(path)

    def load_dbc_file(self, path: str) -> bool:
        """Load a database somebody chose, and remember it with the workspace.

        File > Load DBC, and a database double-clicked or given on the command
        line: each is kept for next time and listed under File > Remove DBC,
        and one from outside the workspace is offered a copy in it. Returns
        whether it loaded.
        """
        workspace = self.ctx.workspace_dir
        paths = list(self.ctx.settings.get("dbc.paths", []))
        chosen = Path(path).resolve()
        if any(workspace_files.resolve(p, workspace).resolve() == chosen for p in paths):
            loaded = self._load_dbc(path, offer_relaxing=True)  # remembered already
            self._watch_dbcs()
            return loaded
        value = keep_file.offer_and_load(
            self,
            self.ctx,
            path,
            workspace_files.DBC,
            lambda used: self._load_dbc(used, offer_relaxing=True),
        )
        if value is None:
            return False
        self.ctx.settings.set("dbc.paths", [*paths, value])
        sources = dict(self.ctx.settings.get(DBC_SOURCES_KEY, {}) or {})
        if workspace_files.resolve(value, workspace).resolve() != chosen:
            sources[value] = str(chosen)  # a copy: the original is the one that changes
        else:
            sources.pop(value, None)
        self.ctx.settings.set(DBC_SOURCES_KEY, sources)
        self._watch_dbcs()
        return True

    # --- databases changed on disk --------------------------------------------------------
    def _forget_dbc_source(self, remembered: str, before: str = "") -> None:
        """Forget where a database was copied from: the one remembered as
        ``remembered``, or the one loaded from ``before``."""
        sources = dict(self.ctx.settings.get(DBC_SOURCES_KEY, {}) or {})
        workspace = self.ctx.workspace_dir
        for value in list(sources):
            if value == str(remembered) or (
                before
                and workspace_files.resolve(value, workspace).resolve() == Path(before).resolve()
            ):
                sources.pop(value)
        if sources:
            self.ctx.settings.set(DBC_SOURCES_KEY, sources)
        else:
            self.ctx.settings.remove(DBC_SOURCES_KEY)

    def _dbc_in_use(self) -> dict[str, tuple[str, Path | None]]:
        """Each remembered database that is loaded, by the path it is loaded
        under: (its value in dbc.paths, the file it was copied from if that is there)."""
        workspace = self.ctx.workspace_dir
        sources = dict(self.ctx.settings.get(DBC_SOURCES_KEY, {}) or {})
        loaded = {Path(key).resolve(): key for key in self.dbc.databases}
        found: dict[str, tuple[str, Path | None]] = {}
        for value in self.ctx.settings.get("dbc.paths", []):
            key = loaded.get(workspace_files.resolve(str(value), workspace).resolve())
            if key is None:
                continue  # missing: nothing to read again
            source = sources.get(str(value))
            found[key] = (str(value), Path(source) if source and Path(source).is_file() else None)
        return found

    def _watch_dbcs(self) -> None:
        """Watch each database in use -- or for a copy, the file it came from.

        Only the ones remembered with the workspace: a database a hook loaded
        is the hook's to look after.
        """
        self.dbc_watch.watch(
            {key: source or Path(key) for key, (_value, source) in self._dbc_in_use().items()}
        )

    @Slot(list)
    def _dbcs_changed(self, keys: list) -> None:
        """Databases have new contents: one question about all of them."""
        keys = [key for key in keys if key in self.dbc.databases]
        if not keys:
            return
        names = ", ".join(Path(key).name for key in keys)
        many = len(keys) > 1
        answer = messages.question(
            self,
            DBCS_CHANGED_TITLE,
            DBCS_CHANGED_TEXT.format(
                names=names,
                verb="have" if many else "has",
                pronoun="they were" if many else "it was",
                pronoun2="them" if many else "it",
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            self.events.information(f"{names}: changed on disk, and not read again")
            return
        for key in keys:
            self.reload_dbc(key)

    def reload_dbc(self, key: str) -> bool:
        """Read a loaded database again, in its place among the others.

        Changes being made to it in the Database pane are asked about first:
        saved as a new file, or let go. A copy in the workspace is copied in
        again from where it came from. A file that no longer reads leaves the
        version there was loaded. Returns whether it was read.
        """
        _value, source = self._dbc_in_use().get(key, ("", None))
        if not self.database_view.may_discard(key):
            return False
        if source is not None and source.resolve() != Path(key).resolve():
            try:
                shutil.copy2(source, key)
            except OSError as exc:
                self.events.warning(f"{Path(key).name}: not copied in again from {source}: {exc}")
                return False
            self.events.information(f"{Path(key).name}: copied in again from {source}")
        self.database_view.forget_edit(key)
        before = {msg.name for msg in self.dbc.messages()}
        # Loaded under the same path, so it keeps its place: which of two
        # databases defining one message wins does not change by reading it.
        if not self._load_dbc(key, offer_relaxing=True):
            return False
        self._forget_decoded(before - {msg.name for msg in self.dbc.messages()})
        return True

    def _load_dbc(self, path: str, offer_relaxing: bool = False) -> bool:
        """Load a database, strictly unless told otherwise.

        A strict failure is offered as a question rather than treated as the
        end of it: the check is about how well formed the file is, and a
        database that fails it is usually still perfectly usable. Only when
        the user asked for this file, though -- the databases restored at
        startup must not put a dialog in front of a window that is still
        opening.
        """
        if not Path(path).exists():
            # Its own message, and one that says what to do about it. A file
            # that has moved is remembered for ever, so without this the same
            # failure is reported at every start with no way out of it but
            # removing every database.
            self.events.warning(f"DBC not found: {path}. File > Remove DBC takes it off the list.")
            return False
        strict = bool(self.ctx.settings.get("dbc.strict", True))
        try:
            db = self.dbc.load(path, strict=strict)
        except Exception as exc:  # cantools parse errors come in many types
            self.events.warning(f"DBC load failed: {path}: {exc}")
            if not strict or not offer_relaxing or not self._offer_relaxed_load(path, exc):
                return False
            try:
                db = self.dbc.load(path, strict=False)
            except Exception as exc2:
                self.events.warning(f"DBC load failed even unchecked: {path}: {exc2}")
                return False
            strict = False
        how = "" if strict else ", strict checks off"
        where = workspace_files.shown(path, self.ctx.workspace_dir)
        self.events.information(f"DBC loaded: {where} ({len(db.messages)} messages{how})")
        if clashes := self.dbc.clashes(path):
            # Said, because nothing else would: the earlier database goes on
            # being used, and this one's version of the message silently is not.
            some = ", ".join(
                f"{what} ({Path(other).name})" for what, other in clashes[:MOST_CLASHES]
            )
            more = len(clashes) - MOST_CLASHES
            self.events.warning(
                f"{Path(path).name}: {len(clashes)} message name(s) or identifier(s) are already "
                f"in a database loaded before it, which is the one used: {some}"
                + (f", and {more} more" if more > 0 else "")
                + ". Remove the other database to use this one's."
            )
        if hasattr(self, "tx"):
            self._refresh_transmit_sources()
        if hasattr(self, "canopen"):
            self._drop_pdos_a_database_decodes()
        return True

    def _offer_relaxed_load(self, path: str, exc: Exception) -> bool:
        """Ask whether to load a database that failed cantools' strict check."""
        return (
            messages.question(
                self,
                "Load this database anyway?",
                f"{Path(path).name} did not pass the strict check:\n\n{exc}\n\n"
                "That check is about how well formed the file is, not about whether "
                "its messages can be used, and databases that fail it are usually "
                "still fine to read and transmit.\n\n"
                "Load it anyway? Turning off Tools > Settings > Strict DBC checks stops the "
                "asking.",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            == QMessageBox.Yes
        )

    def _unload_dbcs(self) -> None:
        if not self.database_view.may_discard():
            return
        before = {msg.name for msg in self.dbc.messages()}
        for path in list(self.dbc.databases):
            self.dbc.unload(path)
        self.ctx.settings.set("dbc.paths", [])
        self.ctx.settings.remove(DBC_SOURCES_KEY)
        self._watch_dbcs()
        self._forget_decoded(before)
        self._refresh_transmit_sources()
        self.events.information("DBC databases unloaded")

    @Slot(list)
    def _check_frames(self, frames: list) -> None:
        """The counter and checksum of each frame of a message being checked.

        A frame found wrong carries what was wrong to the traces. The faults
        so far go to Signals and Plot, to be watched or plotted; the Event Log
        hears when a message starts failing and when it is right again, not
        a line a frame.
        """
        if not self.rx_checks.checks:
            return
        for f in frames:
            outcome = self.rx_checks.check(f)
            if outcome is None:
                continue
            f.checked, f.fault = outcome.said, outcome.fault
            check = outcome.check
            tally = self.rx_checks.tallies[check.key]
            values = {}
            if check.counter is not None:
                values["Counter faults"] = tally.counter_faults
            if check.checksum is not None:
                values["Checksum faults"] = tally.checksum_faults
            self.signals.push_many(f"Check {check.label}", f.timestamp, values)
            if outcome.started:
                self.events.warning(
                    f"{check.label} on {f.channel}: {outcome.fault}. "
                    "Said again once its frames are right."
                )
            elif outcome.ended:
                self.events.good(
                    f"{check.label} on {f.channel} is right again, after {outcome.ended} "
                    "frame(s) with faults."
                )

    def edit_rx_check(self, frame) -> None:
        """Trace > Check counter / checksum...: set, change or take away the
        check on a message a device sends, with the dialog CAN Transmit uses."""
        key = (frame.can_id, frame.extended)
        current = self.rx_checks.checks.get(key)
        message = self.dbc.message_for(frame)
        extra = {}
        if message is not None:
            # Offered by name, and previewed through the database, as for a
            # database row in CAN Transmit.
            decoded = self.dbc.decode(frame)
            extra = {
                "signals": [s.name for s in message.signals],
                "encode": lambda v: message.encode(v, padding=False, strict=False),
                "values": decoded[1] if decoded else {},
                "bits": {s.name: s.length for s in message.signals},
            }
        check = rx_checks.Check(
            frame.can_id, frame.extended, message=message.name if message is not None else ""
        )
        dialog = TxFieldsDialog(
            self,
            frame.data,
            current.counter if current else None,
            current.checksum if current else None,
            label=check.label,
            receiving=True,
            **extra,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        check.counter, check.checksum = dialog.counter(), dialog.checksum()
        self.rx_checks.set(check)
        self.ctx.settings.set(rx_checks.SETTING, self.rx_checks.to_list())
        if key in self.rx_checks.checks:
            fields = tx_fields.describe(check.counter, check.checksum)
            self.events.information(f"Checking {check.label} as it arrives: {fields}")
        elif current is not None:
            self.events.information(f"No longer checking {check.label}")

    def _decode_frames(self, frames: list) -> None:
        if not self.dbc.loaded:
            return
        for f in frames:
            decoded = self.dbc.decode(f)
            if decoded is not None:
                msg, values = decoded
                group = f"DBC {msg.name}"
                # Asked once, when the message is first seen, not per frame.
                first = self._is_new_to_signals(group, values)
                self.signals.push_many(group, f.timestamp, values, self.dbc.units(msg))
                if first:
                    self._name_values(group, self.dbc.choices(msg))

    @Slot(int, str, dict)
    def _on_pdo_update(self, node_id: int, pdo_name: str, values: dict) -> None:
        """A PDO's values into Signals and Plot -- unless a database decodes it.

        Either direction: a TPDO the node sends, or an RPDO sent to it.
        A DBC written for a CANopen device describes its PDOs as messages,
        with names and scaling; the PDO decode has the EDS's names and raw
        values. Both at once put the same frame in the list twice with
        numbers that disagree, 12.345 km beside 12345. The database was
        loaded on purpose to say what the frame means, so it wins.
        """
        cob_id = self.canopen.pdo_cob_id(node_id, pdo_name)
        if cob_id is not None and self.dbc.describes(cob_id):
            return
        group = f"CANopen node {node_id} {pdo_name}"
        first = self._is_new_to_signals(group, values)
        self.signals.push_many(group, self.bus.now(), values)
        if first:
            self._name_values(group, self.canopen.pdo_choices(node_id, pdo_name))

    def _is_new_to_signals(self, group: str, values: dict) -> bool:
        """Whether this is the first of a message's values to reach the signal list."""
        return any(self.signals.get(f"{group}/{name}") is None for name in values)

    @Slot(object)
    def _on_emcy(self, emergency) -> None:
        """A node's emergency into Signals and Plot, as its error code (see emcy.to_signals).

        On the bus clock when it reached this window, as a PDO's values are: the
        frame's own time stamp is the adapter's, on another clock.
        """
        emcy.to_signals(self.signals, emergency, self.bus.now())

    def _name_values(self, group: str, choices: dict[str, dict[int, str]]) -> None:
        """Tell the signal list what a message's values mean, where they are named."""
        for name, table in choices.items():
            self.signals.set_choices(f"{group}/{name}", table)

    def _drop_pdos_a_database_decodes(self) -> None:
        """Take out PDOs listed before a database describing them was loaded.

        From then on the database decodes them and the PDO decode stands
        aside; without this the PDO's rows would stay, stuck at their last
        raw value, beside the database's live ones.
        """
        network = self.canopen.network
        groups = [
            f"CANopen node {node_id} {config.name}"
            for node_id in (list(network.nodes) if network is not None else [])
            for config in self.canopen.pdo_configs(node_id)
            if self.dbc.describes(config.cob_id)
        ]
        self.signals.forget_groups(groups)

    @Slot(list)
    def _count_frames(self, frames: list) -> None:
        self._frame_count += len(frames)

    @Slot(str)
    def _restore_filter(self, name: str) -> None:
        """Give a channel that has just appeared the filter saved for it.

        A rename arrives here too, and it is the same bus with the same
        filter still on the driver -- so what is on it wins, and is written
        down again under the name it now has. Reading the new name's saved
        rules instead would quietly take the filter off, which is the safe
        direction but not the truthful one.
        """
        bus = self.channels.get(name)
        if bus is None:
            return
        if bus.filters:
            message_filter.remember(self.ctx, name, bus.filters)
            return
        bus.set_filters(message_filter.saved_rules(self.ctx, name))

    def _update_status(self) -> None:
        self.bus_status.refresh()
        # Without a phase: the blink has its own clock, and this is only
        # asking whether the selected channel is filtered -- which it may
        # have become from the status bar a moment ago.
        self.connect_bar.refresh_filter()
        parts = []
        if self.recorder.is_recording:
            parts.append(f"Recording {self.recorder.path.name} ({self.recorder.summary()})")
        parts.append(f"Total frames: {self._frame_count:,}")
        # What is held for the plot and for Export, and whether the start of
        # a long trace has gone: one figure for every pane, so it is here.
        signals, samples = self.signals.stored()
        if signals:
            parts.append(
                stored_text(signals, samples, self.signals.limit, self.signals.limit_reached())
            )
        self.bus_status.summary.setText("  |  ".join(parts))
