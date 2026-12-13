# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""What ACCESSIBILITY.md aims for, in the dialogs and the custom panes: controls
with names, Tab in the order they are on screen, and nothing cut off at large
text. And the order of Tab in the panes."""

from __future__ import annotations

import importlib
import itertools
import pkgutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QRect, QSettings, Qt
from PySide6.QtGui import QAccessible, QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

import pycangui.ui
from pycangui import resources
from pycangui.canopen.display import Display
from pycangui.core.bus import Frame
from pycangui.core.dbc_edit import AttributeRow, DatabaseEdit
from pycangui.core.filters import Rule
from pycangui.custom_panes.model import CustomPane, Field
from pycangui.custom_panes.source import FileSource
from pycangui.ui import (
    canopen_login,
    canopen_settings,
    compare_view,
    custom_pane_view,
    database_edit,
    diagnostics,
    edited_look,
    field_widgets,
    help_menu,
    import_signals,
    message_filter,
    pdo_view,
    plugin_manager,
    restore_supplied,
    seedkey_view,
    simnode_dialog,
    tx_fields_dialog,
    tx_view,
    uds_sequence,
    workspace_menu,
    xcp_sets,
    xcp_table,
)
from pycangui.ui.console_view import ConsoleView
from pycangui.ui.dialog import Contents, Dialog
from pycangui.ui.latest_model import CHECK_COLUMN as LATEST_CHECK
from pycangui.ui.latest_model import LatestModel
from pycangui.ui.trace_model import CHECK_COLUMN, WRONG, TraceModel

FILES = Path(__file__).parent / "dbc"
CONTROLS = (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
)


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    from pycangui.ui.main_window import MainWindow

    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    QSettings().clear()
    made = MainWindow()
    made.resize(1800, 1000)
    yield made
    made.close()


# --- every dialog there is -----------------------------------------------------------------
FIELDS = [
    Field(index=0x2001, kind="number", label="Limit"),
    Field(index=0x2001, kind="text", label="Name"),
    Field(index=0x2001, kind="hex", label="Code"),
    Field(index=0x2001, kind="value", label="Now"),
    Field(index=0x2001, kind="enum", label="Mode", choices={0: "Off", 1: "On"}),
    Field(index=0x2001, kind="flags", label="Flags", bits={0: "One", 3: "Four"}),
    Field(index=0x2001, kind="bits", label="Part", first=0, width=2, choices={0: "A", 1: "B"}),
    Field(index=0x2001, kind="bits", label="Number", first=2, width=2),
    Field(index=0x2001, kind="map", label="Curve"),
]
PANE = CustomPane(title="A pane", fields=FIELDS)


def _database():
    return DatabaseEdit(FILES / "attributes.dbc")


def _signal_dialog(_window):
    edit = _database()
    msg = edit.message("PumpStatus")
    return database_edit.SignalDialog(
        None,
        msg.name,
        msg.signals[2],
        multiplexers=["Page"],
        tables={"OnOff": {1: "On"}},
        nodes=[n.name for n in edit.nodes()],
        attributes=edit.attributes(("signal", msg.name, msg.signals[2].name)),
    )


def _message_dialog(_window):
    edit = _database()
    msg = edit.message("PumpStatus")
    nodes = [n.name for n in edit.nodes()]
    return database_edit.MessageDialog(None, msg, nodes, edit.attributes(("message", msg.name)))


def _definitions(_window):
    found = _database().definitions()
    return database_edit.DefinitionsDialog(None, found, {d.name: 0 for d in found})


def _import_signals(window):
    summary = SimpleNamespace(version="4.10", channels=2, samples=10, has_frames=False)
    channel = SimpleNamespace(name="Speed", unit="rpm", samples=5, bus_metadata=False)
    return import_signals.ChannelPicker(window, Path("a.mf4"), summary, [channel])


def _table(window):
    window.xcp.load_a2l(str(resources.path("demo.a2l")))
    return xcp_table.TableWindow(window.xcp, "IgnitionMap", lambda _name, _text: True)


DIALOGS = {
    canopen_login.LoginDialog: lambda w: canopen_login.LoginDialog(w, 5, 1),
    canopen_settings.CanopenSettingsDialog: lambda w: canopen_settings.CanopenSettingsDialog(
        None, canopen_settings.CanopenSettings()
    ),
    compare_view.CompareWindow: lambda w: compare_view.CompareWindow(w.canopen, w.ctx),
    custom_pane_view.CustomPaneEditor: lambda w: custom_pane_view.CustomPaneEditor(None, PANE),
    custom_pane_view.AddObjects: lambda w: custom_pane_view.AddObjects(
        None, FileSource(resources.path("demo.eds"))
    ),
    database_edit.MessageDialog: _message_dialog,
    database_edit.SignalDialog: _signal_dialog,
    database_edit.ValueTablesDialog: lambda w: database_edit.ValueTablesDialog(
        None, {"OnOff": {1: "On"}}
    ),
    database_edit.NodesDialog: lambda w: database_edit.NodesDialog(None, [("Engine", "Runs")]),
    database_edit.SignalGroupsDialog: lambda w: database_edit.SignalGroupsDialog(
        None, "Status", ["A", "B"], [("Pair", 1, ["A"])]
    ),
    database_edit.AttributesDialog: lambda w: database_edit.AttributesDialog(
        None, _database().attributes(())
    ),
    database_edit.DefinitionsDialog: _definitions,
    diagnostics.DiagnosticsDialog: lambda w: diagnostics.DiagnosticsDialog(
        w, lambda: "a report", w.ctx
    ),
    help_menu.ManualDialog: lambda w: help_menu.ManualDialog(w),
    help_menu.LicenceDialog: lambda w: help_menu.LicenceDialog(w),
    help_menu.KnownIdsDialog: lambda w: help_menu.KnownIdsDialog(w, []),
    help_menu.AboutDialog: lambda w: help_menu.AboutDialog(w),
    import_signals.ChannelPicker: _import_signals,
    message_filter.MessageFilterDialog: lambda w: message_filter.MessageFilterDialog(
        "CAN 1", [Rule(0x581)]
    ),
    pdo_view.ObjectPicker: lambda w: pdo_view.ObjectPicker(w.canopen, None),
    plugin_manager.ManagePlugins: lambda w: plugin_manager.ManagePlugins(w, w.plugin_actions),
    restore_supplied.RestoreSupplied: lambda w: restore_supplied.RestoreSupplied(
        w, {"nodes": w.nodes.supplied} if hasattr(w.nodes, "supplied") else {}
    ),
    seedkey_view.SeedKeyDialog: lambda w: seedkey_view.SeedKeyDialog(w.ctx),
    simnode_dialog.SimulatedNodeDialog: lambda w: simnode_dialog.SimulatedNodeDialog(
        w, w.nodes, w.channels
    ),
    tx_fields_dialog.TxFieldsDialog: lambda w: tx_fields_dialog.TxFieldsDialog(
        None, bytes(8), signals=["Count"], encode=lambda _values: bytes(8)
    ),
    tx_view.MessagePicker: lambda w: tx_view.MessagePicker(w.dbc),
    tx_view.RpdoPicker: lambda w: tx_view.RpdoPicker(w.canopen),
    uds_sequence.ValuesDialog: lambda w: uds_sequence.ValuesDialog(
        None, uds_sequence.load(w.ctx.settings)
    ),
    workspace_menu.ManageWorkspaces: lambda w: workspace_menu.ManageWorkspaces(None, "drive"),
    xcp_sets.CompareWindow: lambda w: xcp_sets.CompareWindow(w),
    xcp_table.TableWindow: _table,
}
NAMES = [f"{kind.__module__.rsplit('.', 1)[1]}.{kind.__name__}" for kind in DIALOGS]


def test_every_dialog_is_looked_at(app):
    """A new one is added to DIALOGS, and the tests below then look at it."""
    for module in pkgutil.iter_modules(pycangui.ui.__path__):
        importlib.import_module(f"pycangui.ui.{module.name}")

    def below(kind):
        for sub in kind.__subclasses__():
            yield sub
            yield from below(sub)

    ours = {
        kind
        for kind in below(QDialog)
        if kind.__module__.startswith("pycangui.ui.") and not kind.__name__.startswith("_")
    }
    assert ours - {Dialog} == set(DIALOGS)


def _part_of_another(widget) -> bool:
    above = widget.parentWidget()
    return (
        isinstance(above, (QComboBox, QAbstractSpinBox, QAbstractItemView, QLineEdit))
        or above.inherits("QComboBoxPrivateContainer")
        or widget.objectName().startswith("qt_")
    )


def controls(root: QWidget) -> list[QWidget]:
    return [
        c for c in root.findChildren(QWidget) if isinstance(c, CONTROLS) and not _part_of_another(c)
    ]


def nameless(root: QWidget) -> list[tuple[str, str]]:
    return [
        (type(c).__name__, c.toolTip()[:40])
        for c in controls(root)
        if not QAccessible.queryAccessibleInterface(c).text(QAccessible.Name).strip()
    ]


def shown(app, widget: QWidget) -> QWidget:
    widget.show()
    for _ in range(3):
        app.processEvents()
    return widget


def _table_of(widget: QWidget) -> QWidget | None:
    """The table a control is in a cell of."""
    above = widget.parentWidget()
    while above is not None and not isinstance(above, QAbstractItemView):
        above = above.parentWidget()
    return above


def keeps_tab(root: QWidget) -> list[str]:
    """Tables that Tab goes round and round in, rather than leaves."""
    return [
        c.accessibleName()
        for c in controls(root)
        if isinstance(c, QAbstractItemView) and c.tabKeyNavigation()
    ]


def goes_back(root: QWidget) -> list[str]:
    """Where Tab goes up, or back along a row, to something it should have met first."""
    wanted = set(controls(root))
    chain, at = [], root.nextInFocusChain()
    while at is not root:
        if (
            at in wanted
            and at.focusPolicy() & Qt.TabFocus
            and at.isVisibleTo(root)
            and at.isEnabledTo(root)
        ):
            chain.append(at)
        at = at.nextInFocusChain()
    # A dialog starts where its focus is, and Tab goes round from there.
    if isinstance(root, QDialog) and root.focusWidget() in chain:
        start = chain.index(root.focusWidget())
        chain = chain[start:] + chain[:start]

    def place(widget) -> QRect:
        if (table := _table_of(widget)) is not None:
            widget = table  # a box in a cell may be scrolled out of sight
        return QRect(widget.mapTo(root, QPoint(0, 0)), widget.size())

    def called(widget) -> str:
        name = QAccessible.queryAccessibleInterface(widget).text(QAccessible.Name)
        return f"{type(widget).__name__} {name!r}"

    wrong = []
    for before, after in itertools.pairwise(chain):
        a, b = place(before), place(after)
        above = b.bottom() < a.top() and b.left() < a.right()
        same_row = (
            a.top() <= b.center().y() <= a.bottom() or b.top() <= a.center().y() <= b.bottom()
        )
        if above or (same_row and b.right() <= a.left()):
            wrong.append(f"{called(before)} -> {called(after)}")
    return wrong


@pytest.mark.parametrize("kind", DIALOGS, ids=NAMES)
def test_every_control_in_a_dialog_has_a_name(app, window, kind):
    dialog = DIALOGS[kind](window)
    assert controls(dialog)
    assert not nameless(dialog)


@pytest.mark.parametrize("kind", DIALOGS, ids=NAMES)
def test_tab_goes_through_a_dialog_in_the_order_on_screen(app, window, kind):
    dialog = shown(app, DIALOGS[kind](window))
    assert not goes_back(dialog)
    assert not keeps_tab(dialog)
    dialog.close()


def cut_off(root: QWidget) -> list[str]:
    """Buttons, boxes and labels with less room than what is in them needs."""
    found = []
    for c in controls(root):
        if isinstance(c, QAbstractItemView | QPlainTextEdit | QTextEdit) or not c.isVisibleTo(root):
            continue
        need = c.minimumSizeHint()
        if c.width() < need.width() or c.height() < need.height():
            found.append(f"{type(c).__name__} {c.accessibleName()} {c.size()} needs {need}")
    return found


@pytest.mark.parametrize("kind", DIALOGS, ids=NAMES)
def test_nothing_in_a_dialog_is_cut_off_at_twice_the_text(app, window, kind, monkeypatch):
    # The test platform's own screen is 800 pixels square, smaller than any in use.
    monkeypatch.setattr(Dialog, "_screen", lambda _self: QRect(0, 0, 1920, 1080))
    original = QFont(app.font())
    try:
        font = QFont(original)
        font.setPointSizeF(original.pointSizeF() * 2)
        app.setFont(font)
        dialog = shown(app, DIALOGS[kind](window))
        assert not cut_off(dialog)
        dialog.close()
    finally:
        app.setFont(original)


def test_tab_goes_through_the_panes_in_the_order_on_screen(app, window):
    wrong = {}
    for kind in window.panes.kinds:
        if kind == "custom":
            continue
        if window.panes.view(kind) is None:
            window.panes.add(kind)
        view = window.panes.view(kind)
        view.setParent(None)
        view.resize(1800, 1000)
        shown(app, view)
        if found := goes_back(view) + keeps_tab(view):
            wrong[kind] = found
        view.hide()
    assert not wrong


# --- the fields of a custom pane --------------------------------------------------------------
@pytest.fixture
def fields(app):
    return [
        field_widgets.build(
            item, Display(name=item.label, unit="V" if item.kind == "number" else "")
        )
        for item in FIELDS
    ]


def test_every_field_of_a_custom_pane_has_a_name(fields):
    for widget in fields:
        assert not nameless(widget), widget.field.kind
        assert not keeps_tab(widget), widget.field.kind
        for control in controls(widget):
            assert widget.field.label in control.accessibleName(), widget.field.kind


def test_a_custom_pane_itself_has_names(app, window):
    view = custom_pane_view.CustomPaneView("mine", PANE, window.canopen, window.ctx)
    assert not nameless(view)
    view.close()


# --- getting out of the console ----------------------------------------------------------------
def test_the_keyboard_can_leave_the_console(app, window):
    view = shown(app, ConsoleView({}, window.ctx))
    view.activateWindow()
    typed = view.input
    typed.setFocus()
    QTest.keyClick(typed, Qt.Key_Tab)
    assert not typed.text() and view.focusWidget() is not typed, "nothing to indent: it moves on"
    typed.setFocus()
    typed.setText("x")
    QTest.keyClick(typed, Qt.Key_Tab)
    assert typed.text() != "x" and view.focusWidget() is typed, "indents"
    QTest.keyClick(typed, Qt.Key_Backtab)
    assert view.focusWidget() is not typed
    view.close()


# --- not by colour alone ------------------------------------------------------------------------
def test_a_change_not_written_is_said_in_more_than_a_colour(app):
    box = QLineEdit("12")
    edited_look.mark_box(box, True)
    box.ensurePolished()
    assert box.font().bold() and box.font().italic()
    assert box.accessibleDescription()
    edited_look.mark_box(box, False)
    box.ensurePolished()
    assert not box.font().bold() and not box.accessibleDescription()


def test_only_the_ticks_changed_are_marked(app, fields):
    flags = next(w for w in fields if w.field.kind == "flags")
    flags.set_value(flags.field.key, 0)
    flags.boxes[3].click()
    assert flags.boxes[3].accessibleDescription()
    assert not flags.boxes[0].accessibleDescription()
    flags.discard()
    assert not flags.boxes[3].accessibleDescription()


def _frame(data: bytes, **more) -> Frame:
    return Frame(0.0, "CAN 1", 0x100, False, False, True, data, **more)


def test_a_frame_that_fails_its_check_says_so_in_the_cell(app):
    good = _frame(b"\x01", checked="count b0.lo")
    bad = _frame(b"\x03", checked="count b0.lo", fault="count 3 after 1: 1 missing")
    trace = TraceModel()
    trace.append([good, bad])
    said = [trace.data(trace.index(row, CHECK_COLUMN)) for row in (0, 1)]
    assert bad.fault in said[1] and said[0] == good.checked

    latest = LatestModel()
    cells = []
    for frame in (bad, good):  # the newest frame wrong, then right, with one failed either way
        latest.append([frame])
        cells.append(latest.data(latest.index(0, LATEST_CHECK)))
    assert WRONG in cells[0] and WRONG not in cells[1]


def test_data_that_changed_is_bold_as_well_as_coloured(app):
    model = LatestModel()
    model.append([_frame(b"\x01")])
    cell = model.index(0, 5)
    assert model.data(cell, Qt.FontRole) is None
    model.append([_frame(b"\x02")])
    assert model.data(cell, Qt.FontRole).bold()


# --- a dialog taller than the screen ------------------------------------------------------------
@pytest.mark.parametrize(
    "kind", [tx_fields_dialog.TxFieldsDialog, canopen_settings.CanopenSettingsDialog]
)
def test_a_dialog_taller_than_the_screen_scrolls_and_keeps_its_buttons(
    app, window, monkeypatch, kind
):
    monkeypatch.setattr(Dialog, "_screen", lambda _self: QRect(0, 0, 2000, 400))
    dialog = DIALOGS[kind](window)
    dialog.resize(dialog.width(), 100)
    shown(app, dialog)
    assert dialog.height() <= 400
    assert not cut_off(dialog)
    buttons = dialog.findChild(QDialogButtonBox)
    assert dialog.rect().contains(buttons.geometry())
    contents = dialog.findChild(Contents)
    assert contents.verticalScrollBar().maximum() > 0
    assert contents.horizontalScrollBar().maximum() == 0
    dialog.close()


def test_a_choice_in_the_attributes_is_shown_whole_however_long(app):
    rows = [AttributeRow("Send", "ENUM", ("w" * 120,), None, None, "a", None)]
    table = shown(app, database_edit.AttributeTable(rows))
    table.resize(table.minimumSizeHint().expandedTo(table.minimumSize()))
    app.processEvents()
    box = table.cellWidget(0, 1)
    assert box.width() >= box.minimumSizeHint().width()
    table.close()
