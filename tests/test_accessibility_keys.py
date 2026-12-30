# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Tooltips from the keyboard, rows that wrap at large text, curves told apart
by shape, and a toolbar whose overflow the keyboard can open."""

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QFont, QFontDatabase, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from pycangui.core.signals import SignalHub
from pycangui.ui import announce, explain, focus_ring, plot_marks
from pycangui.ui.plot_view import PlotView
from pycangui.ui.wrap_row import WrapRow


@pytest.fixture(autouse=True)
def clean():
    QSettings().remove(plot_marks.SETTING)
    yield
    QSettings().remove(plot_marks.SETTING)
    QToolTip.hideText()


# --- tooltips --------------------------------------------------------------------------------
def test_what_is_explained_is_the_part_picked_out_then_the_control_then_what_holds_it(app):
    outer = QWidget()
    outer.setToolTip("outer")
    box = QLineEdit(outer)
    assert explain.explanation(box)[0] == "outer"
    box.setToolTip("box")
    assert explain.explanation(box)[0] == "box"

    table = QTableWidget(1, 2, outer)
    table.setToolTip("table")
    cell = QTableWidgetItem("x")
    cell.setToolTip("cell")
    table.setItem(0, 0, cell)
    table.setCurrentCell(0, 0)
    assert explain.explanation(table)[0] == "cell"
    table.setCurrentCell(0, 1)
    assert explain.explanation(table)[0] == "table"

    choice = QComboBox(outer)
    choice.setToolTip("drop-down")
    choice.addItem("one")
    choice.setItemData(0, "the first", Qt.ToolTipRole)
    said = explain.explanation(choice)[0]
    assert "drop-down" in said and "the first" in said


def test_a_window_is_where_looking_for_an_explanation_stops(app):
    outer = QWidget()
    outer.setToolTip("outer")
    dialog = QDialog(outer)
    button = QPushButton("OK", dialog)
    assert explain.explanation(button)[0] == ""


def test_a_dialog_has_the_keys_once_it_has_the_focus(app):
    explain.follow(app)
    dialog = QDialog()
    box = QLineEdit(dialog)
    box.setToolTip("what it is for")
    dialog.show()
    dialog.activateWindow()
    box.setFocus()
    app.processEvents()
    assert QApplication.focusWidget() is box
    QTest.keyClick(box, Qt.Key_F1, Qt.ControlModifier)
    assert QToolTip.isVisible() and QToolTip.text() == "what it is for"
    kept = len(dialog.findChildren(QShortcut))
    QTest.keyClick(box, Qt.Key_F1, Qt.ControlModifier)
    app.processEvents()
    assert len(dialog.findChildren(QShortcut)) == kept, "one to a window, however often it is used"
    dialog.close()


@pytest.mark.parametrize(
    ("key", "modifier", "opens"),
    [
        (Qt.Key_Down, Qt.AltModifier, True),
        (Qt.Key_Up, Qt.AltModifier, True),
        (Qt.Key_F4, Qt.NoModifier, True),
        (Qt.Key_F4, Qt.AltModifier, False),
        (Qt.Key_Down, Qt.NoModifier, False),
    ],
)
def test_the_keys_open_what_is_under_a_split_buttons_arrow(app, monkeypatch, key, modifier, opens):
    from pycangui.ui.buttons import SplitButton

    pressed, shown = [], []
    button = SplitButton("Do", "", lambda: pressed.append(1))
    monkeypatch.setattr(button, "showMenu", lambda: shown.append(1))
    QTest.keyClick(button, key, modifier)
    assert shown == ([1] if opens else []) and not pressed
    QTest.keyClick(button, Qt.Key_Space)
    assert pressed == [1]


def test_the_replay_buttons_arrow_opens_from_the_keyboard(app, tmp_path, monkeypatch):
    from pycangui.ui.buttons import MenuToolButton
    from pycangui.ui.main_window import MainWindow

    shown = []
    monkeypatch.setattr(MenuToolButton, "showMenu", lambda self: shown.append(self))
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    QSettings().clear()
    window = MainWindow()
    button = window.replay.button
    QTest.keyClick(button, Qt.Key_F4)
    assert shown == [button]
    window.close()


def test_an_open_menu_explains_the_entry_picked_out(app):
    menu = QMenu()
    explain.in_menu(menu)
    entry = menu.addAction("Read")
    entry.setToolTip("Reads it.")
    plain = menu.addAction("Plain")
    menu.popup(menu.pos())
    menu.setActiveAction(plain)
    QTest.keyClick(menu, Qt.Key_F1, Qt.ControlModifier)
    assert not QToolTip.isVisible()
    menu.setActiveAction(entry)
    QTest.keyClick(menu, Qt.Key_F1, Qt.ControlModifier)
    assert QToolTip.isVisible() and QToolTip.text() == "Reads it." and menu.isVisible()
    menu.close()


# --- rows that wrap --------------------------------------------------------------------------
def _row(app, width):
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    buttons = [QPushButton(f"Button {i}") for i in range(4)]
    for button in buttons:
        button.setFixedWidth(100)
    row = WrapRow(*buttons[:3])
    row.addStretch()
    row.addWidget(buttons[3])
    layout.addWidget(row)
    layout.addStretch()
    page.resize(width, 400)
    page.show()
    for _ in range(3):
        app.processEvents()
    return page, row, buttons


def test_a_row_with_room_is_one_line_with_the_last_at_the_right(app):
    _page, row, buttons = _row(app, 700)
    assert len({b.y() for b in buttons}) == 1
    assert buttons[3].geometry().right() == row.rect().right()


def test_a_row_without_room_goes_on_below_with_nothing_lost(app):
    page, row, buttons = _row(app, 230)
    assert len({b.y() for b in buttons}) == 2
    for button in buttons:
        assert row.rect().contains(button.geometry())
    for i, one in enumerate(buttons):
        assert not any(one.geometry().intersects(other.geometry()) for other in buttons[i + 1 :])
    buttons[0].hide()
    buttons[1].hide()
    app.processEvents()
    assert buttons[2].y() == buttons[3].y() == 0, "one shown or hidden is taken into account"
    page.resize(700, 400)
    app.processEvents()
    assert row.height() == buttons[2].height(), "and the room is given back"


def test_every_pane_fits_a_1280_pixel_screen_at_twice_the_text(app, tmp_path, monkeypatch):
    from pycangui.ui.main_window import MainWindow

    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    QSettings().clear()
    # The letters drawn with no screen are far wider than a real font's.
    added = QFontDatabase.addApplicationFont("C:/Windows/Fonts/segoeui.ttf")
    if added < 0:
        pytest.skip("measured in Windows' own font, which is not here")
    original = QFont(app.font())
    app.setFont(QFont("Segoe UI", 18))
    window = None
    try:
        window = MainWindow()
        wide = {}
        for kind in window.panes.kinds:
            if kind == "custom":
                continue  # as wide as the fields somebody chose
            if window.panes.view(kind) is None:
                window.panes.add(kind)
            wide[kind] = window.panes.view(kind).minimumSizeHint().width()
        assert {k: w for k, w in wide.items() if w > 1280} == {}
    finally:
        if window is not None:
            window.close()
        app.setFont(original)
        QFontDatabase.removeApplicationFont(added)


def test_what_the_toolbar_has_no_room_for_is_reached_with_the_keyboard(app, tmp_path, monkeypatch):
    from pycangui.ui.main_window import MainWindow

    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    QSettings().clear()
    window = MainWindow()
    more = window.connect_bar.findChild(QToolButton, "qt_toolbar_ext_button")
    assert more.focusPolicy() & Qt.TabFocus and more.accessibleName()
    window.close()


# --- shapes on the curves ----------------------------------------------------------------------
def _plot(*names):
    hub = SignalHub()
    for name in names:
        for t in range(11):
            hub.push("M", name, float(t), float(2 * t))
    view = PlotView(hub, lambda: 10.0)
    for key in hub.keys():
        view.set_plotted(key, True)
    view.show()
    view._redraw()
    return view, hub.keys()


def test_shapes_are_put_on_every_curve_and_taken_off_again(app):
    view, keys = _plot("a", "b", "c")
    assert not view._marks
    plot_marks.choose(True)
    assert set(view._marks) == set(keys)
    shapes = {m.opts["symbol"] for m in view._marks.values()}
    assert len(shapes) == 3
    for key, marks in view._marks.items():
        xs, ys = marks.getData()
        assert len(xs)
        assert np.allclose(ys, 2 * xs), "on the line"
        assert marks.parentItem() is view._curves[key], "so it moves and hides with the curve"
    view.set_right(keys[0], True)
    view.set_plotted(keys[1], False)
    assert set(view._marks) == {keys[0], keys[2]}
    plot_marks.choose(False)
    assert not view._marks
    assert not any(
        isinstance(c, plot_marks.Marks) for v in view._curves.values() for c in v.childItems()
    )


def test_shapes_stay_at_the_same_times_as_the_plot_scrolls(app):
    first, later = plot_marks.places(0.0, 10.0, 1), plot_marks.places(0.7, 10.7, 1)
    both = [t for t in first if 0.7 <= t <= 10.0]
    assert both and set(both) <= set(later)
    assert not len(plot_marks.places(1.0, 1.0, 0))


def test_colour_and_shape_together_go_a_long_way_before_they_repeat(app):
    from pycangui.ui.plot_colours import DARK_SCHEME, LIGHT_SCHEME

    for scheme in (LIGHT_SCHEME, DARK_SCHEME):
        assert len({(scheme.curve(i), plot_marks.shape(i)) for i in range(50)}) == 50


def test_a_curve_plotted_after_one_is_taken_off_does_not_take_anothers_colour(app):
    view, keys = _plot("a", "b", "c")
    view.set_plotted(keys[2], False)
    view.set_plotted(keys[0], False)
    view.set_plotted(keys[2], True)
    colours = [view._curves[k].opts["pen"].color().name() for k in (keys[1], keys[2])]
    assert colours[0] != colours[1]


# --- what is greyed ----------------------------------------------------------------------------
def test_the_greyed_controls_nearest_the_focus_are_explained(app):
    window = QWidget()
    outer = QVBoxLayout(window)
    near, far = QWidget(), QWidget()
    outer.addWidget(near)
    outer.addWidget(far)
    row = QVBoxLayout(near)
    box, waiting, hidden = QLineEdit(), QPushButton("&Send"), QPushButton("Gone")
    for widget in (box, waiting, hidden):
        row.addWidget(widget)
    waiting.setEnabled(False)
    waiting.setToolTip("needs a node")
    hidden.setEnabled(False)
    hidden.setToolTip("never shown")
    hidden.hide()
    other = QPushButton("Far", far)
    other.setEnabled(False)
    other.setToolTip("elsewhere")
    said, _where = explain.greyed(box)
    assert "Send" in said and "needs a node" in said
    assert "never shown" not in said and "elsewhere" not in said
    waiting.setEnabled(True)
    assert "elsewhere" in explain.greyed(box)[0], "then whatever is further off"
    other.setEnabled(True)
    assert explain.greyed(box)[0] == explain.NOTHING_GREYED


# --- said aloud --------------------------------------------------------------------------------
@pytest.fixture
def heard(app, monkeypatch):
    window = QWidget()
    announcer = announce.Announcer(window)
    said = []
    monkeypatch.setattr(announce.Announcer, "is_heard", staticmethod(lambda: True))
    monkeypatch.setattr(announcer, "_announce", lambda text, urgent: said.append((text, urgent)))
    yield announcer, said
    window.deleteLater()


def test_what_comes_close_together_is_said_together_and_not_all_of_it(heard):
    announcer, said = heard
    for i in range(10):
        announcer.say(f"failure {i}", urgent=i == 4)
        announcer.say(f"failure {i}")
    announcer._gather.timeout.emit()
    ((text, urgent),) = said
    assert "failure 0" in text and "failure 9" not in text
    assert text.count("failure 0") == 1 and urgent
    assert str(10 - announce.AT_MOST) in text
    announcer.say("one more")
    announcer._gather.timeout.emit()
    assert said[-1] == ("one more", False), "and the next starts afresh"


def test_only_the_first_line_is_said_and_not_at_any_length():
    assert announce.first_line("\n one \ntwo") == "one"
    assert len(announce.first_line("x" * 10_000)) < 300


def test_nothing_is_gathered_with_no_screen_reader(app, monkeypatch):
    monkeypatch.setattr(announce.Announcer, "is_heard", staticmethod(lambda: False))
    window = QWidget()
    announcer = announce.Announcer(window)
    announcer.say("unheard")
    assert not announcer._waiting and not announcer._gather.isActive()


def test_an_announcement_is_taken_by_qt(app):
    window = QWidget()
    for urgent in (False, True):
        announce.Announcer(window)._announce("said", urgent)


def test_problems_good_news_and_the_end_of_a_job_are_said_and_chatter_is_not(
    app, tmp_path, monkeypatch
):
    from pycangui.ui.main_window import MainWindow

    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    QSettings().clear()
    window = MainWindow()
    said = []
    monkeypatch.setattr(window.announcer, "say", lambda text, urgent=False: said.append(urgent))
    window.events.information("chatter")
    assert not said
    window.events.warning("odd")
    window.events.error("broken")
    window.events.good("right again")
    assert said == [False, True, False]
    window.uds_view.manager.result.emit("Read: 12 34")
    window.close()


# --- where the focus is ---------------------------------------------------------------------------
def test_a_list_a_text_and_a_row_of_tabs_are_ringed_once_the_keyboard_is_used(app):
    focus_ring.follow(app)
    window = QWidget()
    layout = QVBoxLayout(window)
    parts = [QLineEdit(), QTableWidget(0, 1), QPlainTextEdit(), QTabBar()]
    parts[2].setReadOnly(True)
    parts[2].setFocusPolicy(Qt.StrongFocus)
    parts[3].addTab("A")
    for part in parts:
        layout.addWidget(part)
    window.show()
    window.activateWindow()
    app.processEvents()

    def ringed():
        return [
            p for p in parts if any(r.isVisible() for r in p.findChildren(focus_ring.FocusRing))
        ]

    parts[1].setFocus()
    assert not ringed(), "not for a click"
    parts[0].setFocus()
    parts[1].setTabKeyNavigation(False)
    for part in parts[1:]:
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
        assert QApplication.focusWidget() is part and ringed() == [part]
    for part in reversed(parts[1:3]):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Backtab)
        assert ringed() == [part]
    window.resize(500, 600)
    app.processEvents()
    ring = next(r for r in parts[1].findChildren(focus_ring.FocusRing) if r.isVisible())
    assert ring.geometry() == parts[1].rect()
    parts[0].setFocus()
    assert not ringed(), "an entry box shows it itself"
    QTest.keyClick(parts[0], Qt.Key_Tab)
    assert ringed() == [parts[1]]
    parts[1].deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    parts[0].setFocus()  # with the ring gone along with what it was round
    window.close()


def test_no_unnamed_scroll_area_is_a_stop_for_tab(app, tmp_path, monkeypatch):
    from pycangui.ui.main_window import MainWindow

    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    QSettings().clear()
    window = MainWindow()
    for kind in window.panes.kinds:
        if window.panes.view(kind) is None and kind != "custom":
            window.panes.add(kind)
    stops = [
        area
        for area in window.findChildren(QScrollArea)
        if area.focusPolicy() & Qt.TabFocus and not area.accessibleName()
    ]
    assert not stops
    window.close()
