# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""An error frame has no identifier on the bus, so the trace shows none.

What the adapter numbered it is kept, in the tooltip, and in Latest per ID it
does not land on the row of a real frame that happens to have that number."""

from PySide6.QtCore import Qt

from pycangui.core.bus import Frame
from pycangui.ui import latest_model, trace_model


def frames():
    real = Frame(
        timestamp=1.0,
        channel="CAN 1",
        can_id=0x001,
        extended=False,
        fd=False,
        rx=True,
        data=b"\x01\x02",
    )
    error = Frame(
        timestamp=1.1,
        channel="CAN 1",
        can_id=0x001,
        extended=False,
        fd=False,
        rx=True,
        data=b"\x00\x00\x00\x04",
        error=True,
    )
    return real, error


def test_the_trace_shows_no_identifier_for_an_error_frame(app):
    model = trace_model.TraceModel()
    model.append(list(frames()))
    column = trace_model.COLUMNS.index("ID")
    real, error = (model.index(r, column) for r in range(2))
    assert real.data() == "001"
    assert error.data() == ""
    assert "001" in error.data(Qt.ToolTipRole), "the adapter's number is still to be had"
    assert real.data(Qt.ToolTipRole) is None


def test_latest_per_id_keeps_error_frames_apart_from_a_real_frame(app):
    model = latest_model.LatestModel()
    model.append(list(frames()))
    assert model.rowCount() == 2
    column = latest_model.COLUMNS.index("ID")
    shown = sorted(model.index(r, column).data() for r in range(2))
    assert shown == ["", "001"]
