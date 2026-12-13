# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Tooltips from the keyboard: Ctrl+F1 shows the one of what has the focus.

A tooltip needs a mouse held still over something. Much of what pycangui
explains is in them, and somebody working from the keyboard had no way to it.
(A screen reader has one: Qt gives it a control's tooltip as its description.)

Every window gets the shortcut as it is first used, which covers dialogs and
panes out of the main window as well. An open menu takes the keys for itself,
so a menu listens for them on its own.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QMenu,
    QTabBar,
    QToolTip,
    QWidget,
)

KEYS = "Ctrl+F1"
TEXT = "Explain this control"
TIP = (
    "Shows the explanation of whatever has the keyboard focus, as holding the mouse\n"
    f"over it does. {KEYS} does it anywhere, in a dialog or an open menu as well;\n"
    "pressed again, or on moving to something else, it goes away."
)
#: Until the focus moves, however long somebody takes to read it.
SHOWN_MS = 600_000
_NAME = "explain_shortcut"


def explanation(widget: QWidget | None) -> tuple[str, QWidget | None, QRect]:
    """The tooltip for a widget with the focus, and where what it explains is.

    The part picked out in it first -- a cell, a tab, a drop-down's choice --
    then its own, then that of whatever it is inside.
    """
    while widget is not None:
        area, text = widget.rect(), widget.toolTip()
        if isinstance(widget, QAbstractItemView) and (cell := widget.currentIndex()).isValid():
            if own := str(cell.data(Qt.ToolTipRole) or ""):
                return own, widget.viewport(), widget.visualRect(cell)
        elif isinstance(widget, QTabBar) and (own := widget.tabToolTip(widget.currentIndex())):
            return own, widget, widget.tabRect(widget.currentIndex())
        elif isinstance(widget, QComboBox):
            choice = str(widget.currentData(Qt.ToolTipRole) or "")
            text = "\n\n".join(part for part in (text, choice) if part)
        if text:
            return text, widget, area
        widget = None if widget.isWindow() else widget.parentWidget()
    return "", None, QRect()


def _show(text: str, over: QWidget, area: QRect) -> None:
    if not text or (QToolTip.isVisible() and QToolTip.text() == text):
        QToolTip.hideText()
        return
    below = over.mapToGlobal(QPoint(area.left(), area.bottom()))
    QToolTip.showText(below, text, over, QRect(), SHOWN_MS)


def explain() -> str:
    """Show the tooltip of what has the focus, or put it away. What it says."""
    text, over, area = explanation(QApplication.focusWidget())
    if over is not None:
        _show(text, over, area)
    return text


class _MenuKeys(QObject):
    """The same keys in an open menu, for the entry picked out in it."""

    def eventFilter(self, menu: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.KeyPress
            and event.key() == Qt.Key_F1
            and event.modifiers() & Qt.ControlModifier
            and isinstance(menu, QMenu)
        ):
            action = menu.activeAction()
            # An entry without a tooltip gives its own words, which say nothing new.
            if action is not None and action.toolTip() != action.iconText():
                _show(action.toolTip(), menu, menu.actionGeometry(action))
            return True
        return False


_menu_keys: _MenuKeys | None = None


def in_menu(menu: QMenu) -> None:
    """Have a menu show its entries' tooltips, to the mouse and to the keys."""
    global _menu_keys
    if _menu_keys is None:
        _menu_keys = _MenuKeys()
    menu.setToolTipsVisible(True)
    menu.installEventFilter(_menu_keys)


def _give_window(_old: QWidget | None, now: QWidget | None) -> None:
    window = now.window() if now is not None else None
    if window is None or window.findChild(QShortcut, _NAME, Qt.FindDirectChildrenOnly):
        return
    shortcut = QShortcut(QKeySequence(KEYS), window)
    shortcut.setObjectName(_NAME)
    shortcut.activated.connect(explain)


_followed: set[int] = set()


def follow(app: QApplication) -> None:
    """Give every window of the application the keys, as it is first used."""
    if id(app) not in _followed:
        _followed.add(id(app))
        app.focusChanged.connect(_give_window)
