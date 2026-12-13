# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A curve, a map, a cuboid or an axis of points, as a table: its axes along
the top and down the side, its values in between. A cuboid is shown a map at
a time, for the Z point chosen above the table.

Every cell is one value with a name of its own -- ``IgnitionMap[2][3]``,
``IgnitionMap:x[2]``, ``SpeedAxis[2]`` -- read, written and plotted the same
way as one value of an array. A map's values are named ``[x][y]`` whichever
way round they are stored. The cells of a fixed axis are worked out from the
file and are not in the slave at all, so they cannot be typed into.

Below the table, the same values as a graph: a curve against its axis, a map
as a line for each point of its Y axis, an axis of points in order. It is
drawn again as values arrive, from what the cells hold.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pycangui.ui import fonts, icons, plot_colours, plot_marks
from pycangui.ui.dialog import Dialog
from pycangui.xcp.a2l import AXIS_PTS, CUBOID, INDEX_AXES, MAP, Axis, Parameter
from pycangui.xcp.manager import XcpManager

ROLE_NAME = Qt.UserRole
#: How long after the last value arrives the columns are fitted to them.
FIT_AFTER_MS = 50
NOT_READ_YET = (
    "The number of points is kept in the slave, so the table is laid out when it\n"
    "has been read. Press Read."
)


def _with_unit(text: str, unit: str) -> str:
    return f"{text} ({unit})" if unit and unit != "raw" else text


def _axis_name(axis: Axis) -> str:
    """What an axis is of, with its unit; by its letter where the file names nothing."""
    what = axis.input if axis.input != "NO_INPUT_QUANTITY" else f"the {axis.letter} axis"
    if axis.attribute in INDEX_AXES:
        # Places along the table, not values of the input: say what turns
        # the input into them, rather than let them pass for the input.
        return f"{what}, place by {axis.normalised_by}"
    return _with_unit(what, axis.unit)


