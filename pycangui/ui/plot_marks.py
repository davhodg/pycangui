# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A shape on each curve of a plot, for telling them apart by more than colour.

Shapes rather than dashed lines: in a trace of a bus a gap in a line reads as
frames that did not come, and on a signal that moves about the pattern of a
dash is lost altogether.

A few to a curve, at round places in time, so they travel with the samples as
the plot scrolls instead of sliding along the curve. Each curve's are offset
from the others', or two signals with the same value would cover each other's.
They are where the line is, not where the samples are: a sample every
millisecond would be a solid band of them.
"""

from __future__ import annotations

import math

import numpy as np
import pyqtgraph as pg
from pyqtgraph.graphicsItems.LegendItem import ItemSample
from pyqtgraph.graphicsItems.ScatterPlotItem import drawSymbol
from PySide6.QtCore import QSettings

from pycangui.ui import fonts, plot_colours

SETTING = "appearance/plot_marks"
TEXT = "Shapes on the curves"
TIP = (
    "Put a shape on each curve, and beside its name in the legend, so that curves\n"
    "can be told apart by more than their colour. For every plot, and kept for\n"
    "you on this computer."
)
#: pyqtgraph's names for them. One fewer than there are curve colours, so past
#: the last colour a curve has a colour used before with another shape.
SHAPES = ("o", "s", "t1", "d", "x", "star", "t")
#: At most this many to a curve across the plot, and never fewer than half.
ACROSS = 8
#: How far along to the next one each curve's are, as a share of the distance
#: between two. The golden ratio's, which spreads any number of curves out.
OFFSET = 0.382


def chosen(settings: QSettings | None = None) -> bool:
    return (settings or QSettings()).value(SETTING, False, type=bool)


def choose(on: bool, settings: QSettings | None = None) -> None:
    """Remember it, and have every plot follow."""
    (settings or QSettings()).setValue(SETTING, bool(on))
    plot_colours.changes().changed.emit()


def shape(index: int) -> str:
    return SHAPES[index % len(SHAPES)]


def size() -> int:
    """How large a shape is, in pixels: it grows with the text."""
    return max(8, fonts.text_height() // 2 + 2)


def places(low: float, high: float, index: int) -> np.ndarray:
    """The times between two where this curve has a shape."""
    if not (math.isfinite(low) and math.isfinite(high)) or high <= low:
        return np.empty(0)
    # A power of two, so a small change of zoom leaves them where they are.
    step = 2.0 ** math.ceil(math.log2((high - low) / ACROSS))
    offset = (index * OFFSET) % 1.0
    first, last = math.ceil(low / step - offset), math.floor(high / step - offset)
    return (np.arange(first, last + 1) + offset) * step


class Marks(pg.ScatterPlotItem):
    """The shapes on one curve. A part of it: moved, hidden and removed with it."""

    def __init__(self, curve: pg.PlotDataItem, index: int) -> None:
        super().__init__(pxMode=True)
        self.setParentItem(curve)
        self.index = index
        self._curve = curve

    def show_on(self, low: float, high: float, colour: str) -> None:
        """Put them on the curve as it now is, between these two times."""
        # What the curve was given, not what it draws: that is thinned out.
        xs, ys = self._curve.xData, self._curve.yData
        if xs is None or not len(xs):
            self.clear()
            return
        low, high = max(low, float(xs[0])), min(high, float(xs[-1]))
        at = places(low, high, self.index)
        if not len(at) and low <= high:
            at = np.array([(low + high) / 2])  # a short stretch still has one
        self.setData(
            at,
            np.interp(at, xs, ys) if len(at) else at,
            symbol=shape(self.index),
            size=size(),
            pen=pg.mkPen(colour, width=1.5),
            brush=pg.mkBrush(colour),
        )


class Sample(ItemSample):
    """A curve's line in the legend, with its shape on it if it has one."""

    def paint(self, painter, *args) -> None:
        super().paint(painter, *args)
        marks = next((c for c in self.item.childItems() if isinstance(c, Marks)), None)
        if marks is None or not self.item.isVisible():
            return
        pen = pg.mkPen(self.item.opts["pen"])
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.translate(10, 11)  # the middle of the line
        drawSymbol(painter, shape(marks.index), 10, pen, pg.mkBrush(pen.color()))
