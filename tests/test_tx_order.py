# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Putting the transmit list in order: rows dragged, or moved with Alt+Up and Alt+Down.

What matters is that a row moved is the same message still doing what it
did -- repeating, and counting on from where it was -- and that the order is
kept.
"""

import time

import can
import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest

from pycangui.core.bus import BusManager
from pycangui.core.context import Context
from pycangui.core.dbc import DbcDecoder
from pycangui.ui.tx_view import COL_CYCLIC, COL_ID, TxView

CHANNEL = "vtxorder"
COUNTER = {"at": {"byte": 0, "part": "low"}, "start": 0, "step": 1, "wrap": 0}


@pytest.fixture
def view(app, tmp_path, monkeypatch):
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    bus = BusManager()
    bus.connect_bus("virtual", CHANNEL, 500000, False)
    made = TxView(bus, Context(), DbcDecoder(), canopen=None)
    for can_id in ("100", "200", "300", "400"):
        made.add_message(
            {"kind": "raw", "id": can_id, "data": "00 00 00 00 00 00 00 00", "period": 20}
        )
    made.show()
    yield made
    made.stop_all()
    bus.disconnect_bus()


@pytest.fixture
def listening():
    other = can.Bus(interface="virtual", channel=CHANNEL)
    yield other
    other.shutdown()


def ids(view) -> list[str]:
    return [view.item(r).text(COL_ID) for r in range(view.message_count())]


def saved(view) -> list[str]:
    return [spec["id"] for spec in view.ctx.settings.get(f"{view.key}.messages")]


def select(view, *rows: int) -> None:
    view.tree.clearSelection()
    view.tree.setCurrentItem(view.item(rows[0]))
    for row in rows:
        view.item(row).setSelected(True)


def alt(view, key) -> None:
    QTest.keyClick(view.tree, key, Qt.AltModifier)


def counts(app, bus, can_id: int, wanted: int) -> list[int]:
    """The counter of a message's next frames, as they arrive."""
    got = []
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(got) < wanted:
        app.processEvents()
        if (msg := bus.recv(timeout=0.01)) is not None and msg.arbitration_id == can_id:
            got.append(msg.data[0] & 0x0F)
    return got


def test_alt_up_and_down_move_the_selected_row_and_the_order_is_kept(app, view):
    select(view, 2)
    alt(view, Qt.Key_Up)
    assert ids(view) == ["100", "300", "200", "400"]
    alt(view, Qt.Key_Down)
    alt(view, Qt.Key_Down)
    assert ids(view) == ["100", "200", "400", "300"]
    assert saved(view) == ids(view)
    assert view.tree.selectedItems() == [view.item(3)], "the row moved is still selected"


def test_rows_selected_together_move_together_and_stop_at_the_end(app, view):
    select(view, 0, 2)
    alt(view, Qt.Key_Down)
    assert ids(view) == ["200", "100", "400", "300"]
    alt(view, Qt.Key_Down)
    assert ids(view) == ["200", "400", "100", "300"]
    alt(view, Qt.Key_Down)
    assert ids(view) == ["200", "400", "100", "300"], "held at the bottom"
    alt(view, Qt.Key_Up)
    alt(view, Qt.Key_Up)
    alt(view, Qt.Key_Up)
    assert ids(view) == ["100", "300", "200", "400"]


def test_rows_are_moved_to_a_place_in_the_order_they_were(app, view):
    view.move_rows([3, 1], 0)
    assert ids(view) == ["200", "400", "100", "300"]
    view.move_rows([0], view.message_count())
    assert ids(view) == ["400", "100", "300", "200"]


class _Drop(QDropEvent):
    """A drop from the list itself, as a drag over it ends."""

    def __init__(self, tree, at: QPointF) -> None:
        self.mime = QMimeData()
        super().__init__(at, Qt.MoveAction, self.mime, Qt.LeftButton, Qt.NoModifier)
        self.tree = tree

    def source(self):
        return self.tree


def drop(view, row: int, below: bool = False) -> _Drop:
    rect = view.tree.visualItemRect(view.item(row))
    y = rect.bottom() - 1 if below else rect.top() + 1
    event = _Drop(view.tree, QPointF(rect.center().x(), y))
    view.tree.dropEvent(event)
    return event


def test_a_dropped_row_goes_between_messages_never_into_one(app, view):
    select(view, 3)
    event = drop(view, 0)
    assert ids(view) == ["400", "100", "200", "300"]
    assert all(view.item(r).childCount() == 0 for r in range(view.message_count()))
    assert event.dropAction() != Qt.MoveAction, "else Qt takes the rows away afterwards"
    select(view, 0)
    drop(view, 2, below=True)
    assert ids(view) == ["100", "200", "400", "300"]


def test_a_moved_message_goes_on_sending_and_counting(app, view, listening):
    row = view.add_message(
        {
            "kind": "raw",
            "id": "500",
            "data": "00 00 00 00 00 00 00 00",
            "period": 20,
            "counter": COUNTER,
        }
    )
    view.item(row).setCheckState(COL_CYCLIC, Qt.Checked)
    before = counts(app, listening, 0x500, 3)
    select(view, row)
    alt(view, Qt.Key_Up)
    view.move_rows([3], view.message_count())
    after = counts(app, listening, 0x500, 3)
    assert view.cyclic_count() == 1
    assert view.item(4).text(COL_ID) == "500" and view.item(4).checkState(COL_CYCLIC) == Qt.Checked
    assert len(before) == 3 and len(after) == 3
    assert after[0] > before[-1], f"the counter started again: {before} then {after}"


def test_removing_a_row_above_leaves_a_repeating_one_going(app, view, listening):
    row = view.add_message(
        {
            "kind": "raw",
            "id": "500",
            "data": "00 00 00 00 00 00 00 00",
            "period": 20,
            "counter": COUNTER,
        }
    )
    view.item(row).setCheckState(COL_CYCLIC, Qt.Checked)
    before = counts(app, listening, 0x500, 3)
    select(view, 0)
    view.remove_selected()
    after = counts(app, listening, 0x500, 3)
    assert view.cyclic_count() == 1 and len(after) == 3
    assert after[0] > before[-1], f"the counter started again: {before} then {after}"
    view.stop_all()
    assert view.cyclic_count() == 0
    assert view.item(row - 1).checkState(COL_CYCLIC) == Qt.Unchecked
