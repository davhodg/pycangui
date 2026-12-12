# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""What the accessibility review of 10 October found to fix: buttons that are
a sign and not a word, buttons the keyboard could not reach, and plot text
that did not grow with the rest."""

import re

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAccessible, QFont
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QToolButton,
    QWidget,
)

from pycangui.core.signals import SignalHub
from pycangui.ui import folders, fonts, theme
from pycangui.ui.pane_bar import PaneBar
from pycangui.ui.plot_view import PlotView


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    from pycangui.ui.main_window import MainWindow

    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    QSettings().clear()
    made = MainWindow()
    yield made
    made.close()


def test_a_button_that_shows_a_sign_has_a_name_in_words(window):
    """A screen reader says a button's text when it has no name of its own,
    and "plus" says nothing about what a button does."""
    signs = [
        b
        for b in window.findChildren(QAbstractButton)
        if b.text().strip() and not re.search(r"[A-Za-z0-9]", b.text())
    ]
    assert signs, "the channel's + and - buttons are among them"
    for button in signs:
        assert re.search(r"[A-Za-z]", button.accessibleName()), button.text()


def test_pin_and_detach_are_reached_with_the_keyboard(app):
    bar = PaneBar()
    for button in (bar.pin, bar.move_button):
        assert button.focusPolicy() & Qt.TabFocus, button.text()


def test_the_plot_legend_is_in_the_text_size_of_the_rest(app):
    view = PlotView(SignalHub(), lambda: 0.0)
    size = view.legend.opts["labelTextSize"]
    assert float(size.removesuffix("pt")) == pytest.approx(view.font().pointSizeF())


def test_the_time_window_box_is_wide_enough_for_its_longest_value(app):
    view = PlotView(SignalHub(), lambda: 0.0)
    box = view.window_s
    assert box.minimumWidth() >= fonts.width_for(box, "3600.00 s")


#: What somebody works with, and so what a screen reader has to be able to say.
CONTROLS = (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
)


def _part_of_another(widget) -> bool:
    """The box inside a drop-down, the list it opens, a header, Qt's own clear button."""
    above = widget.parentWidget()
    return (
        isinstance(above, (QComboBox, QAbstractSpinBox, QAbstractItemView, QLineEdit))
        or type(above).__name__ == "QComboBoxPrivateContainer"
        or above.inherits("QComboBoxPrivateContainer")
        or widget.objectName().startswith("qt_")
    )


def test_every_control_in_every_pane_has_a_name(window):
    """A new one without a name fails here, and is named where it is made:
    a tooltip is not a name, and nor is the hint in an empty box."""
    roots = [window]
    for kind in window.panes.kinds:
        if kind == "custom":
            continue  # made of the fields somebody chose
        if window.panes.view(kind) is None:
            window.panes.add(kind)
        roots.append(window.panes.view(kind))
    controls = {c for root in roots for c in root.findChildren(QWidget)}
    nameless = [
        (type(c).__name__, c.toolTip()[:40])
        for c in controls
        if isinstance(c, CONTROLS)
        and not _part_of_another(c)
        and not QAccessible.queryAccessibleInterface(c).text(QAccessible.Name).strip()
    ]
    assert len(controls) > 500, "the panes were looked at"
    assert not nameless


def test_record_is_reached_with_the_keyboard(window, tmp_path, monkeypatch):
    button = window.connect_bar.widgetForAction(window.record_action)
    assert button.focusPolicy() & Qt.TabFocus

    monkeypatch.setattr(folders, "save_file", lambda *a, **k: str(tmp_path / "x.asc"))
    window.channels.get(window.channels.names()[0]).connect_bus(
        "virtual", "vcan_record", 500000, False
    )
    window.record_item.trigger()
    assert window.recorder.is_recording and window.record_action.isChecked()
    window.record_item.trigger()
    assert not window.recorder.is_recording and not window.record_action.isChecked()


@pytest.mark.parametrize("scale", [1, 2])
def test_the_time_axis_label_is_wholly_in_view(app, scale):
    """pyqtgraph lays the plot out over its border, and "time" was cut off."""
    original = QFont(app.font())
    try:
        font = QFont(original)
        font.setPointSizeF(original.pointSizeF() * scale)
        app.setFont(font)
        view = PlotView(SignalHub(), lambda: 0.0)
        view.resize(900, 400)
        view.show()
        for _ in range(4):
            app.processEvents()
        label = view.plot.getAxis("bottom").label
        inside = label.boundingRect().adjusted(4, 4, -4, -4)  # less the document's margin
        shown = view.plot.mapFromScene(label.mapRectToScene(inside)).boundingRect()
        assert view.plot.viewport().rect().contains(shown)
        view.close()
    finally:
        app.setFont(original)


def test_a_buttons_icon_grows_with_the_text(app):
    original = app.styleSheet()
    try:
        for size in (16, 32):
            app.setStyleSheet(theme.icon_sheet(size))
            for kind in (QPushButton, QToolButton):
                button = kind()
                button.ensurePolished()
                assert button.iconSize().height() == size
    finally:
        app.setStyleSheet(original)
