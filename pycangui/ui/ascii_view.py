# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Text that a device prints onto the bus.

Some devices use a CAN id as a console: ASCII in the data bytes of an ordinary
frame, a few characters at a time, printf fashion.

No protocol says which identifier that happens on. CANopen comes closest --
it has objects for a console, and they are PDO mappable -- but an object is
not an identifier, and nothing standard settles which one a device ends up
printing on. Devices that are not CANopen at all do the same thing on an
identifier of their own choosing.

Which is why the identifier here is yours to give. One pane reads one id.

It used to be one pane with a tab per id and a button to pop a tab out into a
window of its own -- the right shape when a dock could only ever be one of a
kind, and the wrong one now. Two streams side by side is the arrangement
people want, and tabs are precisely the thing that forbids it; the pop-out was
a second implementation of what every pane now gets for nothing. Drop one of
these onto another and Qt tabs them, so the old arrangement is still there --
as a choice rather than as the only option.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Signal, Slot
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from pycangui.core.bus import Frame
from pycangui.core.channels import Channels
from pycangui.core.context import Context
from pycangui.core.hooks import Hooks
from pycangui.ui import clear_menu, fonts, icons, messages

#: How many lines a stream keeps. A device printing steadily will run to
#: megabytes over an afternoon, and none of it is worth the memory.
MAX_LINES = 5000

#: The largest 11-bit identifier. Above it, a frame can only be 29-bit.
MAX_11_BIT = 0x7FF
#: How many hex digits a 29-bit id is written with, here and in the trace.
WIDE_DIGITS = 8

ID_TIP = (
    "The identifier the text arrives on, in hex. Whether it is 11-bit or\n"
    "29-bit is read off what you type: anything above 7FF can only be\n"
    "29-bit, and a small one written out in full -- 00000100 rather than\n"
    "100 -- says 29-bit too, which is the only case the number alone\n"
    "cannot settle."
)
ENABLE_TIP = (
    "Ask the device to start printing. How to ask is the maker's own\n"
    "business, so it lives in hooks/ascii_log.py::enable -- without one,\n"
    "this says so and sends nothing."
)
DISABLE_TIP = (
    "Ask the device to stop printing, through hooks/ascii_log.py::enable,\nas Send enable does."
)

SKIP_TIP = (
    "Bytes to ignore at the start of each frame. Devices often put a\n"
    "length or a sequence number there; a stream of dots at the start\n"
    "of every eight characters is what that looks like."
)
NOTHING_YET = (
    "No id yet. Type one above.\n\n"
    "There is no standard identifier for this, so it will be in the "
    "documentation for whatever you are listening to."
)


def decode(data: bytes, skip: int = 0) -> str:
    """The printable text in one frame's data.

    NUL bytes are dropped: a frame is a fixed length and the tail of it is
    padding far more often than it is data, so keeping them would put a run of
    holes at the end of every eight characters. Carriage return goes too, so
    that a device ending its lines with CRLF does not come out double spaced.
    Newline and tab are kept, because they are the layout the device intended.

    Everything else that is not printable becomes a dot rather than
    disappearing. A stream of dots is how you find out that the id is wrong,
    or that the first byte is a length and `skip` should be 1.
    """
    text = []
    for byte in data[skip:]:
        if byte in (0x00, 0x0D):
            continue
        if byte in (0x0A, 0x09) or 0x20 <= byte <= 0x7E:
            text.append(chr(byte))
        else:
            text.append(".")
    return "".join(text)


@dataclass
class Stream:
    """One id being read as text."""

    can_id: int = 0
    extended: bool = False
    name: str = ""
    skip: int = 0

    @property
    def chosen(self) -> bool:
        """Whether an id has been given. A pane opens without one."""
        return self.can_id > 0

    @property
    def title(self) -> str:
        number = f"{self.can_id:08X}" if self.extended else f"{self.can_id:03X}"
        return f"{number}  {self.name}" if self.name else number

    @property
    def pane_title(self) -> str:
        """What the dock is called, until somebody renames it."""
        return f"ASCII {self.title}" if self.chosen else "ASCII Log"

    def matches(self, frame: Frame) -> bool:
        return frame.can_id == self.can_id and frame.extended == self.extended and not frame.error

    def to_dict(self) -> dict:
        return {"id": self.can_id, "extended": self.extended, "name": self.name, "skip": self.skip}

    @classmethod
    def from_dict(cls, d: dict) -> Stream:
        try:
            return cls(
                can_id=int(d.get("id", 0)),
                extended=bool(d.get("extended", False)),
                name=str(d.get("name", "")),
                skip=int(d.get("skip", 0)),
            )
        except (TypeError, ValueError, AttributeError):
            return cls()  # a hand-edited settings.json


def _is_extended(typed: str, can_id: int) -> bool:
    """Whether what was typed means a 29-bit identifier.

    The tick box that used to ask this was a second answer to a question
    the identifier mostly settles: only a number of 0x7FF or less is
    ambiguous, and writing it out in eight digits says which is meant.
    """
    return can_id > MAX_11_BIT or len(typed) == WIDE_DIGITS


def _id_text(stream: Stream) -> str:
    """The id as it is typed back: eight digits for a 29-bit one."""
    if not stream.chosen:
        return ""
    return f"{stream.can_id:08X}" if stream.extended else f"{stream.can_id:X}"


