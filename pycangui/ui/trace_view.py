# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Trace dock: chronological list, or one row per id with the latest data.

Every frame gets a *kind* label (hook ``trace.frame_kind``, default CANopen
classifier) and a *group*. Three things narrow what is shown, and none of
them discard anything: the filter box matches text against the id, name,
channel and data; the Filter menu hides whole protocol groups or channels; and
Pause holds the display still while capture carries on. All of it is done
with proxy models and a pending queue, so nothing is lost and everything
reappears when the filter is relaxed.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QModelIndex, QSortFilterProxyModel, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QFont, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QStackedWidget,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pycangui.core.bus import Frame
from pycangui.core.classify import ERROR_GROUP, GROUPS, group_of
from pycangui.core.context import Context
from pycangui.core.hooks import Hooks
from pycangui.ui import fonts, icons
from pycangui.ui.column_widths import ColumnWidths
from pycangui.ui.latest_model import COLUMNS as LATEST_COLUMNS
from pycangui.ui.latest_model import (
    ROLE_CHANNEL,
    ROLE_GROUP,
    ROLE_SEARCH,
    STATISTICS,
    LatestModel,
)
from pycangui.ui.persist import remember, remember_columns
from pycangui.ui.refresh import LABEL as SLOW_LABEL
from pycangui.ui.refresh import SLOW_MS, display_choice
from pycangui.ui.trace_model import COLUMNS as TRACE_COLUMNS
from pycangui.ui.trace_model import TraceModel

MODES = ("Chronological", "Latest per ID")
CHECK_TIP = (
    "Check every frame of this message that arrives: its counter and its\n"
    "checksum, set up as for CAN Transmit. A frame that fails is marked here,\n"
    "the faults are counted in Signals and Plot, and the Event Log says when\n"
    "they start and stop."
)
DISPLAY_TIP = (
    "Only what this trace shows. A recording, the decoding, the other panes\n"
    "and anything being sent carry on at full rate whatever is chosen here:\n"
    "pausing the trace does not pause the bus, and does not pause a recording.\n"
    "\n"
    "Live adds rows as frames arrive.\n"
    f"{SLOW_LABEL} adds them four times a second rather than twenty, for a\n"
    "bus busy enough that the screen is a blur.\n"
    "Paused holds the display still; frames that arrive meanwhile are kept\n"
    "and appear when it is back to Live refresh or Slow refresh."
)
#: Each choice's own tooltip, for when it is hovered in the list.
DISPLAY_ITEM_TIPS = (
    "Rows are added as frames arrive.",
    "Rows are added four times a second. Display only: every frame is still\n"
    "captured, decoded and recorded as it arrives.",
    "The display holds still. Display only: frames are still captured,\n"
    "decoded and recorded, and appear when it is back to Live refresh or Slow refresh.",
)
MAX_PENDING = 200_000  # frames held while paused, oldest dropped beyond this


class _TraceFilter(QSortFilterProxyModel):
    """Hides rows by protocol group, by channel, and by a text search.

    The text is matched against the id, the kind, the channel and the data, so
    "185", "txpdo", "drive bus" and "de ad" all work. Several words all have
    to match, which makes "185 tx" mean what it looks like.
    """

    def __init__(self) -> None:
        super().__init__()
        self.hidden_groups: set[str] = set()
        self.hidden_channels: set[str] = set()
        self.terms: list[str] = []
        self.setSortRole(Qt.UserRole)
        self.setDynamicSortFilter(True)

    def filterAcceptsRow(self, source_row: int, parent: QModelIndex) -> bool:
        if not (self.hidden_groups or self.hidden_channels or self.terms):
            return True
        model = self.sourceModel()
        index = model.index(source_row, 0, parent)
        if self.hidden_groups and model.data(index, ROLE_GROUP) in self.hidden_groups:
            return False
        if self.hidden_channels and model.data(index, ROLE_CHANNEL) in self.hidden_channels:
            return False
        if self.terms:
            haystack = model.data(index, ROLE_SEARCH) or ""
            return all(term in haystack for term in self.terms)
        return True

    def set_hidden(self, groups: set[str], channels: set[str]) -> None:
        self.hidden_groups = set(groups)
        self.hidden_channels = set(channels)
        self.invalidate()

    def set_text(self, text: str) -> None:
        self.terms = text.lower().split()
        self.invalidate()


