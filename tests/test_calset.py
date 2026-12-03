# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Calibration sets in DCM: written and read back, read as other tools write
them, and compared."""

import pytest

from pycangui.xcp import calset
from pycangui.xcp.calset import ARRAY, AXIS, CURVE, MAP, TEXT, VALUE, CalSet, Entry


def a_set() -> CalSet:
    s = CalSet()
    s.add(Entry("Limit", VALUE, [6500.0], unit="rpm", description='The "top" speed'))
    s.add(Entry("Mode", VALUE, [1.0], text="Run"))
    s.add(Entry("Part", TEXT, text="PN-1234"))
    s.add(Entry("Row", ARRAY, [1, 2, 3, 4, 5, 6, 7, 8], sizes=(8,)))
    s.add(Entry("Rows", ARRAY, [1, 2, 3, 4, 5, 6], sizes=(2, 3)))
    s.add(Entry("Speeds", AXIS, [0, 1000, 2000], sizes=(3,), axis_units=("rpm", "")))
    s.add(
        Entry(
            "Idle",
            CURVE,
            [1200, 1000, 850],
            sizes=(3,),
            axes=((-20, 0, 40),),
            axis_kinds=("",),
            axis_names=("",),
            unit="rpm",
            axis_units=("degC", ""),
        )
    )
    s.add(
        Entry(
            "Ignition",
            MAP,
            [1, 2, 3, 4, 5, 6],  # [x][y]: x0 y0, x0 y1, x1 y0 ...
            sizes=(3, 2),
            axes=((0, 1000, 2000), (10, 20)),
            axis_kinds=("COM", "FIX"),
            axis_names=("Speeds", ""),
        )
    )
    return s


def test_every_kind_comes_back_as_it_was_written():
    written = a_set()
    read = calset.from_dcm(calset.to_dcm(written, "saved by a test"))
    assert list(read.entries) == list(written.entries)
    assert calset.compare(written, read) == []
    assert read.entries["Limit"].unit == "rpm"
    assert read.entries["Mode"].text == "Run"
    assert read.entries["Rows"].sizes == (2, 3)
    assert read.entries["Ignition"].values == [1, 2, 3, 4, 5, 6]
    assert read.entries["Ignition"].axis_names[0] == "Speeds"


def test_a_map_is_written_a_row_of_x_for_each_y():
    text = calset.to_dcm(a_set())
    block = text[text.index("GRUPPENKENNFELD") :]
    assert block.splitlines()[0] == "GRUPPENKENNFELD Ignition 3 2"
    assert "   ST/Y 10" in block and "   WERT 1 3 5" in block


def test_a_file_as_another_tool_writes_it():
    text = """
* written elsewhere
KONSERVIERUNG_FORMAT 2.0

FUNKTIONEN
   FKT Idle "" ""
END

FESTWERT Limit
   LANGNAME "Top"
   FUNKTION Idle
   EINHEIT_W "rpm"
   WERT 6500.0
END

FESTWERTEBLOCK Long 8
   WERT 1 2 3 4
   WERT 5 6 7 8
END

KENNFELD Map 2 2
   ST/X 0 1
   ST/Y 5
   WERT 1 2
   ST/Y 6
   WERT 3 4
END

FESTWERTEBLOCK_BIT Flags 2
   WERT 1 0
END
"""
    read = calset.from_dcm(text)
    assert read.entries["Limit"].values == [6500]
    assert read.entries["Long"].values == [1, 2, 3, 4, 5, 6, 7, 8]
    assert read.entries["Map"].values == [1, 3, 2, 4], "[x][y]"
    assert read.skipped == {"Flags": "FESTWERTEBLOCK_BIT"}


@pytest.mark.parametrize(
    "text",
    [
        "FESTWERT A\n   WERT 1\n",
        "KENNLINIE A 2\n   ST/X 1 2\n   WERT 1\nEND\n",
        "FESTWERT A\nEND\n",
    ],
    ids=["no END", "points and values", "no value"],
)
def test_what_cannot_be_read_says_where(text):
    with pytest.raises(calset.DcmError, match="line"):
        calset.from_dcm(text)


def test_comparing_says_what_differs():
    ours, theirs = a_set(), a_set()
    theirs.entries["Limit"].values = [6000]
    theirs.entries["Idle"].axes = ((-20, 0, 50),)
    theirs.entries["Part"].text = "PN-9"
    del theirs.entries["Row"]
    theirs.add(Entry("Extra", VALUE, [1]))
    found = {d.name: d for d in calset.compare(ours, theirs)}
    assert {n: d.what for n, d in found.items()} == {
        "Limit": "values",
        "Idle": "axis",
        "Part": "text",
        "Row": "missing",
        "Extra": "missing",
    }
    assert (found["Limit"].ours, found["Limit"].theirs) == ("6500", "6000")


def test_a_value_through_a_conversion_and_back_is_the_same():
    ours, theirs = CalSet(), CalSet()
    ours.add(Entry("A", VALUE, [0.1 + 0.2]))
    theirs.add(Entry("A", VALUE, [0.3]))
    assert calset.compare(ours, theirs) == []