class TableWindow(Dialog):
    """One curve, map, cuboid or AXIS_PTS, in a window of its own beside the pane."""

    def __init__(
        self,
        manager: XcpManager,
        name: str,
        meant: Callable[[str, str], bool],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self.name = name
        #: Asked before a value outside the A2L's limits is written.
        self._meant = meant
        self.setWindowTitle(name)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.table = QTableWidget()
        self.table.setTabKeyNavigation(False)  # Tab leaves it; the arrows move in it
        self.table.setAccessibleName(name)
        self.table.setFont(fonts.mono())
        self.table.itemChanged.connect(self._on_changed)
        self.about = QLabel()
        self.about.setWordWrap(True)
        read = icons.beside(QPushButton("Read"), icons.READ)
        read.setToolTip("Read the axes and the values from the slave again.")
        read.clicked.connect(lambda: self.manager.read(self.name))
        #: A cuboid's Z point, whose map the table shows; hidden for the rest.
        self.z_choice = QComboBox()
        self.z_choice.setAccessibleName("Z point")
        self.z_choice.setToolTip("The Z point whose map the table and the graph show.")
        self.z_choice.currentIndexChanged.connect(self._on_z)
        self.z_choice.hide()
        #: Which Z point, kept while the table is laid out again.
        self._z = 0
        #: The Z axis's point names, for the choice's labels as they are read.
        self._z_names: list[str] = []
        row = QHBoxLayout()
        row.addWidget(self.about, 1)
        row.addWidget(self.z_choice)
        row.addWidget(read)
        self.graph = pg.PlotWidget()
        self.graph.showGrid(x=True, y=True, alpha=0.3)
        self.graph.addLegend(offset=(-10, 10))
        #: The graph's lines, in the order of the Y axis for a map.
        self.lines: list[pg.PlotDataItem] = []
        #: What the graph is drawn from: each X point, a value's name or a fixed
        #: number; and each line's label and its values' names.
        self._xs: list[str | float] = []
        self._series: list[tuple[str | float, list[str]]] = []
        #: What a map's lines are for each point of: its Y axis's quantity.
        self._y_name = "Y"
        self.split = split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.graph)
        split.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(split, 1)
        #: Each value's cell, by the value's name.
        self._cells: dict[str, QTableWidgetItem] = {}
        #: What each value last read as, to put back when a write is not gone through with.
        self._last: dict[str, str] = {}
        #: And as a number, for the graph.
        self._numbers: dict[str, float] = {}
        #: The names of the parameters whose reshaping changes this table.
        self._sources: set[str] = {name}
        self._updating = False
        # The columns fit what is in them once the values are in, a moment
        # after the last arrives rather than once for each of a hundred.
        self._fit = QTimer(self, singleShot=True, interval=FIT_AFTER_MS)
        self._fit.timeout.connect(self.table.resizeColumnsToContents)
        self._fit.timeout.connect(self.draw)
        # The same colours as Signals and Plot, chosen from its View button.
        plot_colours.Follower(self, self.draw)
        manager.value.connect(self._on_value)
        manager.reshaped.connect(self._on_reshaped)
        self.build()
        self.resize(640, 520)

    # --- laying it out ------------------------------------------------------------------
    def build(self) -> None:
        """Lay the table out from the parameter as it now is."""
        self._updating = True
        self.table.clear()
        self._cells.clear()
        self._xs, self._series = [], []
        a2l = self.manager.a2l
        table = a2l.find(self.name) if a2l is not None else None
        if table is None or not table.sizes:
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            self.about.setText(table.unreadable if table and table.unreadable else NOT_READ_YET)
            self._updating = False
            self.draw()
            return
        self._sources = {self.name} | {a.points for a in table.axes if a.points}
        # Which value is which is in the axes, not in a count from 1.
        self.table.horizontalHeader().hide()
        self.table.verticalHeader().show()
        self.z_choice.setVisible(table.shape == CUBOID)
        if table.shape == AXIS_PTS:
            self._axis_points(table)
        elif table.shape == CUBOID:
            self._cuboid(table)
        elif table.shape == MAP:
            self._map(table)
        else:
            self._curve(table)
        self.table.resizeColumnsToContents()
        self._updating = False
        self._fit_table()
        self.draw()

    def _fit_table(self) -> None:
        """The table as tall as its rows, up to half the window: the graph the rest."""
        frame = 2 * self.table.frameWidth()
        header = self.table.horizontalScrollBar().sizeHint().height()
        wanted = self.table.verticalHeader().length() + frame + header
        total = max(sum(self.split.sizes()), self.height())
        self.split.setSizes([min(wanted, total // 2), max(total - wanted, total // 2)])

    def _axis_points(self, table: Parameter) -> None:
        count = table.sizes[0]
        self.table.setRowCount(1)
        self.table.setColumnCount(count)
        self.table.setVerticalHeaderLabels([_with_unit(table.name, table.unit)])
        for i in range(count):
            self.table.setItem(0, i, self._value(f"{table.name}[{i}]"))
        self.about.setText(f"{count} axis points, shared by the curves and maps that name them.")
        self._xs = [float(i) for i in range(count)]
        self._series = [(table.name, [f"{table.name}[{i}]" for i in range(count)])]
        self._label_graph("point", _with_unit(table.name, table.unit))

    def _curve(self, table: Parameter) -> None:
        x = table.axes[0]
        count = table.sizes[0]
        self.table.setRowCount(2)
        self.table.setColumnCount(count)
        self.table.setVerticalHeaderLabels([self._axis_label(x), _with_unit("value", table.unit)])
        for i in range(count):
            self.table.setItem(0, i, self._axis_cell(x, i))
            self.table.setItem(1, i, self._value(f"{table.name}[{i}]"))
        self.about.setText(f"{count} points against {_axis_name(x)}.")
        self._xs = [self._axis_point(x, i) for i in range(count)]
        self._series = [(table.name, [f"{table.name}[{i}]" for i in range(count)])]
        self._label_graph(_axis_name(x), _with_unit(table.name, table.unit))

    def _cuboid(self, table: Parameter) -> None:
        """The map at the Z point chosen: ``[x][y][z]``, with z the one chosen."""
        z = table.axes[2]
        count = table.sizes[2]
        self._z = min(self._z, count - 1)
        self._z_names = [self._axis_point(z, k) for k in range(count)]
        blocked = self.z_choice.blockSignals(True)
        self.z_choice.clear()
        self.z_choice.addItems([self._z_label(z, k) for k in range(count)])
        self.z_choice.setCurrentIndex(self._z)
        self.z_choice.blockSignals(blocked)
        self._map(table, f"[{self._z}]")
        self.about.setText(f"{self.about.text()} {count} maps, one for each {_axis_name(z)}.")

    def _z_label(self, z: Axis, k: int) -> str:
        point = self._axis_point(z, k)
        if isinstance(point, str):  # read from the slave: shown once it has been
            shown = self._last.get(point, "?")
        else:
            places = z.decimals
            shown = f"{point:.{places}f}" if places is not None else f"{point:g}"
        what = z.input if z.input != "NO_INPUT_QUANTITY" else "Z"
        return f"{what} = {shown}"

    def _on_z(self, index: int) -> None:
        if index >= 0 and index != self._z:
            self._z = index
            self.build()

    def _map(self, table: Parameter, z: str = "") -> None:
        """A map, or the map at one Z point of a cuboid: ``z`` is its ``[k]``."""
        x, y = table.axes[:2]
        across, down = table.sizes[:2]
        self.table.setRowCount(down + 1)
        self.table.setColumnCount(across + 1)
        corner = QTableWidgetItem(_with_unit("", table.unit))
        corner.setFlags(Qt.ItemIsEnabled)
        self.table.setItem(0, 0, corner)
        # The axes are the first row and column, so the headers say nothing.
        self.table.verticalHeader().hide()
        for i in range(across):
            self.table.setItem(0, i + 1, self._axis_cell(x, i))
        for j in range(down):
            self.table.setItem(j + 1, 0, self._axis_cell(y, j))
            for i in range(across):
                self.table.setItem(j + 1, i + 1, self._value(f"{table.name}[{i}][{j}]{z}"))
        self.about.setText(
            f"{across} by {down}: {_axis_name(x)} across the top, {_axis_name(y)} down the side."
        )
        # A line for each point of the Y axis, against the X axis.
        self._xs = [self._axis_point(x, i) for i in range(across)]
        self._series = [
            (self._axis_point(y, j), [f"{table.name}[{i}][{j}]{z}" for i in range(across)])
            for j in range(down)
        ]
        self._label_graph(_axis_name(x), _with_unit(table.name, table.unit))
        self._y_name = y.input if y.input != "NO_INPUT_QUANTITY" else "Y"

    # --- the graph ----------------------------------------------------------------------
    @staticmethod
    def _axis_point(axis: Axis, index: int) -> str | float:
        """An axis point for the graph: the name of the value it is read as,
        or a fixed axis's number."""
        if axis.points:
            return f"{axis.points}[{index}]"
        raw = axis.fixed[index]
        return axis.conversion.to_phys(raw) if axis.conversion else raw

    def _label_graph(self, bottom: str, left: str) -> None:
        self.graph.setLabel("bottom", bottom)
        self.graph.setLabel("left", left)

    def _number(self, point: str | float) -> float:
        if isinstance(point, str):
            return self._numbers.get(point, math.nan)
        return float(point)

    def draw(self) -> None:
        """The graph from the values as they now are; a point not read yet is a gap."""
        scheme = plot_colours.scheme_for(self)
        plot_colours.paint(self.graph, scheme)
        item = self.graph.getPlotItem()
        for line in self.lines:
            item.removeItem(line)
        self.lines = []
        xs = [self._number(x) for x in self._xs]
        several = len(self._series) > 1
        for index, (label, names) in enumerate(self._series):
            colour = scheme.curve(index)
            if several:
                at = self._number(label)
                shown = f"{at:g}" if math.isfinite(at) else "?"
                label = f"{self._y_name} = {shown}"
            ys = [self._numbers.get(name, math.nan) for name in names]
            pairs = [(a, b) for a, b in zip(xs, ys, strict=False) if math.isfinite(a + b)]
            # Nothing read yet is nothing drawn, rather than a line of gaps.
            line = self.graph.plot(
                xs if pairs else [],
                ys if pairs else [],
                pen=pg.mkPen(colour, width=2),
                symbol=plot_marks.shape(index),
                symbolSize=8 if several else 6,
                symbolPen=colour,
                symbolBrush=colour,
                connect="finite",
                # A legend only where there is more than one line to tell apart.
                name=label if several else None,
            )
            self.lines.append(line)

    @staticmethod
    def _axis_label(axis: Axis) -> str:
        return f"{axis.letter}: {_axis_name(axis)}"

    def _axis_cell(self, axis: Axis, index: int) -> QTableWidgetItem:
        if axis.points:
            item = self._value(f"{axis.points}[{index}]")
        else:
            # A fixed axis: worked out from the file, not kept in the slave.
            raw = axis.fixed[index]
            phys = axis.conversion.to_phys(raw) if axis.conversion else raw
            places = axis.decimals
            item = QTableWidgetItem(f"{phys:.{places}f}" if places is not None else f"{phys:g}")
            item.setFlags(Qt.ItemIsEnabled)
            item.setToolTip(
                f"A place along the table: {axis.normalised_by} turns the input into one."
                if axis.attribute in INDEX_AXES
                else "A fixed axis: the A2L gives these points, and the slave keeps none."
            )
        item.setBackground(self.palette().alternateBase())
        return item

    def _value(self, name: str) -> QTableWidgetItem:
        item = QTableWidgetItem(self._last.get(name, ""))
        item.setData(ROLE_NAME, name)
        found = self.manager.a2l.find(name)
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if found is not None and found.writable:
            flags |= Qt.ItemIsEditable
        item.setFlags(flags)
        item.setToolTip(name)
        self._cells[name] = item
        return item

    # --- what the slave says, and what is typed -------------------------------------------
    @Slot(str, float)
    def _on_value(self, name: str, value: float) -> None:
        shown = self.manager.shown(name, value)
        self._last[name] = shown
        self._numbers[name] = value
        if (item := self._cells.get(name)) is not None:
            was, self._updating = self._updating, True
            item.setText(shown)
            self._updating = was
            self._fit.start()
        elif name in self._xs:
            self._fit.start()  # a shared axis's point, which this graph is drawn against
        if name in self._z_names:  # a cuboid's Z point: its label in the choice
            table = self.manager.a2l.find(self.name)
            if table is not None and table.shape == CUBOID and table.axes:
                k = self._z_names.index(name)
                self.z_choice.setItemText(k, self._z_label(table.axes[2], k))

    @Slot(str)
    def _on_reshaped(self, name: str) -> None:
        if name in self._sources:
            self.build()

    def _on_changed(self, item: QTableWidgetItem) -> None:
        if self._updating:
            return
        name = item.data(ROLE_NAME)
        if not name:
            return
        if not self._meant(name, item.text()):
            self._updating = True
            item.setText(self._last.get(name, ""))  # as it was: nothing was written
            self._updating = False
            return
        self.manager.write(name, item.text(), beyond_limits=True)