#: The widest identifier there is: 29 bits, eight hex digits.
WIDEST_ID = "1FFFFFFF"
#: What the Data column starts wide enough for: a classic frame, full.
EIGHT_BYTES = "FF FF FF FF FF FF FF FF"


#: How often a trace's columns are fitted to new rows in *Column widths >
#: Manual*. Rows arrive twenty times a second, and fitting measures them.
REFIT_MS = 500


class _Header(QHeaderView):
    """A header whose columns are fitted to what is in them, but never
    narrower than given: the Data column is as wide as its heading until the
    first frame arrives, and then pushes every column after it sideways.
    Fitted by *Column widths*, in either of its ways, so this holds in both."""

    def __init__(self, table: QTableView, at_least: dict[int, int]) -> None:
        super().__init__(Qt.Horizontal, table)
        self._at_least = at_least
        # What a table's own header has, and one made by hand does not.
        self.setSectionsClickable(True)
        self.setHighlightSections(True)

    def sectionSizeFromContents(self, logical_index: int):
        size = super().sectionSizeFromContents(logical_index)
        size.setWidth(max(size.width(), self._at_least.get(logical_index, 0)))
        return size


def _table(model, font: QFont, id_column: int, data_column: int, settings, key: str) -> QTableView:
    table = QTableView()
    table.setTabKeyNavigation(False)  # Tab leaves it; the arrows move in it
    table.setFont(font)
    wide = table.fontMetrics().horizontalAdvance(EIGHT_BYTES) + 16
    table.setHorizontalHeader(_Header(table, {data_column: wide}))
    table.setModel(model)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(18)
    # The id at eight digits rather than fitted. Fitting measures a sample of
    # rows, and on a bus that starts with 11-bit ids -- CANopen before J1939
    # has claimed an address -- it settled three digits wide and elided every
    # 29-bit id after it to "18...". In Manual it can be dragged narrower:
    # somebody on a bus of 11-bit ids knows that they are.
    eight_digits = table.fontMetrics().horizontalAdvance(WIDEST_ID) + 16
    table.widths = ColumnWidths(
        table, settings, key, fixed={id_column: eight_digits}, refit_ms=REFIT_MS
    )
    return table


