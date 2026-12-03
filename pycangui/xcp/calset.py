# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Calibration sets: characteristics' values kept in a file, in the DCM format.

DCM (*Datenkonservierung*, from the DAMOS tools) is plain text that every
calibration tool reads and writes, one block per characteristic, its values
physical -- after conversion -- so that a set is read by people too::

    KONSERVIERUNG_FORMAT 2.0

    FESTWERT SpeedLimit
       LANGNAME "Maximum engine speed"
       EINHEIT_W "rpm"
       WERT 6500
    END

    KENNLINIE IdleCurve 4
       EINHEIT_X "degC"
       EINHEIT_W "rpm"
       ST/X   -20   0   40   90
       WERT  1200 1000 850  800
    END

The blocks read and written here: FESTWERT (one value, or ``TEXT`` for a
named one), FESTWERTEBLOCK (an array, ``n @ m`` for rows of them),
KENNLINIE and KENNFELD (a curve and a map, with FEST- for fixed axes and
GRUPPEN- for shared ones, whose names follow ``*SSTX``/``*SSTY``),
STUETZSTELLENVERTEILUNG (a shared axis) and TEXTSTRING (text). Others --
the bit-coded ones, the rarer data types -- are skipped and said to be.

Nothing here talks to an ECU: a :class:`CalSet` is filled by the manager
from one, or from a file, and compared with another.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

#: What each kind of entry is, as the A2L would have it.
VALUE = "VALUE"
TEXT = "TEXT"
ARRAY = "ARRAY"
CURVE = "CURVE"
MAP = "MAP"
AXIS = "AXIS"

#: The DCM keyword for each kind of entry, and for a curve and a map, by how
#: their axes are kept: in the record, fixed, or shared.
_CURVES = {"": "KENNLINIE", "FIX": "FESTKENNLINIE", "COM": "GRUPPENKENNLINIE"}
_MAPS = {"": "KENNFELD", "FIX": "FESTKENNFELD", "COM": "GRUPPENKENNFELD"}
_KINDS = {
    "FESTWERT": VALUE,
    "FESTWERTEBLOCK": ARRAY,
    "TEXTSTRING": TEXT,
    "STUETZSTELLENVERTEILUNG": AXIS,
    **{k: CURVE for k in _CURVES.values()},
    **{k: MAP for k in _MAPS.values()},
}

#: Values on one WERT line in a file written here, as the tools write them.
PER_LINE = 6

#: How close two values must be to be the same: a file keeps ten
#: significant figures, and a conversion back and forth loses a little.
REL_TOLERANCE = 1e-6
ABS_TOLERANCE = 1e-9


@dataclass
class Entry:
    """One characteristic's values, physical.

    ``values`` are in the order the A2L's elements are: an array's as
    stored, a map's with its X index the slower, ``[x][y]``. ``sizes`` are
    the array's, slowest first, or ``(n,)`` for a curve, ``(nx, ny)`` for a
    map. A value with a name for it (a verbal conversion) has ``text`` too.
    """

    name: str
    kind: str
    values: list[float] = field(default_factory=list)
    sizes: tuple[int, ...] = ()
    #: A curve's or a map's axis points, X then Y, physical.
    axes: tuple[tuple[float, ...], ...] = ()
    #: How each axis is kept: "" in the record, "FIX" or "COM"; and a shared
    #: one's AXIS_PTS name.
    axis_kinds: tuple[str, ...] = ()
    axis_names: tuple[str, ...] = ()
    #: Text: a TEXTSTRING's, or a value's name (FESTWERT ... TEXT "Run").
    text: str = ""
    unit: str = ""
    axis_units: tuple[str, ...] = ()
    description: str = ""


@dataclass
class CalSet:
    entries: dict[str, Entry] = field(default_factory=dict)
    #: Blocks in a file read that are not read here, by name: their kind.
    skipped: dict[str, str] = field(default_factory=dict)

    def add(self, entry: Entry) -> None:
        self.entries[entry.name] = entry


@dataclass
class Difference:
    """A characteristic that is not the same in two sets: ``ours`` and
    ``theirs`` as shown, ``what`` differs (values, axis, size, missing)."""

    name: str
    what: str
    ours: str
    theirs: str


# --- writing ---------------------------------------------------------------------------
def number(value: float) -> str:
    """A value as a DCM file has it: ten significant figures, no more."""
    if not math.isfinite(value):
        return "0"
    text = f"{value:.10g}"
    return "0" if text == "-0" else text


def _quoted(text: str) -> str:
    return '"' + text.replace('"', "'") + '"'


def _lines(keyword: str, values) -> list[str]:
    """``WERT 1 2 3``, broken over as many lines as it takes."""
    shown = [number(v) for v in values]
    return [
        f"   {keyword} " + " ".join(shown[at : at + PER_LINE])
        for at in range(0, len(shown), PER_LINE)
    ] or [f"   {keyword}"]


