# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Telling a screen reader what happened when nobody pressed anything.

A screen reader says what the focus is on. A channel going bus off, a transfer
ending twenty minutes after it was started, an answer arriving in a text box
somewhere else: all of it was on screen and none of it was said.

What is said is what somebody would look up for: problems, things right again,
and the end of something they started. Not every line of the Event Log, which
would talk over them. What comes close together is said together and only so
much of it, since twenty failures in a second are one piece of news.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent
from PySide6.QtWidgets import QApplication, QWidget

#: How long to wait for more, so a burst is one announcement.
GATHER_MS = 400
#: Of one burst, how many are said; the rest are counted.
AT_MOST = 3
#: And how much of each: a traceback or a block of bytes is for reading.
LONGEST = 200


def first_line(text: str) -> str:
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    return line if len(line) <= LONGEST else line[:LONGEST].rstrip() + "..."


class Announcer(QObject):
    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self._window = window
        self._waiting: list[str] = []
        self._urgent = False
        self._gather = QTimer(self, singleShot=True, interval=GATHER_MS, timeout=self._send)

    def say(self, text: str, urgent: bool = False) -> None:
        """Have it said, shortly. ``urgent`` breaks into what is being said."""
        if not self.is_heard():
            return
        line = first_line(text)
        if line and line not in self._waiting:
            self._waiting.append(line)
            self._urgent |= urgent
        if self._waiting and not self._gather.isActive():
            self._gather.start()

    @staticmethod
    def is_heard() -> bool:
        """Whether anything that reads the screen is running."""
        return QAccessible.isActive()

    def _send(self) -> None:
        said, more = self._waiting[:AT_MOST], len(self._waiting) - AT_MOST
        urgent, self._waiting, self._urgent = self._urgent, [], False
        if more > 0:
            said.append(f"And {more} more.")
        self._announce("\n".join(said), urgent)

    def _announce(self, text: str, urgent: bool) -> None:
        # From the window in use: a screen reader may not listen to one behind it.
        event = QAccessibleAnnouncementEvent(QApplication.activeWindow() or self._window, text)
        event.setPoliteness(
            QAccessible.AnnouncementPoliteness.Assertive
            if urgent
            else QAccessible.AnnouncementPoliteness.Polite
        )
        QAccessible.updateAccessibility(event)
