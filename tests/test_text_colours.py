# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Coloured text: readable on both themes, and in the right shade after a change of theme."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QLabel, QTreeWidget, QTreeWidgetItem, QWidget

from pycangui.ui import text_colours
from pycangui.ui.plot_colours import contrast

#: What text is read against in the Windows 11 and Fusion styles: lists, every
#: other row of them, panes and buttons.
LIGHT_BEHIND = ("#ffffff", "#e9e7e3", "#f3f3f3", "#f0f0f0")
DARK_BEHIND = ("#2d2d2d", "#1e1e1e", "#3c3c3c")

READABLE = 4.5  #: what WCAG asks of text of an ordinary size


@pytest.fixture
def themes():
    light, dark = QPalette(), QPalette()
    for role in (QPalette.Base, QPalette.Window):
        light.setColor(role, QColor("#ffffff"))
        dark.setColor(role, QColor("#1e1e1e"))
    return light, dark


@pytest.mark.parametrize("kind", text_colours.LIGHT)
def test_coloured_text_can_be_read_on_either_theme(kind):
    for shades, behind in (
        (text_colours.LIGHT, LIGHT_BEHIND),
        (text_colours.DARK, DARK_BEHIND),
    ):
        for background in behind:
            assert contrast(shades[kind], background) >= READABLE, background


def written(label: QLabel) -> str:
    return label.palette().color(QPalette.WindowText).name()


def test_a_label_follows_the_theme(app, themes):
    """Set on what it is in, as a label with a style sheet would hear nothing of it."""
    light, dark = themes
    pane = QWidget()
    label = QLabel("x", pane)
    pane.setPalette(light)
    text_colours.write(label, text_colours.ERROR, bold=True)
    assert written(label) == text_colours.LIGHT[text_colours.ERROR]
    pane.setPalette(dark)
    assert written(label) == text_colours.DARK[text_colours.ERROR]
    assert label.font().bold()
    text_colours.write(label)
    assert written(label) == written(pane) and not label.font().bold(), "plain again"
    pane.setPalette(light)
    assert written(label) == written(pane), "and stays plain"


def test_the_cells_of_a_tree_follow_the_theme(app, themes):
    light, dark = themes
    tree = QTreeWidget()
    tree.setColumnCount(2)
    tree.setPalette(light)
    text_colours.follow(tree)
    parent, child = QTreeWidgetItem(["a", "b"]), QTreeWidgetItem(["c", "d"])
    tree.addTopLevelItem(parent)
    parent.addChild(child)
    child.setForeground(1, text_colours.colour(text_colours.GOOD, tree.palette()))
    edits = []
    tree.itemChanged.connect(lambda *_: edits.append(1))
    tree.setPalette(dark)
    assert child.foreground(1).color().name() == text_colours.DARK[text_colours.GOOD]
    assert child.foreground(0).style() == parent.foreground(1).style() == Qt.NoBrush
    tree.setPalette(light)
    assert child.foreground(1).color().name() == text_colours.LIGHT[text_colours.GOOD]
    assert not edits, "a change of theme is not an edit"


def test_the_applications_own_change_of_theme_is_followed(app, themes):
    before = QPalette(app.palette())
    light, dark = themes
    label, tree = QLabel("x"), QTreeWidget()
    try:
        app.setPalette(light)
        row = QTreeWidgetItem(["a"])
        tree.addTopLevelItem(row)
        text_colours.follow(tree)
        row.setForeground(0, text_colours.colour(text_colours.ERROR, tree.palette()))
        text_colours.write(label, text_colours.WARNING)
        label.show()
        tree.show()
        app.setPalette(dark)
        app.processEvents()
        assert written(label) == text_colours.DARK[text_colours.WARNING]
        assert row.foreground(0).color().name() == text_colours.DARK[text_colours.ERROR]
    finally:
        app.setPalette(before)
        label.close()
        tree.close()
