# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Table model for the live trace.

Qt's model/view split: the *model* owns the data and answers questions
("how many rows?", "what is in cell (r, c)?"); the *view* (a QTableView) only
asks about the cells that are currently visible. That is what makes a
large trace cheap -- nothing is copied into widgets.
"""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor

from pycangui.core.bus import Frame

# "Channel" replaces the old CAN / CANx column: with several buses connected
# the channel is what you need to see, and 11 vs 29-bit is already obvious from
# the width of the id. FD is marked on the length instead.
COLUMNS = ("Time", "Channel", "Dir", "ID", "Kind", "DLC", "Data", "Counter / checksum")
ROLE_GROUP = Qt.UserRole + 1
ROLE_CHANNEL = Qt.UserRole + 2
ROLE_SEARCH = Qt.UserRole + 3  # everything about a row, lowercased, for the filter box
MAX_ROWS = 500_000
CHECK_COLUMN = 7
#: Behind what a checked frame was checked for: green when its counter and
#: checksum were right, red when not. Translucent, so they read on a light
#: background and a dark one alike. What was wrong is in the cell too, since
#: the two colours are the hardest pair there is to tell apart.
GOOD_COLOUR = QColor(60, 180, 90, 90)
FAULT_COLOUR = QColor(220, 50, 50, 90)
#: In front of what is wrong with a frame, in the cell.
WRONG = "wrong"
RIGHT = "Counter and checksum as expected"


def check_colour(f: Frame) -> QColor | None:
    if not f.checked:
        return None
    return FAULT_COLOUR if f.fault else GOOD_COLOUR


class TraceModel(QAbstractTableModel):
    def __init__(self) -> None:
        super().__init__()
        self._rows: list[Frame] = []

    def frames_since(self, timestamp: float) -> list:
        """The frames captured at or after ``timestamp``, oldest first.

        From the newest backwards, stopping at the first older one, so a long
        capture costs only what is asked for.
        """
        found = []
        for frame in reversed(self._rows):
            if frame.timestamp < timestamp:
                break
            found.append(frame)
        found.reverse()
        return found

    # --- required overrides (Qt naming, hence camelCase) ----------------------
    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        f = self._rows[index.row()]
        if role == ROLE_GROUP:
            return f.group
        if role == ROLE_CHANNEL:
            return f.channel
        if role == ROLE_SEARCH:
            return _searchable(f)
        if role == Qt.ToolTipRole and f.error:
            return error_tip(f)
        if f.checked and index.column() == CHECK_COLUMN:
            if role == Qt.BackgroundRole:
                return check_colour(f)
            if role == Qt.ToolTipRole:
                return f.fault or RIGHT
        if role != Qt.DisplayRole:
            return None
        match index.column():
            case 0:
                return f"{f.timestamp:12.6f}"
            case 1:
                return f.channel
            case 2:
                return "Rx" if f.rx else "Tx"
            case 3:
                return ident(f)
            case 4:
                return f.kind
            case 5:
                return f"{f.dlc} FD" if f.fd else str(f.dlc)
            case 6:
                return f.data.hex(" ").upper()
            case 7:
                return f"{WRONG}: {f.fault}" if f.fault else f.checked
        return None

    # --- mutation ---------------------------------------------------------------
    def append(self, frames: list[Frame]) -> None:
        if not frames:
            return
        overflow = len(self._rows) + len(frames) - MAX_ROWS
        if overflow > 0:
            self.beginRemoveRows(QModelIndex(), 0, overflow - 1)
            del self._rows[:overflow]
            self.endRemoveRows()
        first = len(self._rows)
        self.beginInsertRows(QModelIndex(), first, first + len(frames) - 1)
        self._rows.extend(frames)
        self.endInsertRows()

    def clear(self) -> None:
        self.beginResetModel()
        self._rows.clear()
        self.endResetModel()

    def frame(self, row: int) -> Frame:
        return self._rows[row]


def ident(f: Frame) -> str:
    """The identifier as shown, which an error frame has none of.

    On the wire an error frame is six bits that break off whatever frame was
    being sent: no identifier, no data. What python-can hands on in their place
    is the adapter's report of the error, laid out its own way, so a number in
    this column would read as a node that is not there. It is in the tooltip.
    """
    if f.error:
        return ""
    return f"{f.can_id:08X}" if f.extended else f"{f.can_id:03X}"


def error_tip(f: Frame) -> str:
    raw = f"{f.can_id:08X}" if f.extended else f"{f.can_id:03X}"
    data = f.data.hex(" ").upper() or "none"
    return (
        "An error frame has no identifier on the bus.\n"
        f"The adapter reported it as identifier {raw}, data {data}."
    )


def _searchable(f: Frame) -> str:
    """What the filter box matches against: id, name, channel and data."""
    text = f"{ident(f)} {f.kind} {f.channel} {f.data.hex(' ')} {'rx' if f.rx else 'tx'}"
    return f"{text} {f.fault}".lower() if f.fault else text.lower()
