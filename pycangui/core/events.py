# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Everything the application has to say, and how much it matters.

Every line that reaches the Event Log comes through here, with a level. That
one change buys two things.

The first is that a failure cannot be lost. The Event Log is a pane like any
other and can be closed, and until now closing it meant "throw away anything
you were going to tell me" -- press Add from DBC with no database loaded, or
tick Cyclic with no bus connected, and the button simply did nothing. A
warning or an error now opens the pane; a plain note does not, so closing it
still means what it should mean, which is "stop chattering at me".

The second is that the appearance of a line is decided in one place rather
than at sixty call sites, so giving warnings and errors their own colour later
is a change to the sink and nowhere else.

Levels are strings rather than an enum on purpose: they cross into hooks and
console scripts, where ``ctx.log(text, "warning")`` should work without
importing anything.
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, Signal

INFORMATION = "information"
WARNING = "warning"
ERROR = "error"
#: Something that was wrong is right again: a node's heartbeat came back, an
#: emergency was cleared. Not an escalation of anything -- it is the one
#: piece of news a log of failures otherwise never carries, and reading back
#: through red to find out whether a fault ever cleared is a poor way to
#: spend a morning.
GOOD = "good"

#: In the order they escalate, with GOOD off to the side. Anything
#: unrecognised is treated as information: a mistyped level in somebody's
#: hook must not be able to make the pane spring open, nor to silently
#: swallow the message.
LEVELS = (INFORMATION, GOOD, WARNING, ERROR)

#: The levels that mean something needs looking at.
PROBLEMS = (WARNING, ERROR)

#: The word a problem's line begins with in the Event Log. The pane colours
#: the line as well, but a colour is no use to somebody who cannot tell red
#: from amber, or who is having the log read aloud, or who has copied it
#: into a report: the word is what says it in all three.
PREFIXES = {WARNING: "Warning", ERROR: "Error"}


def with_level(message: str, level: str) -> str:
    """The message as the log shows it: a problem's begins with what it is.

    Not said twice. Plenty of messages were written to begin "Error ..." or
    "Warning: ..." by whoever raised them, a device's own text among them.
    """
    word = PREFIXES.get(level)
    if word is None or message.lstrip().lower().startswith(word.lower()):
        return message
    return f"{word}: {message}"


def with_time(line: str, at: datetime) -> str:
    """A line with the time of day it was written in front, to the second.

    To the second and no finer: a line is written a moment after it was
    said, by far less than a second, and the time is for reading a log back
    against a clock, not for timing anything -- the trace has the bus clock.
    """
    return f"{at:%H:%M:%S} {line}"


class EventLog(QObject):
    """The one way in. What listens is somebody else's business."""

    posted = Signal(str, str)  # message, level
    #: For a screen reader to say, and not for the log. See ``announce``.
    announced = Signal(str)

    def post(self, message: str, level: str = INFORMATION) -> None:
        # Emitted rather than called: messages arrive from worker threads --
        # UDS requests, the recorder, the exception hook -- and a Qt widget may
        # only be touched from the GUI thread. A queued signal is the crossing.
        self.posted.emit(str(message), level if level in LEVELS else INFORMATION)

    def announce(self, message: str) -> None:
        """Have a screen reader say that something somebody started has ended.

        Warnings, errors and good news are said as they are posted; this is
        for what is not one of those, or is shown somewhere else than the log.
        """
        self.announced.emit(str(message))

    def information(self, message: str) -> None:
        """Something happened. Worth recording, not worth interrupting for."""
        self.post(message, INFORMATION)

    def warning(self, message: str) -> None:
        """What you asked for did not happen, or did not happen as asked."""
        self.post(message, WARNING)

    def error(self, message: str) -> None:
        """Something went wrong that nobody asked for."""
        self.post(message, ERROR)

    def good(self, message: str) -> None:
        """Something that was wrong is right again."""
        self.post(message, GOOD)
