# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The look of a value changed here and not yet written or saved.

One look wherever there is such a value: amber behind it, and the text bold
and italic, since a tint alone says nothing to somebody who cannot tell it
from the background. A screen reader says neither, so it is said in words as
well, where a screen reader looks for them.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPalette
from PySide6.QtWidgets import QCheckBox, QTableWidgetItem, QTreeWidgetItem, QWidget

#: Translucent, so it reads on a light theme and a dark one alike.
EDITED_COLOUR = QColor(230, 150, 0, 70)
BOX_STYLE = (
    "QLineEdit, QComboBox { background-color: rgba(230, 150, 0, 70); }"
    "QLineEdit, QComboBox, QCheckBox { font-weight: bold; font-style: italic; }"
)
NOT_WRITTEN = "changed, not written"
NOT_SAVED = "changed, not saved"


def font() -> QFont:
    """Bold and italic, and whatever the list has for the rest."""
    made = QFont()
    made.setBold(True)
    made.setItalic(True)
    return made


def mark_box(box: QWidget, on: bool, words: str = NOT_WRITTEN) -> None:
    """A box, a drop-down or a tick box. The words go in its description."""
    box.setStyleSheet(BOX_STYLE if on else "")
    if isinstance(box, QCheckBox):
        # Behind it, and not from the style sheet: that coloured the box the
        # tick is in as well, and the tick could not be made out.
        palette = QPalette()
        if on:
            palette.setColor(QPalette.Window, EDITED_COLOUR)
        box.setPalette(palette)
        box.setBackgroundRole(QPalette.Window)
        box.setAutoFillBackground(on)
    box.setAccessibleDescription(words if on else "")


def mark_row(item: QTreeWidgetItem, columns, on: bool) -> None:
    """The cells of a row of a tree. The row says so in words itself."""
    for column in columns:
        item.setBackground(column, EDITED_COLOUR if on else QBrush())
        item.setData(column, Qt.FontRole, font() if on else None)


def spoken(item: QTreeWidgetItem, column: int, on: bool, words: str) -> None:
    """Have a screen reader say the cell's text and then the words."""
    said = f"{item.text(column)}, {words}" if on else None
    item.setData(column, Qt.AccessibleTextRole, said)


def mark_cell(item: QTableWidgetItem, on: bool, words: str = NOT_WRITTEN) -> None:
    """A cell of a table."""
    item.setBackground(EDITED_COLOUR if on else QBrush())
    item.setData(Qt.FontRole, font() if on else None)
    item.setData(Qt.AccessibleTextRole, f"{item.text()}, {words}" if on else None)
