# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A line round whatever has the keyboard, where the style draws nothing.

Qt's styles mark a button or an entry box that has the focus. A list does it
by its current row, so an empty one shows nothing; Fusion marks no text that
cannot be typed in; and Windows 11 marks no row of tabs. Tab then seemed to go
nowhere for a press or two.

Only once the keyboard has been used to move about in that window, which is
the rule Qt has for its own.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QPlainTextEdit,
    QScrollArea,
    QTabBar,
    QTextEdit,
    QWidget,
)
from shiboken6 import isValid

MARKED = (QAbstractItemView, QPlainTextEdit, QTextEdit, QTabBar, QScrollArea)
THICK = 2


class FocusRing(QWidget):
    """Over its parent, out of the way of the mouse, and as large as it is."""

    def __init__(self, around: QWidget) -> None:
        super().__init__(around)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.setGeometry(around.rect())
        around.installEventFilter(self)
        self.show()
        self.raise_()

    def eventFilter(self, around: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Resize:
            self.setGeometry(around.rect())
        return False

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        pen = QPen(self.palette().color(QPalette.Highlight), THICK)
        pen.setJoinStyle(Qt.MiterJoin)
        painter.setPen(pen)
        half = THICK // 2
        painter.drawRect(self.rect().adjusted(half, half, -half, -half))


_ring: FocusRing | None = None


def _move(_old: QWidget | None, now: QWidget | None) -> None:
    global _ring
    if _ring is not None and isValid(_ring):
        if now is _ring.parentWidget():
            return
        _ring.hide()
        _ring.deleteLater()
    _ring = None
    if (
        isinstance(now, MARKED)
        and now.window().testAttribute(Qt.WA_KeyboardFocusChange)
        and now.window().windowType() != Qt.Popup  # a drop-down's list
    ):
        _ring = FocusRing(now)


_followed: set[int] = set()


def follow(app: QApplication) -> None:
    if id(app) not in _followed:
        _followed.add(id(app))
        app.focusChanged.connect(_move)