def to_dcm(calset: CalSet, comment: str = "") -> str:
    out = []
    for line in comment.splitlines():
        out.append(f"* {line}")
    out += ["", "KONSERVIERUNG_FORMAT 2.0", ""]
    for entry in calset.entries.values():
        out += _block(entry)
        out.append("")
    return "\n".join(out)


def _block(e: Entry) -> list[str]:
    head = []
    if e.description:
        head.append(f"   LANGNAME {_quoted(e.description)}")
    units = {}
    if e.kind in (CURVE, MAP, AXIS):
        for letter, unit in zip("XY", e.axis_units, strict=False):
            if unit:
                units[letter] = unit
    for letter, unit in units.items():
        head.append(f"   EINHEIT_{letter} {_quoted(unit)}")
    if e.unit and e.kind != AXIS:
        head.append(f"   EINHEIT_W {_quoted(e.unit)}")
    if e.kind == VALUE:
        body = [f"   TEXT {_quoted(e.text)}"] if e.text else _lines("WERT", e.values)
        return [f"FESTWERT {e.name}", *head, *body, "END"]
    if e.kind == TEXT:
        return [f"TEXTSTRING {e.name}", *head, f"   TEXT {_quoted(e.text)}", "END"]
    if e.kind == ARRAY:
        if len(e.sizes) == 2:
            rows, columns = e.sizes
            body = [
                line
                for row in range(rows)
                for line in _lines("WERT", e.values[row * columns : (row + 1) * columns])
            ]
            return [f"FESTWERTEBLOCK {e.name} {columns} @ {rows}", *head, *body, "END"]
        return [f"FESTWERTEBLOCK {e.name} {len(e.values)}", *head, *_lines("WERT", e.values), "END"]
    if e.kind == AXIS:
        return [
            f"STUETZSTELLENVERTEILUNG {e.name} {len(e.values)}",
            *head,
            *_lines("ST/X", e.values),
            "END",
        ]
    shared = [
        f"*SST{letter} {name}"
        for letter, kind, name in zip("XY", e.axis_kinds, e.axis_names, strict=False)
        if kind == "COM" and name
    ]
    how = _how(e.axis_kinds)
    if e.kind == CURVE:
        return [
            f"{_CURVES[how]} {e.name} {len(e.values)}",
            *head,
            *_lines("ST/X", e.axes[0] if e.axes else ()),
            *_lines("WERT", e.values),
            *shared,
            "END",
        ]
    nx, ny = e.sizes
    x, y = (*e.axes, (), ())[:2]
    body = _lines("ST/X", x)
    for j in range(ny):
        body.append(f"   ST/Y {number(y[j])}" if j < len(y) else "   ST/Y 0")
        body += _lines("WERT", [e.values[i * ny + j] for i in range(nx)])
    return [f"{_MAPS[how]} {e.name} {nx} {ny}", *head, *body, *shared, "END"]


def _how(kinds: tuple[str, ...]) -> str:
    """The keyword's prefix: GRUPPEN- where an axis is shared, FEST- where all
    are fixed, otherwise plain."""
    if "COM" in kinds:
        return "COM"
    if kinds and all(k == "FIX" for k in kinds):
        return "FIX"
    return ""


# --- reading ---------------------------------------------------------------------------
_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|(\S+)')


class DcmError(ValueError):
    pass


def from_dcm(text: str) -> CalSet:
    """A DCM file's characteristics. A block not read here is skipped, and
    named in ``skipped``; a block that cannot be made sense of is an error,
    with its line."""
    calset = CalSet()
    lines = text.splitlines()
    at = 0
    while at < len(lines):
        words = _words(lines[at])
        at += 1
        if not words or words[0] == "KONSERVIERUNG_FORMAT" or words[0].startswith("FUNKTIONEN"):
            if words and words[0] == "FUNKTIONEN":
                at = _skip_to_end(lines, at)
            continue
        keyword, *rest = words
        if not rest:
            continue  # a stray word between blocks
        start = at
        body = []
        while at < len(lines):
            line = lines[at]
            at += 1
            if _words(line)[:1] == ["END"]:
                break
            body.append(line)
        else:
            raise DcmError(f"line {start}: {keyword} {rest[0]} has no END")
        kind = _KINDS.get(keyword)
        if kind is None:
            calset.skipped[rest[0]] = keyword
            continue
        try:
            calset.add(_entry(keyword, kind, rest, body))
        except (ValueError, IndexError) as exc:
            raise DcmError(f"line {start}: {keyword} {rest[0]}: {exc}") from None
    return calset