class AsciiView(QWidget):
    """One identifier, read as text."""

    #: The id, the name or the skip changed. The window writes it down and
    #: renames the pane; this widget knows about neither.
    changed = Signal(object)

    def __init__(
        self,
        channels: Channels,
        ctx: Context,
        stream: Stream | None = None,
        hooks: Hooks | None = None,
    ) -> None:
        super().__init__()
        self.ctx = ctx
        self.hooks = hooks
        self.stream = stream or Stream()
        self._loading = False

        self.id_edit = QLineEdit()
        self.id_edit.setAccessibleName("Id in hex")
        self.id_edit.setFont(fonts.mono())
        self.id_edit.setFixedWidth(fonts.width_for(self.id_edit, "1FFFFFFF"))
        self.id_edit.setPlaceholderText("id (hex)")
        self.id_edit.setToolTip(ID_TIP)
        self.id_edit.editingFinished.connect(self._on_changed)
        # Two buttons that each send, rather than one that stays down. A
        # button held down claims to know the device is printing, and it
        # cannot: a device that has been reset has stopped, with the button
        # still saying otherwise, and the only way to ask again was to press
        # it twice.
        self.send_enable = icons.beside(QPushButton("Send enable"), icons.SEND)
        self.send_enable.setToolTip(ENABLE_TIP)
        self.send_enable.clicked.connect(lambda: self.send(True))
        self.send_disable = icons.beside(QPushButton("Send disable"), icons.SEND)
        self.send_disable.setToolTip(DISABLE_TIP)
        self.send_disable.clicked.connect(lambda: self.send(False))
        self.name_edit = QLineEdit()
        self.name_edit.setAccessibleName("Name")
        self.name_edit.setPlaceholderText("name (optional)")
        self.name_edit.setFixedWidth(fonts.width_for(self.name_edit, "name (optional) "))
        self.name_edit.editingFinished.connect(self._on_changed)
        self.skip = QSpinBox()
        self.skip.setAccessibleName("Bytes to skip")
        self.skip.setRange(0, 63)
        self.skip.setToolTip(SKIP_TIP)
        self.skip.valueChanged.connect(lambda _v: self._on_changed())

        clear = icons.beside(QPushButton("Clear"), icons.CLEAR)
        clear.setToolTip("Throw away the text so far. The id goes on being read.")
        clear.clicked.connect(lambda: self.text.clear())

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Id"))
        bar.addWidget(self.id_edit)
        bar.addWidget(self.name_edit)
        bar.addWidget(QLabel("Skip"))
        bar.addWidget(self.skip)
        bar.addStretch()
        bar.addWidget(self.send_enable)
        bar.addWidget(self.send_disable)
        bar.addWidget(clear)

        self.text = clear_menu.add(QPlainTextEdit(), ctx, "ASCII log")
        self.text.setAccessibleName("ASCII log")
        self.text.setReadOnly(True)
        self.text.setFont(fonts.mono())
        self.text.setMaximumBlockCount(MAX_LINES)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setPlaceholderText(NOTHING_YET)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.addLayout(bar)
        layout.addWidget(self.text, 1)

        self._show_stream()
        channels.frames.connect(self.on_frames)

    # --- the id it is reading ---------------------------------------------------------
    def _show_stream(self) -> None:
        self._loading = True
        self.id_edit.setText(_id_text(self.stream))
        self.name_edit.setText(self.stream.name)
        self.skip.setValue(self.stream.skip)
        self._loading = False

    def _on_changed(self) -> None:
        if self._loading:
            return
        typed = self.id_edit.text().strip().removeprefix("0x").removeprefix("0X")
        can_id = 0
        if typed:
            try:
                can_id = int(typed, 16)
            except ValueError:
                self.ctx.warn(f"ASCII Log: {typed!r} is not a hex id")
                self._show_stream()  # put back what it was actually reading
                return
        was, self.stream = (
            self.stream,
            Stream(
                can_id=can_id,
                extended=_is_extended(typed, can_id),
                name=self.name_edit.text().strip(),
                skip=self.skip.value(),
            ),
        )
        if self.stream != was:
            self.changed.emit(self.stream)

    def send(self, on: bool) -> bool:
        """Ask the device to start or stop printing, through the hook. Whether it was sent.

        Said in a box when nothing was: a button that seemed to work, on a
        device still saying nothing, sends somebody looking at the wiring.
        """
        sent = (
            self.hooks.call("ascii_log", "enable", on, self.stream.can_id, self.stream.extended)
            if self.hooks is not None
            else None
        )
        if sent is True:
            self.ctx.log(f"ASCII Log: asked the device to {'start' if on else 'stop'}")
            return True
        why = (
            "Nothing was sent: write hooks/ascii_log.py::enable to say how this "
            "device is asked to print."
        )
        self.ctx.warn(f"ASCII Log: {why}")
        messages.warning(self, "Nothing sent", why)
        return False

    # --- what arrives -------------------------------------------------------------------
    @Slot(list)
    def on_frames(self, frames: list[Frame]) -> None:
        if not self.stream.chosen:
            return
        for frame in frames:
            if self.stream.matches(frame):
                self.feed(frame.data)

    def feed(self, data: bytes) -> None:
        """Add a frame's worth of characters.

        Inserted at the end rather than appended as a paragraph: the text
        arrives a few characters at a time and the newlines are in it, so
        appending would put every eight characters on a line of its own.
        """
        text = decode(data, self.stream.skip)
        if not text:
            return
        bar = self.text.verticalScrollBar()
        at_end = bar.value() == bar.maximum()
        self.text.moveCursor(QTextCursor.End)
        self.text.insertPlainText(text)
        # Only follow if it was already at the bottom, so scrolling back to
        # read something is not undone by the next frame.
        if at_end:
            bar.setValue(bar.maximum())
