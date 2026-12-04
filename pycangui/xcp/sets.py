# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Calibration sets against an ECU: characteristics read into a
:class:`~pycangui.xcp.calset.CalSet`, and a set written back.

Run on the manager's worker, one call for a whole set, through the same
reads and writes as one value at a time -- conversions, bit masks, byte
order and address extensions included. A table's number of points, where
the ECU keeps it, is read first, as opening the table does.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from pycangui.core import named_values
from pycangui.xcp.a2l import AXIS_PTS, CUBOID, Parameter
from pycangui.xcp.calset import ARRAY, AXIS, CURVE, MAP, TEXT, VALUE, CalSet, Entry, same

if TYPE_CHECKING:
    from pycangui.xcp.manager import XcpManager

#: How each kind of axis is kept, as a set says it.
#: A CURVE_AXIS's or RES_AXIS's places along the table are fixed as a
#: FIX_AXIS's points are: the slave keeps none.
_AXIS_KINDS = {
    "STD_AXIS": "",
    "FIX_AXIS": "FIX",
    "COM_AXIS": "COM",
    "CURVE_AXIS": "FIX",
    "RES_AXIS": "FIX",
}

#: Called after each characteristic with how many are done and of how many.
Step = Callable[[int, int], None]


def read_set(m: XcpManager, names: list[str], step: Step | None = None) -> tuple[CalSet, dict]:
    """The characteristics named, read from the ECU; and those that could not
    be, with why."""
    found, failed = CalSet(), {}
    for done, name in enumerate(names, 1):
        param = m.a2l.find(name)
        try:
            if param is None:
                raise ValueError("not in the A2L")
            if not param.readable:
                raise ValueError(param.unreadable)
            found.add(read_entry(m, param))
        except TimeoutError:
            failed[name] = "timeout"
        except Exception as exc:  # the rest of the set is still read
            failed[name] = str(exc) or type(exc).__name__
        if step is not None:
            step(done, len(names))
    return found, failed


def read_entry(m: XcpManager, param: Parameter) -> Entry:
    e = Entry(param.name, VALUE, unit=param.unit, description=param.description)
    if param.is_text:
        data = m.engine.read(param.address, param.length, **_space(param))
        e.kind, e.text, e.unit = TEXT, data.split(b"\x00", 1)[0].decode("latin-1"), ""
        return e
    if param.is_table:
        return _read_table(m, param, e)
    if param.is_array:
        e.kind = ARRAY
        e.values = [m._read_value(each) for each in m.a2l.elements(param)]
        e.sizes = param.sizes if len(param.sizes) <= 2 else (len(e.values),)
        return e
    phys = m._read_value(param)
    e.values = [phys]
    if param.choices and (name := param.choices.get(int(phys))) and phys == int(phys):
        e.text = str(name)
    return e


def _read_table(m: XcpManager, param: Parameter, e: Entry) -> Entry:
    if param.shape == CUBOID:
        raise ValueError("a DCM file has no block for a three-dimensional map")
    table = m._resolved(param)
    if not table.readable:
        raise ValueError(table.unreadable)
    if table.shape == AXIS_PTS:
        e.kind = AXIS
        e.values = [phys for _each, phys in m._read_values(table)]
        e.sizes, e.axis_units, e.unit = (len(e.values),), (table.unit,), ""
        return e
    e.kind = CURVE if len(table.axes) == 1 else MAP
    e.values = [phys for _each, phys in m._read_values(table)]
    e.sizes = tuple(table.sizes) or (len(e.values),)
    e.axes = tuple(_points(m, axis) for axis in table.axes)
    e.axis_kinds = tuple(_AXIS_KINDS.get(a.attribute, "") for a in table.axes)
    e.axis_names = tuple(a.points if a.attribute == "COM_AXIS" else "" for a in table.axes)
    e.axis_units = tuple(a.unit for a in table.axes)
    return e


def _points(m: XcpManager, axis) -> tuple[float, ...]:
    if axis.fixed:
        convert = axis.conversion.to_phys if axis.conversion is not None else float
        return tuple(convert(raw) for raw in axis.fixed)
    holder = m.a2l.find(axis.points) if axis.points else None
    if holder is None:
        return ()
    return tuple(phys for _each, phys in m._read_values(holder))


