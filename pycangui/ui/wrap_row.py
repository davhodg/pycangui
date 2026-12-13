# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A row of controls that goes on to another line when there is no room for it.

A row in a QHBoxLayout makes its pane as wide as the row. At twice the text
size that was wider than many screens, and everything past the edge was only
to be had by scrolling sideways. Where the row fits it looks as a QHBoxLayout
would draw it, with what comes after the stretch at the right.

A widget rather than a layout whose height depends on its width: splitters and
scroll areas do not pass that on reliably, and every one of them respects a
minimum height.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QSize
from PySide6.QtWidgets import QSizePolicy, QStyle, QWidget


class WrapRow(QWidget):
    def __init__(self, *widgets: QWidget) -> None:
        super().__init__()
        #: Widgets in order; a number is extra room, and None is where what is
        #: left over goes while it all fits on one line.
        self._parts: list[QWidget | int | None] = []
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        for widget in widgets:
            self.addWidget(widget)

    def addWidget(self, widget: QWidget) -> None:
        widget.setParent(self)
        self._parts.append(widget)
        self._arrange()

    def addSpacing(self, pixels: int) -> None:
        self._parts.append(pixels)

    def addStretch(self) -> None:
        self._parts.append(None)

    # --- working it out -----------------------------------------------------------
    def _gap(self) -> int:
        gap = self.style().pixelMetric(QStyle.PM_LayoutHorizontalSpacing, None, self)
        return gap if gap >= 0 else 6

    @staticmethod
    def _size(widget: QWidget) -> QSize:
        wanted = widget.sizeHint().expandedTo(widget.minimumSizeHint())
        return wanted.expandedTo(widget.minimumSize()).boundedTo(widget.maximumSize())

    def _shown(self) -> list[QWidget]:
        return [p for p in self._parts if isinstance(p, QWidget) and not p.isHidden()]

    def _one_line(self) -> int:
        shown = self._shown()
        extra = sum(p for p in self._parts if isinstance(p, int))
        gaps = self._gap() * max(0, len(shown) - 1)
        return sum(self._size(w).width() for w in shown) + extra + gaps

    def _lines(self, width: int) -> list[list[tuple[int, QWidget]]]:
        """Each line's widgets, with how far from the left each is."""
        gap, spare = self._gap(), width - self._one_line()
        lines: list[list[tuple[int, QWidget]]] = [[]]
        x = 0
        for part in self._parts:
            if part is None:
                x += max(0, spare)
            elif isinstance(part, int):
                x += part if lines[-1] else 0  # none at the start of a line
            elif not part.isHidden():
                wide = self._size(part).width()
                if lines[-1] and x + wide > width and spare < 0:
                    lines.append([])
                    x = 0
                lines[-1].append((x, part))
                x += wide + gap
        return lines

    def _arrange(self) -> None:
        width, gap, y = self.width(), self._gap(), 0
        for line in self._lines(width):
            tall = max((self._size(w).height() for _x, w in line), default=0)
            for x, widget in line:
                size = self._size(widget)
                wide = min(size.width(), max(width, widget.minimumSizeHint().width()))
                place = QRect(x, y + (tall - size.height()) // 2, wide, size.height())
                widget.setGeometry(
                    self.style().visualRect(self.layoutDirection(), self.rect(), place)
                )
            y += tall + gap
        if self.minimumHeight() != (tall := max(0, y - gap)):
            self.setMinimumHeight(tall)
            self.updateGeometry()

    # --- what Qt asks ---------------------------------------------------------------
    def sizeHint(self) -> QSize:
        return QSize(self._one_line(), self.minimumHeight())

    def minimumSizeHint(self) -> QSize:
        widest = max((self._size(w).width() for w in self._shown()), default=0)
        return QSize(widest, self.minimumHeight())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange()

    def event(self, event: QEvent) -> bool:
        # A child whose words or font changed, or that was shown or hidden.
        if event.type() in (QEvent.LayoutRequest, QEvent.StyleChange, QEvent.FontChange):
            self._arrange()
            self.updateGeometry()
        return super().event(event)