class TraceView(QWidget):
    #: Check counter / checksum..., for the frame chosen: the window has the
    #: checks, the database and the dialog.
    check_requested = Signal(object)

    def __init__(self, hooks: Hooks, ctx: Context, key: str = "trace") -> None:
        super().__init__()
        self.hooks = hooks
        self.ctx = ctx
        #: Where this trace's settled choices are kept. There can be more than
        #: one trace, and the reason to open a second is that it should show
        #: something the first does not -- so the filter, the mode and the
        #: autoscroll belong to the instance rather than to traces in general.
        self.key = key
        self._pending: list[Frame] = []  # frames captured while paused
        # Extra labellers tried after the hook, before the CANopen classifier (DBC names)
        self.classifiers: list[Callable[[Frame], str | None]] = []
        mono = fonts.mono()
        self.model = TraceModel()
        self.latest = LatestModel()
        self._trace_proxy = _TraceFilter()
        self._trace_proxy.setSourceModel(self.model)
        self._latest_proxy = _TraceFilter()
        self._latest_proxy.setSourceModel(self.latest)
        # The pane's own, so they go with it rather than holding it in memory
        # through the connections to them that Qt keeps.
        for owned in (self.model, self.latest, self._trace_proxy, self._latest_proxy):
            owned.setParent(self)

        # The widths are every trace's, as the other lists' are every list's
        # of their kind: a second trace is for another filter, not another shape.
        self.table = _table(
            self._trace_proxy,
            mono,
            TRACE_COLUMNS.index("ID"),
            TRACE_COLUMNS.index("Data"),
            ctx.settings,
            "trace.rows",
        )
        self.table.setAccessibleName("CAN trace, in order of arrival")
        self.latest_table = _table(
            self._latest_proxy,
            mono,
            LATEST_COLUMNS.index("ID"),
            LATEST_COLUMNS.index("Data"),
            ctx.settings,
            "trace.latest",
        )
        self.latest_table.setAccessibleName("CAN trace, latest of each message")
        self.latest_table.setSortingEnabled(True)
        self.latest_table.sortByColumn(0, Qt.AscendingOrder)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.latest_table)

        self.mode = QComboBox()
        self.mode.setAccessibleName("Trace order")
        self.mode.setToolTip(
            "Chronological lists every frame as it arrives.\n"
            "Latest per ID keeps one row per identifier, showing its newest\n"
            "data with how often it has been seen and how fast."
        )
        self.mode.addItems(MODES)
        self.mode.currentIndexChanged.connect(self._on_mode_changed)
        self.autoscroll = QCheckBox("Autoscroll")
        self.autoscroll.setChecked(True)
        # Two ticks, shown as one menu -- Live refresh, Slow refresh or Paused; see
        # refresh.display_choice.
        self.pause = QCheckBox("Pause", self)
        self.pause.toggled.connect(self._on_pause)
        #: Rows are held and added in one go rather than as they arrive. The
        #: same queue Pause fills, because it is the same thing done for a
        #: quarter of a second at a time.
        self.slow = QCheckBox(SLOW_LABEL, self)
        #: Runs only while Slow refresh is ticked; see _on_slow. Built before
        #: the box is connected, because remember() restoring a ticked one
        #: fires toggled from inside this constructor.
        self._slow_timer = QTimer(self, interval=SLOW_MS, timeout=self._flush)
        self.slow.toggled.connect(self._on_slow)
        self.display = display_choice(self.pause, self.slow, DISPLAY_TIP, DISPLAY_ITEM_TIPS)
        self.display.setAccessibleName("Trace refresh")

        self.search = QLineEdit()
        self.search.setAccessibleName("Filter the trace")
        hint = "filter: id, name, channel or data..."
        self.search.setPlaceholderText(hint)
        self.search.setClearButtonEnabled(True)
        # The hint, and the clear button, which is as wide as the box is tall.
        clear = self.search.sizeHint().height()
        self.search.setMaximumWidth(fonts.width_for(self.search, hint) + clear)
        self.search.textChanged.connect(self._on_search)

        self.count_label = QLabel("")
        self.count_label.setToolTip("Rows shown of rows captured")

        # Filter menu: one checkable action per group, all shown by default
        self.filter_button = QToolButton()
        self.filter_button.setText("Filter")
        self.filter_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        icons.beside(self.filter_button, icons.FILTER)
        self.filter_button.setToolTip(
            "Hide whole protocol groups or channels. Nothing is discarded:\n"
            "the count reads shown of captured, and unhiding brings it back."
        )
        self.filter_button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.filter_button)
        self._group_actions: dict[str, QAction] = {}
        hidden = set(ctx.settings.get(f"{key}.hidden_groups", []))
        for group in GROUPS:
            action = menu.addAction(group)
            action.setCheckable(True)
            action.setChecked(group not in hidden)
            action.toggled.connect(self._on_filter_changed)
            self._group_actions[group] = action
        menu.addSeparator()
        self._channel_menu = menu.addMenu("Channels")
        self._channel_actions: dict[str, QAction] = {}
        menu.addSeparator()
        menu.addAction("Show all", self._show_all)  # no icon: the groups above are ticks
        self.filter_button.setMenu(menu)
        self._apply_filter(save=False)

        # Which columns, per mode: the two tables answer different questions
        # and have nothing in common but the word column. On the header's
        # right-click, and on the table's own beside Copy -- right-clicking a
        # header is a convention rather than something anybody can see, and
        # a button for it had made the row too long to read.
        self._column_menus = {
            0: remember_columns(ctx, f"{key}.trace_columns", self.table),
            1: remember_columns(ctx, f"{key}.latest_columns", self.latest_table, STATISTICS),
        }

        # Settled choices about how to read the trace, not what is in it.
        # Last of the three, and it has to stay last: restoring a saved mode
        # changes the combo box, which fires currentIndexChanged from inside
        # this constructor, so everything _on_mode_changed reaches for must
        # already exist. It did not, and a workspace left in Latest per ID
        # threw on startup.
        remember(ctx, f"{key}.mode", self.mode)
        remember(ctx, f"{key}.autoscroll", self.autoscroll)
        # Restoring it ticked has to start the timer, which _on_slow does.
        remember(ctx, f"{key}.slow", self.slow)

        clear = icons.beside(QPushButton("Clear"), icons.CLEAR)
        clear.clicked.connect(self.clear)

        bar = QHBoxLayout()
        bar.addWidget(self.mode)
        bar.addWidget(self.display)
        bar.addWidget(self.autoscroll)
        # The search box takes spare width first, up to its maximum, and the
        # gap only what is left: sharing it equally shrank the box while
        # there was still empty space beside it.
        bar.addWidget(self.search, 1)
        bar.addWidget(self.filter_button)
        bar.addStretch(0)
        bar.addWidget(self.count_label)
        bar.addWidget(clear)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.addLayout(bar)
        layout.addWidget(self.stack)

        self._rate_timer = QTimer(self, interval=500, timeout=self.latest.refresh_rates)
        self._rate_timer.start()
        if self.slow.isChecked():
            self._slow_timer.start()

        for mode, table in enumerate((self.table, self.latest_table)):
            table.setSelectionBehavior(QAbstractItemView.SelectRows)
            copy = icons.beside(QAction("Copy", table), icons.COPY)
            copy.setShortcut(QKeySequence.Copy)
            copy.setShortcutContext(Qt.WidgetShortcut)
            copy.triggered.connect(self.copy_selection)
            table.addAction(copy)
            columns = QAction("Columns", table)
            columns.setMenu(self._column_menus[mode])
            table.addAction(columns)
            check = icons.beside(QAction("Check counter / checksum...", table), icons.CALCULATE)
            check.setToolTip(CHECK_TIP)
            check.triggered.connect(self._ask_to_check)
            table.addAction(check)
            table.setContextMenuPolicy(Qt.ActionsContextMenu)

    def chosen_frame(self) -> Frame | None:
        """The frame on the row chosen in whichever view is showing."""
        view = self.stack.currentWidget()
        index = view.currentIndex()
        if not index.isValid():
            return None
        proxy = view.model()
        source = proxy.mapToSource(index)
        return proxy.sourceModel().frame(source.row())

    def _ask_to_check(self) -> None:
        if (frame := self.chosen_frame()) is not None and not frame.error:
            self.check_requested.emit(frame)

    # --- filtering -----------------------------------------------------------------
    def hidden_groups(self) -> set[str]:
        return {g for g, a in self._group_actions.items() if not a.isChecked()}

    def hidden_channels(self) -> set[str]:
        return {c for c, a in self._channel_actions.items() if not a.isChecked()}

    def _note_channel(self, name: str) -> None:
        """Channels appear in the filter menu as soon as one is seen on them."""
        if name in self._channel_actions:
            return
        action = self._channel_menu.addAction(name)
        action.setCheckable(True)
        hidden = set(self.ctx.settings.get(f"{self.key}.hidden_channels", []))
        action.setChecked(name not in hidden)
        action.toggled.connect(self._on_filter_changed)
        self._channel_actions[name] = action

    def _on_filter_changed(self, _checked: bool) -> None:
        self._apply_filter(save=True)

    def _apply_filter(self, save: bool) -> None:
        groups = self.hidden_groups()
        channels = self.hidden_channels()
        self._trace_proxy.set_hidden(groups, channels)
        self._latest_proxy.set_hidden(groups, channels)
        total = len(groups) + len(channels)
        self.filter_button.setText("Filter" if not total else f"Filter ({total} hidden)")
        if save:
            self.ctx.settings.set(f"{self.key}.hidden_groups", sorted(groups))
            self.ctx.settings.set(f"{self.key}.hidden_channels", sorted(channels))
        self._update_count()

    def _show_all(self) -> None:
        for action in (*self._group_actions.values(), *self._channel_actions.values()):
            action.setChecked(True)
        self.search.clear()

    @Slot(str)
    def _on_search(self, text: str) -> None:
        self._trace_proxy.set_text(text)
        self._latest_proxy.set_text(text)
        self._update_count()

    @Slot(bool)
    def _on_pause(self, paused: bool) -> None:
        if not paused and self._pending:
            self._append(self._pending)
            self._pending = []
        self._update_count()

    @Slot(bool)
    def _on_slow(self, slow: bool) -> None:
        """Start or stop holding rows back, and show what is held right away.

        Unticking shows the held rows at once rather than at the end of the
        last quarter second: the answer to "what is on the bus now" should
        not arrive after the question.
        """
        if slow:
            self._slow_timer.start()
        else:
            self._slow_timer.stop()
            self._flush()

    def _flush(self) -> None:
        """Add what has arrived since the last repaint, if anything has.

        Does nothing while paused: Pause fills the same queue and means it
        to stay there.
        """
        if self._pending and not self.pause.isChecked():
            self._append(self._pending)
            self._pending = []

    def _update_count(self) -> None:
        shown = self.stack.currentWidget().model().rowCount()
        total = self.model.rowCount() if self.stack.currentIndex() == 0 else self.latest.rowCount()
        held = f" (+{len(self._pending)} held)" if self._pending else ""
        self.count_label.setText(f"{shown} of {total}{held}")

    # --- frames ----------------------------------------------------------------------
    def _classify(self, frames: list[Frame]) -> None:
        """Name a frame, in order of who has the best claim to know.

        The hook first, because it is this workspace's own answer about this
        product. Then the databases somebody loaded, which name what they
        were written to name. Then each protocol, and only where it has been
        told what it is looking at: the XCP identifiers somebody typed, the
        UDS addresses in the pane, the CANopen ids of nodes that are
        actually there.

        This order used to be the other way about, on the grounds that
        "TxPDO1 n5" says which node sent a frame where a database name
        cannot. True on a CANopen bus. On a bus with no CANopen on it, the
        predefined connection set claims 0x180 to 0x67F and the names in the
        database somebody deliberately loaded never got a look in.

        The group follows the name, so a frame nobody can account for sits
        under Other rather than being filed as a PDO.
        """
        for f in frames:
            if f.error:
                # An error frame is the controller reporting a fault, not a
                # message: its id carries error flags rather than an
                # identifier, so none of the decoders apply to it. Its own
                # group means the Filter menu can hide them, which matters
                # because a bus in trouble produces them faster than anything
                # else on the wire.
                f.kind = f"Bus error: {f.error_type}" if f.error_type else "Bus error"
                f.group = ERROR_GROUP
                continue
            kind = self.hooks.call("trace", "frame_kind", f)
            if kind is None:
                for fn in self.classifiers:
                    if kind := fn(f):
                        break
            f.kind = kind or ""
            f.group = group_of(f.kind) if f.kind else ("J1939" if f.extended else "Other")

    def _on_mode_changed(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.autoscroll.setEnabled(index == 0)
        self._update_count()

    @Slot(list)
    def on_frames(self, frames: list[Frame]) -> None:
        self._classify(frames)
        if self.pause.isChecked():
            self._pending.extend(frames)  # captured, just not shown yet
            del self._pending[:-MAX_PENDING]
            self._update_count()
            return
        if self.slow.isChecked():
            # Queued for the next tick, and deliberately without touching the
            # count: repainting the label on every batch is the repaint this
            # setting exists to stop.
            self._pending.extend(frames)
            del self._pending[:-MAX_PENDING]
            return
        self._append(frames)

    def _append(self, frames: list[Frame]) -> None:
        for f in frames:
            self._note_channel(f.channel)
        self.model.append(frames)
        self.latest.append(frames)
        if self.autoscroll.isChecked() and self.stack.currentIndex() == 0:
            self.table.scrollToBottom()
        self._update_count()

    @Slot()
    def clear(self) -> None:
        self.model.clear()
        self.latest.clear()
        self._pending = []
        self._update_count()

    # --- copying ---------------------------------------------------------------------
    def copy_selection(self) -> None:
        """Selected rows as tab separated text, ready to paste into a report."""
        view = self.stack.currentWidget()
        model = view.model()
        rows = sorted({i.row() for i in view.selectionModel().selectedIndexes()})
        if not rows:
            return
        columns = range(model.columnCount())
        header = "\t".join(str(model.headerData(c, Qt.Horizontal) or "") for c in columns)
        lines = [header]
        for row in rows:
            lines.append("\t".join(str(model.index(row, c).data() or "").strip() for c in columns))
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.ctx.log(f"Trace: {len(rows)} row(s) copied")
