# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A button in two parts: what is done every time, and what is chosen once.

Pressing it does the thing. The small arrow beside it opens a menu of what
goes with the thing and is rarely wanted -- the file a key comes from, beside
the button that unlocks. Two buttons for that pair spent a row's width on the
one nobody presses twice; one menu for both cost a click on the one pressed
all the time.

From the keyboard, Space presses it, and Alt+Down or F4 opens the menu, as
they open the list of a drop-down.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeyEvent
from PySide6.QtWidgets import QMenu, QPushButton, QToolButton

from pycangui.ui import explain


class MenuToolButton(QToolButton):
    """A tool button with an arrow that Alt+Down or F4 opens, as well as the mouse."""

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Qt gives the arrow no key of its own, which left the menu to the mouse.
        alt = event.modifiers() & Qt.AltModifier
        if self.menu() is not None and (
            (event.key() == Qt.Key_F4 and not alt)
            or (alt and event.key() in (Qt.Key_Down, Qt.Key_Up))
        ):
            self.showMenu()
            return
        super().keyPressEvent(event)


class SplitButton(MenuToolButton):
    """Pressed, it calls ``pressed``; its arrow opens the menu ``add`` fills."""

    def __init__(self, text: str, tip: str, pressed: Callable[[], None]) -> None:
        super().__init__()
        self.setText(text)
        self.setToolTip(tip)
        self.setPopupMode(QToolButton.MenuButtonPopup)
        # A tool button shows an icon alone once it has one; the word stays.
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.clicked.connect(lambda _checked=False: pressed())
        menu = QMenu(self)
        explain.in_menu(menu)
        self.setMenu(menu)
        # As tall as an ordinary button, which it sits in a row with: a tool
        # button is drawn shorter.
        self.setMinimumHeight(QPushButton(text).sizeHint().height())

    def add(self, text: str, tip: str, chosen: Callable[[], None]) -> QAction:
        action = self.menu().addAction(text)
        action.setToolTip(tip)
        action.triggered.connect(lambda _checked=False: chosen())
        return action
