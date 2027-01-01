# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Tooltips from the keyboard: Ctrl+F1 shows the one of what has the focus,
and Ctrl+Shift+F1 those of the greyed controls near it, which cannot have it.

A tooltip needs a mouse held still over something. Much of what pycangui
explains is in them, and somebody working from the keyboard had no way to it.
(A screen reader has one: Qt gives it a control's tooltip as its description.)

Every window gets the shortcut as it is first used, which covers dialogs and
panes out of the main window as well. An open menu takes the keys for itself,
so a menu listens for them on its own.
"""

from __future__ import annotations

import sys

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
GREYED_KEYS = "Ctrl+Shift+F1"
GREYED_TEXT = "Explain what is greyed"
GREYED_TIP = (
    "Lists the greyed controls nearest to whatever has the keyboard focus, with the\n"
    "explanation of each. The keyboard skips a greyed control, so this is how to ask\n"
    f"about one. {GREYED_KEYS} does it anywhere."
)
NOTHING_GREYED = f"No buttons or boxes are greyed out here. {GREYED_KEYS} closes this."
#: Over the list, for somebody who pressed the keys by accident as well: what
#: the list is of, and how to be rid of it.
GREYED_TITLE = (
    f"Buttons and boxes that are greyed out here, and what each does. {GREYED_KEYS} closes this."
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


def _name(widget: QWidget) -> str:
    """What a control is called: its name for a screen reader, or the words on it."""
    said = widget.accessibleName() or str(widget.property("text") or "")
    return said.replace("&", "").strip()


def greyed(widget: QWidget | None) -> tuple[str, QWidget | None]:
    """The greyed controls nearest to a widget, with each one's tooltip, and
    what they are in: the smallest thing round the widget with any in it."""
    while widget is not None:
        found = [
            f"{name}: {each.toolTip()}"
            for each in widget.findChildren(QWidget)
            if not each.isEnabled()
            and each.toolTip()
            and each.isVisibleTo(widget)
            and (name := _name(each))
        ]
        if found:
            return "\n\n".join([GREYED_TITLE, *found]), widget
        if widget.isWindow():
            return NOTHING_GREYED, widget
        widget = widget.parentWidget()
    return "", None


class _KeyLetGo(QObject):
    """Keeps a tooltip up when the key that asked for it is let go.

    On macOS Qt takes a tooltip away at any key but a modifier, pressed or let
    go, so it would last as long as F1 is held down.
    """

    def eventFilter(self, _watched: QObject, event: QEvent) -> bool:
        let_go = event.type() == QEvent.KeyRelease and event.key() == Qt.Key_F1
        if let_go or not QToolTip.isVisible():
            QApplication.instance().removeEventFilter(self)
        return let_go


_key_let_go: _KeyLetGo | None = None


def _outlast_the_key() -> None:
    global _key_let_go
    if _key_let_go is None:
        _key_let_go = _KeyLetGo()
    # Installed again each time: the last one in is asked first, and has to be
    # asked before the tooltip, which puts its own in as it is made.
    QApplication.instance().installEventFilter(_key_let_go)


def _show(text: str, over: QWidget, area: QRect) -> None:
    if not text or (QToolTip.isVisible() and QToolTip.text() == text):
        QToolTip.hideText()
        return
    below = over.mapToGlobal(QPoint(area.left(), area.bottom()))
    QToolTip.showText(below, text, over, QRect(), SHOWN_MS)
    if sys.platform == "darwin":
        _outlast_the_key()


def explain() -> str:
    """Show the tooltip of what has the focus, or put it away. What it says."""
    text, over, area = explanation(QApplication.focusWidget())
    if over is not None:
        _show(text, over, area)
    return text


def explain_greyed() -> str:
    """Show what is greyed near the focus and why, or put it away. What it says."""
    focus = QApplication.focusWidget()
    text, _where = greyed(focus)
    if focus is not None:
        _show(text, focus, focus.rect())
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
    for keys, does in ((KEYS, explain), (GREYED_KEYS, explain_greyed)):
        shortcut = QShortcut(QKeySequence(keys), window)
        shortcut.setObjectName(_NAME)
        shortcut.activated.connect(does)


_followed: set[int] = set()


def follow(app: QApplication) -> None:
    """Give every window of the application the keys, as it is first used."""
    if id(app) not in _followed:
        _followed.add(id(app))
        app.focusChanged.connect(_give_window)