def _words(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped or (stripped.startswith("*") and not stripped.startswith("*SST")):
        return []
    return [q if w == "" else w for q, w in _TOKEN.findall(stripped)]


def _skip_to_end(lines: list[str], at: int) -> int:
    while at < len(lines) and _words(lines[at])[:1] != ["END"]:
        at += 1
    return at + 1


def _entry(keyword: str, kind: str, head: list[str], body: list[str]) -> Entry:
    entry = Entry(head[0], kind)
    sizes = [int(w) for w in head[1:] if w != "@"]
    values: list[float] = []
    x: list[float] = []
    y: list[float] = []
    units = {"X": "", "Y": ""}
    names = {"X": "", "Y": ""}
    for line in body:
        words = _words(line)
        if not words:
            continue
        key, args = words[0], words[1:]
        if key == "WERT":
            values += [float(a) for a in args]
        elif key == "ST/X":
            x += [float(a) for a in args]
        elif key == "ST/Y":
            y += [float(a) for a in args]
        elif key == "TEXT":
            entry.text = args[0] if args else ""
        elif key == "LANGNAME":
            entry.description = args[0] if args else ""
        elif key == "EINHEIT_W":
            entry.unit = args[0] if args else ""
        elif key in ("EINHEIT_X", "EINHEIT_Y"):
            units[key[-1]] = args[0] if args else ""
        elif key in ("*SSTX", "*SSTY"):
            names[key[-1]] = args[0] if args else ""
    entry.axis_units = (units["X"], units["Y"])
    if kind == VALUE:
        entry.values = values[:1]
        if not values and not entry.text:
            raise ValueError("no WERT or TEXT")
    elif kind == ARRAY:
        entry.values = values
        if len(sizes) == 2:
            columns, rows = sizes
            entry.sizes = (rows, columns)
        else:
            entry.sizes = (len(values),)
        if math.prod(entry.sizes) != len(values):
            raise ValueError(f"{len(values)} values where it says {' by '.join(map(str, sizes))}")
    elif kind == AXIS:
        entry.values = x
        entry.sizes = (len(x),)
        entry.axis_units = (units["X"] or entry.unit, "")
    elif kind == CURVE:
        entry.values, entry.axes, entry.sizes = values, (tuple(x),), (len(values),)
        how = (
            "COM" if keyword.startswith("GRUPPEN") else "FIX" if keyword.startswith("FEST") else ""
        )
        entry.axis_kinds, entry.axis_names = (how,), (names["X"],)
        if len(x) != len(values):
            raise ValueError(f"{len(x)} axis points and {len(values)} values")
    elif kind == MAP:
        nx, ny = sizes[:2]
        if len(values) != nx * ny or len(x) != nx or len(y) != ny:
            raise ValueError(f"not {nx} by {ny} values with their axes")
        # The file has a row of X for each Y; the entry, [x][y].
        entry.values = [values[j * nx + i] for i in range(nx) for j in range(ny)]
        entry.axes, entry.sizes = (tuple(x), tuple(y)), (nx, ny)
        how = (
            "COM" if keyword.startswith("GRUPPEN") else "FIX" if keyword.startswith("FEST") else ""
        )
        entry.axis_kinds, entry.axis_names = (how, how), (names["X"], names["Y"])
    return entry


# --- comparing -------------------------------------------------------------------------
def same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=REL_TOLERANCE, abs_tol=ABS_TOLERANCE)


def compare(ours: CalSet, theirs: CalSet) -> list[Difference]:
    """What differs between two sets, in ours' order then theirs' extra ones."""
    found = []
    for name, a in ours.entries.items():
        b = theirs.entries.get(name)
        if b is None:
            found.append(Difference(name, "missing", _shown(a), ""))
        elif (what := _differs(a, b)) is not None:
            found.append(Difference(name, what, _shown(a), _shown(b)))
    for name, b in theirs.entries.items():
        if name not in ours.entries:
            found.append(Difference(name, "missing", "", _shown(b)))
    return found


def _differs(a: Entry, b: Entry) -> str | None:
    if a.kind == TEXT or b.kind == TEXT or (a.text and b.text):
        # A named value is kept by its name alone: FESTWERT ... TEXT "Run".
        return None if a.text == b.text else "text"
    if (a.sizes and b.sizes and a.sizes != b.sizes) or len(a.values) != len(b.values):
        return "size"
    if any(not same(p, q) for p, q in zip(a.values, b.values, strict=True)):
        return "values"
    for p, q in zip(a.axes, b.axes, strict=False):
        if len(p) != len(q) or any(not same(i, j) for i, j in zip(p, q, strict=True)):
            return "axis"
    return None


def _shown(e: Entry, most: int = 6) -> str:
    if e.kind == TEXT or (e.kind == VALUE and e.text):
        return repr(e.text) if e.kind == TEXT else e.text
    shown = " ".join(number(v) for v in e.values[:most])
    return shown + (f" ... ({len(e.values)} values)" if len(e.values) > most else "")
