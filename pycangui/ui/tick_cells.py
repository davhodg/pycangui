# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Cells that are a tick box and nothing else, drawn without a focus frame.

With pycangui's style sheet, the cell that has the keyboard focus gets a frame
round its text. A cell that is only a tick box has no text, so the frame goes
round the empty space beside the box, and reads as a second box that cannot
be ticked. Those cells are drawn without it; the row's selection still shows
where the focus is, and a cell with text keeps its frame.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem


def without_focus(option: QStyleOptionViewItem, index) -> QStyleOptionViewItem:
    """The option to draw a cell with: without its focus frame if it is only a tick box."""
    if (
        option.state & QStyle.State_HasFocus
        and index.data(Qt.CheckStateRole) is not None
        and not index.data(Qt.DisplayRole)
    ):
        option = QStyleOptionViewItem(option)
        option.state &= ~QStyle.State_HasFocus
    return option


class TickCells(QStyledItemDelegate):
    """Draws a view's cells as usual, a tick box on its own without a focus frame."""

    def paint(self, painter, option, index) -> None:
        super().paint(painter, without_focus(option, index), index)
