# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A cell that is only a tick box is drawn without a focus frame; any other keeps it."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem

from pycangui.ui.tick_cells import without_focus


def test_only_a_tick_box_on_its_own_loses_the_focus_frame(app):
    tree = QTreeWidget()
    tree.setColumnCount(3)
    item = QTreeWidgetItem(tree, ["name", "", ""])
    item.setCheckState(0, Qt.Unchecked)  # a tick box beside a name
    item.setCheckState(1, Qt.Unchecked)  # a tick box on its own
    focused = QStyleOptionViewItem()
    focused.state = QStyle.State_Enabled | QStyle.State_HasFocus

    def has_focus(column: int) -> bool:
        index = tree.model().index(0, column)
        return bool(without_focus(focused, index).state & QStyle.State_HasFocus)

    assert has_focus(0)
    assert not has_focus(1)
    assert has_focus(2)  # empty, but no tick box
    assert focused.state & QStyle.State_HasFocus  # the view's own option is left alone