def write_set(
    m: XcpManager, calset: CalSet, step: Step | None = None, beyond_limits: bool = False
) -> tuple[list[str], dict[str, str]]:
    """Every characteristic in the set that the A2L has written to the ECU,
    shared axes first, since the curves and maps that use them are laid out
    by them. The names written, and those not, with why."""
    entries = sorted(calset.entries.values(), key=lambda e: e.kind != AXIS)
    written, skipped = [], {}
    for done, entry in enumerate(entries, 1):
        param = m.a2l.find(entry.name)
        try:
            why = _why_not(param, entry)
            if not why:
                why = write_entry(m, param, entry, beyond_limits)
        except TimeoutError:
            why = "timeout"
        except Exception as exc:  # the rest of the set is still written
            why = str(exc) or type(exc).__name__
        if why:
            skipped[entry.name] = why
        else:
            written.append(entry.name)
        if step is not None:
            step(done, len(entries))
    return written, skipped


def _why_not(param: Parameter | None, entry: Entry) -> str:
    if param is None:
        return "not in the A2L"
    if not param.readable:
        return param.unreadable
    # Not ``writable``, which is one value typed in: a set writes a whole
    # curve, map or array, element by element.
    if param.kind != "CHARACTERISTIC" or param.read_only:
        return "not a writable characteristic"
    expected = {TEXT: param.is_text, ARRAY: param.is_array and not param.is_table}
    if entry.kind in (CURVE, MAP, AXIS):
        expected[entry.kind] = param.is_table
    if entry.kind in expected and not expected[entry.kind]:
        return f"the set has it as {entry.kind.lower()}, and the A2L does not"
    return ""


def write_entry(m: XcpManager, param: Parameter, entry: Entry, beyond_limits: bool) -> str:
    """One characteristic written from a set; why not, or ""."""
    if entry.kind == TEXT:
        data = entry.text.encode("latin-1", errors="replace")
        if len(data) > param.length:
            return f"{len(data)} characters, and it holds {param.length}"
        m.engine.write(param.address, data.ljust(param.length, b"\x00"), **_space(param))
        return ""
    if entry.kind == VALUE:
        if entry.text:
            phys = float(named_values.plain(entry.text, param.choices))
        elif entry.values:
            phys = entry.values[0]
        else:
            return "no value in the set"
        if not beyond_limits and (why := _outside(param, [phys])):
            return why
        m._write_phys(param, phys)
        return ""
    if entry.kind == ARRAY:
        elements = m.a2l.elements(param)
        if len(elements) != len(entry.values):
            return f"{len(entry.values)} values in the set, and it has {len(elements)}"
        if not beyond_limits and (why := _outside(param, entry.values)):
            return why
        for each, phys in zip(elements, entry.values, strict=True):
            m._write_phys(each, phys)
        return ""
    return _write_table(m, param, entry, beyond_limits)


def _write_table(m: XcpManager, param: Parameter, entry: Entry, beyond_limits: bool) -> str:
    table = m._resolved(param)
    if not table.readable:
        return table.unreadable
    elements = m.a2l.elements(table) or [table]
    if entry.kind == AXIS:
        if len(elements) != len(entry.values):
            return f"{len(entry.values)} points in the set, and it has {len(elements)}"
        for each, phys in zip(elements, entry.values, strict=True):
            m._write_phys(each, phys)
        return ""
    if len(elements) != len(entry.values) or len(table.axes) != len(entry.axes):
        shape = " by ".join(str(s) for s in table.sizes)
        return f"{' by '.join(map(str, entry.sizes))} in the set, and it is {shape}"
    if not beyond_limits and (why := _outside(table, entry.values)):
        return why
    # Its own axis points, kept in its record, go with it; a shared axis is
    # its own entry, and a fixed one cannot change -- so either must already
    # be what the set says, or the values would be against other points.
    own = []
    for axis, points in zip(table.axes, entry.axes, strict=True):
        holder = m.a2l.find(axis.points) if axis.points else None
        if axis.attribute == "STD_AXIS" and holder is not None:
            each = m.a2l.elements(holder) or [holder]
            if len(each) != len(points):
                return f"its {axis.letter} axis has {len(each)} points, and the set {len(points)}"
            own += list(zip(each, points, strict=True))
        elif (now := _points(m, axis)) and any(
            not same(a, b) for a, b in zip(now, points, strict=False)
        ):
            kind = "shared" if axis.attribute == "COM_AXIS" else "fixed"
            return f"its {kind} {axis.letter} axis is not the set's"
    for each, phys in own:
        m._write_phys(each, phys)
    for each, phys in zip(elements, entry.values, strict=True):
        m._write_phys(each, phys)
    return ""


def _outside(param: Parameter, values: list[float]) -> str:
    """Why values are refused: outside the A2L's limits, or ""."""
    low, high = param.lower, param.upper
    if low is None or high is None or low >= high:
        return ""
    for phys in values:
        if not low - 1e-9 <= phys <= high + 1e-9:
            return f"{phys:g} is outside the A2L's limits, {low:g} to {high:g}"
    return ""


def _space(param) -> dict:
    return {"extension": param.extension} if param.extension else {}
