# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""What every dialog of pycangui's own is made from.

It opens tall enough for what is in it, with the keyboard on the first thing
in it, and Tab takes its buttons in the order they are on screen. Qt does none
of these by itself: text that wraps is measured too short at a large size and
the boxes under it are squashed; buttons made before the form above them are
met first; and a row of buttons is laid out by the platform's custom while Tab
keeps to the order they were made in.
"""

from __future__ import annotations

import itertools

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFrame, QScrollArea, QWidget


class Contents(QScrollArea):
    """What is in a dialog that can be taller than the screen: it scrolls then, and
    the dialog's own buttons, outside it, stay in sight."""

    def __init__(self, inside: QWidget) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setFocusPolicy(Qt.NoFocus)  # Tab goes to what is in it, and scrolls to that
        self.setWidget(inside)

    def minimumSizeHint(self) -> QSize:
        """Never narrower than what is in it, so that it only ever scrolls up and down."""
        least = super().minimumSizeHint()
        bar = self.verticalScrollBar().sizeHint().width()
        return QSize(self.widget().minimumSizeHint().width() + bar, least.height())

    def short_of(self) -> int:
        """How much taller it would have to be to show everything."""
        inside, shown = self.widget().layout(), self.viewport()
        if inside.hasHeightForWidth():
            return inside.totalHeightForWidth(shown.width()) - shown.height()
        return inside.totalSizeHint().height() - shown.height()


class Dialog(QDialog):
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if event.spontaneous() or self.layout() is None:
            return  # back from being minimised
        self._make_room()
        boxes = self.findChildren(QDialogButtonBox)
        for box in boxes:
            across = sorted(box.buttons(), key=lambda button: button.x())
            for before, after in itertools.pairwise(across):
                QWidget.setTabOrder(before, after)
        if self.focusWidget() is None and (first := self._first(boxes)) is not None:
            first.setFocus(Qt.TabFocusReason)

    def _make_room(self) -> None:
        """As tall and as wide as its contents need, and no more than the screen."""
        layout = self.layout()
        layout.activate()
        width = max(self.width(), layout.totalMinimumSize().width())
        height = layout.totalMinimumSize().height()
        if layout.hasHeightForWidth():
            # What it asks for rather than the least it says it can do with,
            # which for a form inside a frame is less than the form needs.
            height = layout.totalHeightForWidth(width)
        room = self._screen()
        wanted = (min(width, room.width()), min(max(self.height(), height), room.height()))
        if wanted != (self.width(), self.height()):
            self.resize(*wanted)
            layout.activate()  # placed now, as the buttons' order is read from where they are

        # What scrolls asks for little, so it is given what it is short of.
        for contents in self.findChildren(Contents):
            if (short := contents.short_of()) > 0:
                self.resize(self.width(), min(self.height() + short, room.height()))
                layout.activate()

    def _screen(self) -> QRect:
        return self.screen().availableGeometry()

    def _first(self, boxes: list[QDialogButtonBox]) -> QWidget | None:
        """The first thing Tab stops at that is not one of the dialog's own buttons."""
        at = self.nextInFocusChain()
        while at is not None and at is not self:
            if (
                at.focusPolicy() & Qt.TabFocus
                and at.isVisibleTo(self)
                and at.isEnabledTo(self)
                and not any(box.isAncestorOf(at) for box in boxes)
            ):
                return at
            at = at.nextInFocusChain()
        return None
