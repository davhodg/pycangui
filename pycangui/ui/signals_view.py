# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Signals pane: every live signal in the hub, grouped by source, with its
latest value and two checkboxes: Plot Y1 draws it against the plot's left
axis, Plot Y2 against the second axis on the right.

While the plot's cursors are on, six more columns read them for each plotted
signal: its value at A and at B, the change between, and its lowest, highest
and mean between them. Columns rather than labels on the plot, so that they
are in a list a screen reader walks and can be copied, and nothing is drawn
over the curves. They come and go with the cursors and are not among the
columns somebody chooses, since without cursors they have nothing to say."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pycangui.core.named_values import shown
from pycangui.core.signals import SignalHub
from pycangui.ui import fonts
from pycangui.ui.column_widths import ColumnWidths
from pycangui.ui.tick_cells import TickCells

ROLE_KEY = Qt.UserRole

#: The two checkbox columns: Plot Y1, the left axis, and Plot Y2, the right.
PLOT = 3
RIGHT = 4
#: The statistics, hidden until asked for from the right-click: four more
#: columns on a list that opens in a third of the pane is a list nobody can
#: read. Each is kept for every signal whether its column shows or not.
COUNT, RATE, MINIMUM, MAXIMUM = 5, 6, 7, 8
#: What the cursors read, for the plotted signals.
AT_A, AT_B, CHANGE, LOWEST, HIGHEST, MEAN = 9, 10, 11, 12, 13, 14
CURSOR_COLUMNS = (AT_A, AT_B, CHANGE, LOWEST, HIGHEST, MEAN)
#: Sent on to pyscopegui: shown only while sending is switched on.
SEND = 15
HEADERS = [
    "Signal", "Value", "Unit", "Plot Y1", "Plot Y2", "Count", "Rate", "Min", "Max",
    "At A", "At B", "Change", "Lowest", "Highest", "Mean", "UDP out",
]  # fmt: skip
UNIT = 2
#: Left to right as they are shown: Min and Max sit beside the value they are
#: the extremes of, and Unit after them. The columns are moved into this
#: order on screen rather than renumbered, so a column is still the number
#: everything else knows it by. The cursors' columns come after the two
#: checkboxes, so turning the cursors on moves nothing already there.
SHOWN_ORDER = (0, 1, MINIMUM, MAXIMUM, UNIT, PLOT, RIGHT, SEND, *CURSOR_COLUMNS, COUNT, RATE)
#: The columns that can be hidden, in the order the menu offers them. Unit is
#: one of them, and the only one showing until somebody chooses otherwise.
OPTIONAL = {"Min": MINIMUM, "Max": MAXIMUM, "Unit": UNIT, "Count": COUNT, "Rate": RATE}
DEFAULT_COLUMNS = ("Unit",)
COLUMN_TIPS = {
    COUNT: "How many samples of the signal have arrived since the history was last cleared.\n"
    "All of them, so it goes on rising past the history limit: the limit is on\n"
    "how many are kept for the plot and for Export, not on how many are counted.",
    RATE: "Samples a second, over the last second of the signal's own samples:\n"
    "how fast it was arriving when it last arrived, and 0 once it has stopped.",
    MINIMUM: "The smallest value since the history was last cleared.",
    MAXIMUM: "The largest value since the history was last cleared.",
    UNIT: "The unit the value is in, where the database or the EDS gives one.",
    AT_A: "The value at cursor A: the sample at it, or the last one before it.\n"
    "Not worked out between samples: a value that was never sent is not shown.",
    AT_B: "The value at cursor B: the sample at it, or the last one before it.",
    CHANGE: "The value at B less the value at A.",
    LOWEST: "The lowest sample between the cursors.\n"
    "Not Min, which is the lowest since the history was last cleared.",
    HIGHEST: "The highest sample between the cursors.\n"
    "Not Max, which is the highest since the history was last cleared.",
    MEAN: "The mean of the samples between the cursors: each sample counts the\n"
    "same, however long it was until the next, so a signal sent faster at\n"
    "some times than others leans toward those times.",
}
Y1_TIP = "Plot the signal against the left Y axis.\nRight-click to plot or unplot several at once."
MENU_TIP = (
    "Right-click to plot or unplot every signal, or every signal of one message,\n"
    "to show the Count, Rate, Min and Max columns, and to put the list below the plot."
)


def _number(value: float | None, choices=None) -> str:
    """A value as the Value column writes it; nothing for none yet.

    With its name where the signal's values have names: ``Run (1)``.
    """
    if value is None:
        return ""
    if (text := shown(value, choices)) is not None:
        return text
    return (
        f"{value:.6g}" if isinstance(value, float) and not value.is_integer() else f"{int(value)}"
    )


BELOW_TEXT = "List below the plot"
BELOW_TIP = (
    "Put this list under the plot rather than beside it: the plot gets the\n"
    "whole width, and the list room for more columns -- in a pane undocked\n"
    "and made full screen, say. Kept with this pane."
)
Y2_TIP = (
    "Plot the signal against a second Y axis, on the right of the plot, with a\n"
    "scale of its own. A signal is on one axis at a time."
)
SEND_TIP = (
    "Send the signal's values to pyscopegui over UDP multicast, to show beside\n"
    "its instruments or to trigger on. Shown while Tools > Settings > UDP\n"
    "multicast > Signals for pyscopegui is on; kept with the workspace."
)


class SignalsView(QWidget):
    plot_toggled = Signal(str, bool)  # key, on
    #: UDP out was ticked or unticked by hand.
    send_toggled = Signal(str, bool)
    axis_toggled = Signal(str, bool)  # key, on the right hand axis
    #: *Unplot all* was pressed: whatever remembers what was plotted forgets
    #: the lot, including signals that have no row yet to untick.
    all_unplotted = Signal()
    #: Which optional columns are showing changed, for whoever remembers it.
    columns_changed = Signal(list)
    #: *List below the plot* was ticked or unticked on the right-click.
    below_wanted = Signal(bool)

    def __init__(self, hub: SignalHub, settings=None, now=None) -> None:
        super().__init__()
        self.hub = hub
        #: The window's clock, for telling a signal that has stopped from one
        #: that is slow. Without it a rate is the last one there was.
        self._now = now
        self._groups: dict[str, QTreeWidgetItem] = {}
        self._items: dict[str, QTreeWidgetItem] = {}
        self._updating = False
        #: Whether the pane shows this list below the plot rather than beside
        #: it: the pane's to decide and remember, said here for the menu.
        self.below = False
        #: The cursors' times, (A, B), while they are on.
        self._cursors: tuple[float, float] | None = None
        #: Key -> (the span's ends and its first and last times, its Stretch):
        #: worked out again only when the samples between the cursors change,
        #: not every time the list is refreshed.
        self._stretches: dict[str, tuple[tuple, object]] = {}

        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Signals")
        self.tree.setItemDelegate(TickCells(self.tree))
        self.tree.setHeaderLabels(HEADERS)
        self.tree.headerItem().setToolTip(PLOT, Y1_TIP)
        self.tree.headerItem().setToolTip(RIGHT, Y2_TIP)
        for column, tip in COLUMN_TIPS.items():
            self.tree.headerItem().setToolTip(column, tip)
        header = self.tree.header()
        for place, column in enumerate(SHOWN_ORDER):
            header.moveSection(header.visualIndex(column), place)
        for name, column in OPTIONAL.items():
            self.tree.setColumnHidden(column, name not in DEFAULT_COLUMNS)
        for column in CURSOR_COLUMNS:
            self.tree.setColumnHidden(column, True)
        self.tree.setColumnHidden(SEND, True)
        self.tree.headerItem().setToolTip(SEND, SEND_TIP)
        #: Whether a signal is ticked to send, for a row as it appears.
        self.is_sent = lambda _key: False
        self.tree.setFont(fonts.mono())
        self.widths = ColumnWidths(self.tree, settings, "signals")
        self.tree.itemChanged.connect(self._on_item_changed)

        self.search = QLineEdit()
        self.search.setAccessibleName("Filter signals")
        self.search.setPlaceholderText("filter signals...")
        self.search.textChanged.connect(self._apply_search)
        # Plotting and unplotting several at once is on the right-click,
        # over the list or its two Plot headings, rather than a button here.
        self.tree.setToolTip(MENU_TIP)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        header = self.tree.header()
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        bar = QHBoxLayout()
        bar.addWidget(self.search, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.addLayout(bar)
        layout.addWidget(self.tree)

        hub.added.connect(self._on_added)
        hub.removed.connect(self._on_removed)
        self._refresh_timer = QTimer(self, interval=200, timeout=self._refresh_values)
        self._refresh_timer.start()
        for key in hub.keys():
            self._on_added(key)

    @Slot(str)
    def _on_added(self, key: str) -> None:
        s = self.hub.get(key)
        if s is None or key in self._items:
            return
        group = self._groups.get(s.group)
        if group is None:
            group = QTreeWidgetItem([s.group])
            group.setFlags(group.flags() & ~Qt.ItemIsUserCheckable)
            self._groups[s.group] = group
            self.tree.addTopLevelItem(group)
            group.setExpanded(True)
        self._updating = True
        item = QTreeWidgetItem([s.name, "", s.unit, "", ""])
        item.setData(0, ROLE_KEY, key)
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(PLOT, Qt.Unchecked)
        item.setCheckState(RIGHT, Qt.Unchecked)
        item.setCheckState(SEND, Qt.Checked if self.is_sent(key) else Qt.Unchecked)
        group.addChild(item)
        self._items[key] = item
        self._updating = False
        self._apply_search(self.search.text())

    @Slot(list)
    def _on_removed(self, keys: list) -> None:
        """Take forgotten signals off the list, and a source left empty with them."""
        for key in keys:
            self._stretches.pop(key, None)
            item = self._items.pop(key, None)
            if item is None:
                continue
            group = item.parent()
            group.removeChild(item)
            if group.childCount() == 0:
                name = next((g for g, it in self._groups.items() if it is group), None)
                self._groups.pop(name, None)
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(group))

    def _refresh_values(self) -> None:
        if not self.isVisible():
            return
        for key, item in self._items.items():
            s = self.hub.get(key)
            if s is not None and s.latest is not None:
                text = _number(s.latest, s.choices)
                if item.text(1) != text:
                    item.setText(1, text)
                if s.unit and not item.text(2):
                    item.setText(2, s.unit)
            if s is not None:
                self._show_statistics(item, s)
                if self._cursors is not None:
                    self._show_cursors(key, item, s)

    def _time(self) -> float | None:
        return self._now() if self._now is not None else None

    def _show_statistics(self, item: QTreeWidgetItem, s) -> None:
        """Fill the statistics columns that are showing, and only those."""
        for column, text in (
            (COUNT, lambda: f"{s.count:,}" if s.count else ""),
            (RATE, lambda: "" if (rate := s.rate(self._time())) is None else f"{rate:.4g}"),
            (MINIMUM, lambda: _number(s.minimum, s.choices)),
            (MAXIMUM, lambda: _number(s.maximum, s.choices)),
        ):
            if self.tree.isColumnHidden(column):
                continue
            if item.text(column) != (new := text()):
                item.setText(column, new)

    # --- the plot's cursors ------------------------------------------------------------
    @Slot(object)
    def set_cursors(self, where: tuple[float, float] | None) -> None:
        """The cursors were put or moved to (A, B), or turned off with None."""
        was_on = self._cursors is not None
        self._cursors = None if where is None else (float(where[0]), float(where[1]))
        if (self._cursors is not None) != was_on:
            for column in CURSOR_COLUMNS:
                self.tree.setColumnHidden(column, self._cursors is None)
        if self._cursors is None:
            self._stretches.clear()
            for item in self._items.values():
                for column in CURSOR_COLUMNS:
                    item.setText(column, "")
            return
        for key, item in self._items.items():
            if (s := self.hub.get(key)) is not None:
                self._show_cursors(key, item, s)

    @property
    def cursors(self) -> tuple[float, float] | None:
        return self._cursors

    def _plotted(self, item: QTreeWidgetItem) -> bool:
        return Qt.Checked in (item.checkState(PLOT), item.checkState(RIGHT))

    def _show_cursors(self, key: str, item: QTreeWidgetItem, s) -> None:
        """Fill the cursors' columns for one signal, if it is on the plot."""
        texts = [""] * len(CURSOR_COLUMNS)
        if self._plotted(item):
            a, b = self._cursors
            at_a, at_b = s.value_at(a), s.value_at(b)
            texts[0] = _number(at_a, s.choices)
            texts[1] = _number(at_b, s.choices)
            # A difference is a number even between named values: Run less Off
            # is 1, not a state called "1".
            texts[2] = "" if at_a is None or at_b is None else _number(at_b - at_a)
            stretch = self._stretch(key, s, a, b)
            if stretch is not None:
                texts[3] = _number(stretch.lowest, s.choices)
                texts[4] = _number(stretch.highest, s.choices)
                texts[5] = _number(stretch.mean)
        else:
            self._stretches.pop(key, None)
        for column, text in zip(CURSOR_COLUMNS, texts, strict=True):
            if item.text(column) != text:
                item.setText(column, text)

    def _stretch(self, key: str, s, a: float, b: float):
        first, last = s.span(a, b)
        # The times at the ends as well as where they are: trimming the oldest
        # samples moves every index, and the same two numbers can then be a
        # different stretch.
        mark = (first, last, s.times[first], s.times[last - 1]) if last > first else None
        held = self._stretches.get(key)
        if held is not None and held[0] == mark:
            return held[1]
        stretch = s.stretch(first, last)
        self._stretches[key] = (mark, stretch)
        return stretch

    # --- which optional columns show --------------------------------------------------
    def columns(self) -> list[str]:
        """The optional columns that are showing, by name."""
        return [name for name, column in OPTIONAL.items() if not self.tree.isColumnHidden(column)]

    def set_columns(self, names) -> None:
        for name, column in OPTIONAL.items():
            self.tree.setColumnHidden(column, name not in names)
        self._refresh_values()

    def _toggle_column(self, name: str, on: bool) -> None:
        self.tree.setColumnHidden(OPTIONAL[name], not on)
        self._refresh_values()
        self.columns_changed.emit(self.columns())

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating or column not in (PLOT, RIGHT, SEND):
            return
        key = item.data(0, ROLE_KEY)
        if not key:
            return
        if column == SEND:
            self.send_toggled.emit(key, item.checkState(SEND) == Qt.Checked)
            return
        if self._cursors is not None and (s := self.hub.get(key)) is not None:
            self._show_cursors(key, item, s)
        y1 = item.checkState(PLOT) == Qt.Checked
        y2 = item.checkState(RIGHT) == Qt.Checked
        # One axis at a time. Two boxes both ticked would read as the signal
        # drawn twice, so ticking one moves it there and unticks the other,
        # and unticking the ticked one takes it off the plot.
        if column == PLOT:
            if y1 and y2:
                self._tick(item, RIGHT, False)
                self.axis_toggled.emit(key, False)  # the same curve, moved left
            else:
                self.plot_toggled.emit(key, y1)
            return
        if y2 and y1:
            self._tick(item, PLOT, False)
            self.axis_toggled.emit(key, True)  # the same curve, moved right
        elif y2:
            self.plot_toggled.emit(key, True)
            self.axis_toggled.emit(key, True)
        else:
            self.plot_toggled.emit(key, False)

    def _tick(self, item: QTreeWidgetItem, column: int, on: bool) -> None:
        """Set a checkbox without it counting as somebody ticking it."""
        self._updating = True
        item.setCheckState(column, Qt.Checked if on else Qt.Unchecked)
        self._updating = False

    def show_send(self, on: bool) -> None:
        """Show the UDP out column, while sending is switched on."""
        self.tree.setColumnHidden(SEND, not on)

    def set_sent(self, key: str, on: bool) -> None:
        """Tick or untick UDP out without it counting as somebody doing it."""
        if (item := self._items.get(key)) is not None:
            self._tick(item, SEND, on)

    def set_plotted(self, key: str, on: bool) -> None:
        item = self._items.get(key)
        if item is None:
            return
        if not on:
            self._tick(item, PLOT, False)
            self._tick(item, RIGHT, False)
        elif item.checkState(RIGHT) != Qt.Checked:
            self._tick(item, PLOT, True)

    def set_right(self, key: str, on: bool) -> None:
        """Show a plotted signal on the right axis, or back on the left."""
        item = self._items.get(key)
        if item is not None:
            self._tick(item, RIGHT, on)
            self._tick(item, PLOT, not on)

    # --- several at once, on the right-click ------------------------------------------
    def _tree_menu(self, at) -> None:
        item = self.tree.itemAt(at)
        column = self.tree.columnAt(at.x())
        self.menu_for(item, column).exec(self.tree.viewport().mapToGlobal(at))

    def _header_menu(self, at) -> None:
        header = self.tree.header()
        self.menu_for(None, header.logicalIndexAt(at)).exec(header.mapToGlobal(at))

    def menu_for(self, item: QTreeWidgetItem | None, column: int) -> QMenu:
        """What a right-click offers. Over the Plot Y2 column it plots on the
        right axis, anywhere else on the left; over a message, that message's
        signals have entries of their own."""
        axis = RIGHT if column == RIGHT else PLOT
        name = "Y2" if axis == RIGHT else "Y1"
        group = None if item is None else (item.parent() or item)
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        if group is not None:
            title = group.text(0)
            menu.addAction(f"Plot all of {title} on {name}", lambda: self.plot_all(axis, group))
            menu.addAction(f"Unplot all of {title}", lambda: self.unplot_all(group))
            menu.addSeparator()
        every = menu.addAction(f"Plot all on {name}", lambda: self.plot_all(axis))
        every.setToolTip("Every signal listed: with a filter typed, only the ones it shows.")
        menu.addAction("Unplot all", self.unplot_all)
        menu.addSeparator()
        columns = menu.addMenu("Columns")
        columns.setToolTipsVisible(True)
        for column_name, column in OPTIONAL.items():
            action = columns.addAction(column_name)
            action.setCheckable(True)
            action.setChecked(not self.tree.isColumnHidden(column))
            action.setToolTip(COLUMN_TIPS[column])
            action.toggled.connect(lambda on, n=column_name: self._toggle_column(n, on))
        below = menu.addAction(BELOW_TEXT)
        below.setCheckable(True)
        below.setChecked(self.below)
        below.setToolTip(BELOW_TIP)
        below.toggled.connect(self.below_wanted.emit)
        return menu

    def _signals(self, group: QTreeWidgetItem | None, shown_only: bool) -> list[QTreeWidgetItem]:
        groups = [group] if group is not None else list(self._groups.values())
        return [
            g.child(i)
            for g in groups
            for i in range(g.childCount())
            if not (shown_only and g.child(i).isHidden())
        ]

    def plot_all(self, axis: int = PLOT, group: QTreeWidgetItem | None = None) -> None:
        """Plot every signal listed, or every one of a message's, on one axis.

        Listed, so a filter narrows it: "plot all" with *speed* typed plots
        the speeds, which is usually what was meant.
        """
        for item in self._signals(group, shown_only=True):
            if item.checkState(axis) != Qt.Checked:
                item.setCheckState(axis, Qt.Checked)  # itemChanged plots or moves it

    @Slot()
    def unplot_all(self, group: QTreeWidgetItem | None = None) -> None:
        """Take every signal off the plot, or every one of a message's."""
        for item in self._signals(group, shown_only=False):
            # Each emits plot_toggled through itemChanged.
            if item.checkState(RIGHT) == Qt.Checked:
                item.setCheckState(RIGHT, Qt.Unchecked)
            elif item.checkState(PLOT) == Qt.Checked:
                item.setCheckState(PLOT, Qt.Unchecked)
        if group is None:
            self.all_unplotted.emit()

    def _apply_search(self, text: str) -> None:
        needle = text.lower()
        for group in self._groups.values():
            any_visible = False
            for i in range(group.childCount()):
                child = group.child(i)
                show = needle in child.text(0).lower() or needle in group.text(0).lower()
                child.setHidden(not show)
                any_visible |= show
            group.setHidden(not any_visible)
