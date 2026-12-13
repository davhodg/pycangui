# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""CANopen settings: what is set once, rather than done.

The CANopen pane is for doing things to nodes -- NMT, SYNC, reading and
writing -- and every setting put beside those made them harder to find. So
what is set once and left alone lives on a dialog of its own, in two halves:
what applies to every node, and what applies to one.

Kept in the workspace, because a product's nodes are configured the way that
product is, not the way the last one was.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pycangui.canopen import node_ids
from pycangui.canopen.manager import (
    DEFAULT_BOOT_SETTLE_MS,
    DEFAULT_SDO_RETRIES,
    DEFAULT_SDO_TIMEOUT_S,
    MAX_BOOT_SETTLE_MS,
    MAX_SYNC_OVERFLOW,
    MIN_SYNC_OVERFLOW,
    SDO_REQUEST_BASE,
    SDO_RESPONSE_BASE,
)
from pycangui.core.context import Context
from pycangui.ui import fonts, icons, messages
from pycangui.ui.dialog import Contents, Dialog

TIMEOUT_KEY = "canopen.sdo_timeout_ms"
RETRIES_KEY = "canopen.sdo_retries"
CHANNELS_KEY = "canopen.sdo_channels"
HEARTBEATS_KEY = "canopen.heartbeat_timeouts"
SYNC_KEY = "canopen.sync_period_ms"
SYNC_COUNTER_KEY = "canopen.sync_counter_overflow"
IDENTIFY_KEY = "canopen.identify_automatically"
BOOT_SETTLE_KEY = "canopen.boot_settle_ms"
DOMAINS_KEY = "canopen.read_domain_objects"
READ_PDOS_KEY = "canopen.read_pdo_config"
TIME_PERIOD_KEY = "canopen.time_period_s"
TIME_LOCAL_KEY = "canopen.time_local"
NODE_IDS_KEY = "canopen.node_ids"
DEFAULT_TIME_S = 10
MAX_TIME_S = 3600

#: How often SYNC goes out while it is switched on. A rate, which is a
#: settled choice about a bus, rather than something to decide each time
#: the button is pressed.
DEFAULT_SYNC_MS = 100
MIN_SYNC_MS = 1
MAX_SYNC_MS = 60000

MIN_TIMEOUT_MS = 10
MAX_TIMEOUT_MS = 60000
MAX_RETRIES = 5
#: CANopen's own identifiers are 11-bit.
MAX_COB_ID = 0x7FF
#: A heartbeat timeout shorter than this would call a node lost between two
#: frames of an ordinary bus; longer than an hour is no longer watching it.
MIN_HEARTBEAT_MS = 100
MAX_HEARTBEAT_MS = 3_600_000

NODE, REQUEST, RESPONSE, HEARTBEAT = range(4)
COLUMNS = ("Node", "SDO request", "SDO response", "Heartbeat timeout")

SYNC_TIP = (
    "How often SYNC (0x080) goes out while the button on the pane is on.\n"
    "It belongs here rather than beside the button: it is a fact about the\n"
    "bus, agreed once, not a decision to take every time synchronous PDOs\n"
    "are wanted."
)
SYNC_COUNTER_TIP = (
    "Leave at none unless the devices use a SYNC counter.\n"
    "\n"
    "Otherwise the same number as their object 0x1019, the synchronous\n"
    "counter overflow value: SYNC then carries one byte counting 1 to that\n"
    "number and round again, which is what a PDO's SYNC start value refers\n"
    "to. A device set up with a counter expects that byte."
)
IDENTIFY_TIP = (
    "Read 0x1018 and 0x1000 from a node the first time it is heard, which\n"
    "is what matches an EDS to it and what names it in the list.\n"
    "\n"
    "Five SDO uploads as the row appears. With Read the PDO configuration\n"
    "off as well, nothing goes out unless you ask for it, which is what\n"
    "watching somebody else's live machine wants. The cost is that a new\n"
    "node stays Node <id> with no EDS until Identify or Load EDS is pressed."
)
NODE_IDS_TIP = (
    "The node ids whose heartbeats make a node, as 1-20 or 1-10, 32.\n"
    "\n"
    "1-127, every one, unless something else on the bus uses identifiers\n"
    "CANopen reserves for heartbeats (0x701 to 0x77F): its frames are then\n"
    "not taken for nodes, listed, identified or named in the trace. A node\n"
    "added by hand is heard whatever this says."
)
BOOT_SETTLE_TIP = (
    "How long after a node's boot-up pycangui waits before its own reads\n"
    "of that node: Identify, and reading the PDO configuration again.\n"
    "\n"
    "CiA 301 allows SDO as soon as the boot-up is sent, so the default is\n"
    "not to wait. Some devices send it before their application answers,\n"
    "and the first reads then time out. What you ask for by hand is never\n"
    "held back."
)
READ_PDOS_TIP = (
    "Read each node's PDO configuration from it once its EDS is loaded: both\n"
    "directions, its emergency COB-ID (0x1014) and its heartbeat time\n"
    "(0x1017). Read again when it sends a boot-up, and after a write of\n"
    "pycangui's own that changes a mapping. The EDS's are only what the\n"
    "device ships with; this is how the node is set up.\n"
    "\n"
    "Off, nothing is read without asking: the EDS's mapping is shown and\n"
    "decoded by until Read PDO config is pressed. For a node that sends a\n"
    "boot-up from its bootloader, which has no PDOs to read."
)
TIME_TIP = (
    "How often the TIME producer sends it. TIME (0x100) tells every node the\n"
    "date and time, for devices that keep a clock: the pane's TIME tick\n"
    "sends it at this period, and Send TIME sends it once."
)
TIME_ZONE_TIP = (
    "CiA 301 does not say whose midnight TIME counts from. Local time is\n"
    "what a device showing its clock to somebody usually wants; UTC is what\n"
    "one logging events for comparison across sites usually wants."
)
DOMAINS_TIP = (
    "Include DOMAIN objects -- blocks of bytes of any length -- when Read all\n"
    "reads the object dictionary and when Save DCF reads the node, so that a\n"
    "block a device keeps is read, saved and applied with everything else.\n"
    "\n"
    "A large one is many frames, so it takes that much longer. Untick it to\n"
    "leave them out; one can still be read by double-clicking it."
)
TIMEOUT_TIP = (
    "How long to wait for a node to answer each SDO request, for every SDO\n"
    "pycangui sends. 300 ms is the canopen library's own default."
)
RETRIES_TIP = "How many more times to ask when a node does not answer in time."
HEARTBEAT_TIP = (
    "In milliseconds: how long without a heartbeat before this node is called\n"
    "lost. Blank works it out, from the producer time in 0x1017 or the\n"
    "heartbeats the node actually sends, as three of them."
)
PER_NODE_NOTE = (
    "Only for a node that needs something other than what pycangui works out: "
    "an SDO server off the channel CiA 301 predefines (requests to 0x600 + node, "
    "answers on 0x580 + node), or a heartbeat timeout of its own. Leave the "
    "COB-IDs as they are and the timeout blank for whichever does not apply."
)


def predefined(node_id: int) -> tuple[int, int]:
    return SDO_REQUEST_BASE + node_id, SDO_RESPONSE_BASE + node_id


@dataclass
class CanopenSettings:
    timeout_ms: float = DEFAULT_SDO_TIMEOUT_S * 1000
    retries: int = DEFAULT_SDO_RETRIES
    #: node -> (request, response), for the nodes off the predefined channel only.
    channels: dict[int, tuple[int, int]] = field(default_factory=dict)
    #: node -> milliseconds, for the nodes whose timeout is not worked out.
    heartbeat_timeouts: dict[int, float] = field(default_factory=dict)
    sync_period_ms: float = DEFAULT_SYNC_MS
    #: The devices' 0x1019: 0 for a SYNC with no counter, or 2 to 240.
    sync_counter_overflow: int = 0
    #: Whether a node is asked who it is as soon as it is heard. On, because
    #: an EDS is matched from the answer and nothing else would match one.
    identify: bool = True
    #: How long pycangui's own reads of a node wait after its boot-up.
    boot_settle_ms: float = DEFAULT_BOOT_SETTLE_MS
    #: Whether Read all and Save DCF read DOMAIN objects with the rest.
    read_domains: bool = True
    #: Whether a node's PDO configuration is read from it without asking.
    read_pdos: bool = True
    #: Whether the pane shows TIME at all, how often the producer sends it,
    #: and whether it is local time or UTC.
    time_period_s: float = DEFAULT_TIME_S
    time_local: bool = True
    #: Whose heartbeats make a node.
    node_ids: frozenset[int] = node_ids.ALL


def why_not(node_id: int, request: int, response: int) -> str:
    """Why this channel will not do, or "" if it will."""
    if not 1 <= node_id <= 127:
        return f"node {node_id} is not a node id (1 to 127)"
    for name, cob_id in (("request", request), ("response", response)):
        if not 1 <= cob_id <= MAX_COB_ID:
            return f"node {node_id}: the {name} COB-ID 0x{cob_id:X} is not an 11-bit identifier"
    if request == response:
        return f"node {node_id}: a request and its answer cannot share 0x{request:03X}"
    return ""


def why_not_heartbeat(node_id: int, milliseconds: float) -> str:
    """Why this heartbeat timeout will not do, or "" if it will."""
    if not 1 <= node_id <= 127:
        return f"node {node_id} is not a node id (1 to 127)"
    if not MIN_HEARTBEAT_MS <= milliseconds <= MAX_HEARTBEAT_MS:
        return (
            f"node {node_id}: a heartbeat timeout of {milliseconds:g} ms is outside "
            f"{MIN_HEARTBEAT_MS} ms to {MAX_HEARTBEAT_MS // 60000} minutes"
        )
    return ""


def sync_overflow(value: int) -> int:
    """A value 0x1019 can hold: none, or 2 to 240. 1 is not a counter."""
    if value < MIN_SYNC_OVERFLOW:
        return 0
    return min(value, MAX_SYNC_OVERFLOW)


def _integer(value) -> int | None:
    try:
        return int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        return None


def _milliseconds(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _cob_id(text: str) -> int | None:
    """Hex, with or without its 0x, because that is how a COB-ID is written."""
    text = text.strip().lower()
    try:
        return int(text[2:] if text.startswith("0x") else text, 16)
    except ValueError:
        return None


def load(ctx: Context) -> CanopenSettings:
    """What the workspace says, forgiving a hand-edited settings.json.

    A bad entry costs that entry: a typo in one node's channel should not take
    the timeout, or every other node's settings, with it.
    """
    out = CanopenSettings()
    if (timeout := _milliseconds(ctx.settings.get(TIMEOUT_KEY))) is not None:
        out.timeout_ms = min(max(timeout, MIN_TIMEOUT_MS), MAX_TIMEOUT_MS)
    if (retries := _integer(ctx.settings.get(RETRIES_KEY))) is not None:
        out.retries = min(max(retries, 0), MAX_RETRIES)
    if (sync := _milliseconds(ctx.settings.get(SYNC_KEY))) is not None:
        out.sync_period_ms = min(max(sync, MIN_SYNC_MS), MAX_SYNC_MS)
    if (overflow := _integer(ctx.settings.get(SYNC_COUNTER_KEY))) is not None:
        out.sync_counter_overflow = sync_overflow(overflow)
    out.identify = bool(ctx.settings.get(IDENTIFY_KEY, True))
    if (settle := _milliseconds(ctx.settings.get(BOOT_SETTLE_KEY))) is not None:
        out.boot_settle_ms = min(max(settle, 0), MAX_BOOT_SETTLE_MS)
    out.read_domains = bool(ctx.settings.get(DOMAINS_KEY, True))
    out.read_pdos = bool(ctx.settings.get(READ_PDOS_KEY, True))
    if (period := _milliseconds(ctx.settings.get(TIME_PERIOD_KEY))) is not None:
        out.time_period_s = min(max(period, 1), MAX_TIME_S)
    out.time_local = bool(ctx.settings.get(TIME_LOCAL_KEY, True))
    try:
        out.node_ids = node_ids.parse(str(ctx.settings.get(NODE_IDS_KEY, "1-127")))
    except ValueError:
        pass  # every id, rather than none
    saved = ctx.settings.get(CHANNELS_KEY, {})
    if isinstance(saved, dict):
        for node, pair in saved.items():
            node_id = _integer(node)
            if node_id is None or not isinstance(pair, dict):
                continue
            request, response = _integer(pair.get("request")), _integer(pair.get("response"))
            if request is None or response is None or why_not(node_id, request, response):
                continue
            out.channels[node_id] = (request, response)
    saved = ctx.settings.get(HEARTBEATS_KEY, {})
    if isinstance(saved, dict):
        for node, value in saved.items():
            node_id, milliseconds = _integer(node), _milliseconds(value)
            if node_id is None or milliseconds is None or why_not_heartbeat(node_id, milliseconds):
                continue
            out.heartbeat_timeouts[node_id] = milliseconds
    return out


def save(ctx: Context, settings: CanopenSettings) -> None:
    ctx.settings.set(TIMEOUT_KEY, settings.timeout_ms)
    ctx.settings.set(RETRIES_KEY, settings.retries)
    ctx.settings.set(SYNC_KEY, settings.sync_period_ms)
    ctx.settings.set(SYNC_COUNTER_KEY, settings.sync_counter_overflow)
    ctx.settings.set(IDENTIFY_KEY, settings.identify)
    ctx.settings.set(BOOT_SETTLE_KEY, settings.boot_settle_ms)
    ctx.settings.set(DOMAINS_KEY, settings.read_domains)
    ctx.settings.set(READ_PDOS_KEY, settings.read_pdos)
    ctx.settings.set(TIME_PERIOD_KEY, settings.time_period_s)
    ctx.settings.set(TIME_LOCAL_KEY, settings.time_local)
    ctx.settings.set(NODE_IDS_KEY, node_ids.text(settings.node_ids))
    # In hex, the way a COB-ID is spoken, so the file reads as the dialog does.
    ctx.settings.set(
        CHANNELS_KEY,
        {
            str(node_id): {"request": f"0x{request:03X}", "response": f"0x{response:03X}"}
            for node_id, (request, response) in sorted(settings.channels.items())
        },
    )
    ctx.settings.set(
        HEARTBEATS_KEY,
        {
            str(node_id): int(ms) if float(ms).is_integer() else ms
            for node_id, ms in sorted(settings.heartbeat_timeouts.items())
        },
    )


def _on_off(on: bool) -> str:
    return "on" if on else "off"


def _counter(overflow: int) -> str:
    return f"1 to {overflow}" if overflow else "none"


def _channel(node_id: int, channels: dict[int, tuple[int, int]]) -> str:
    request, response = channels.get(node_id, predefined(node_id))
    return f"0x{request:03X}/0x{response:03X}"


def _heartbeat(node_id: int, timeouts: dict[int, float]) -> str:
    return f"{timeouts[node_id]:g} ms" if node_id in timeouts else "worked out"


#: Each setting that is one value: its field, what to call it, how to show it.
_SHOWN = (
    ("timeout_ms", "SDO timeout", lambda v: f"{v:g} ms"),
    ("retries", "SDO retries", str),
    ("sync_period_ms", "SYNC period", lambda v: f"{v:g} ms"),
    ("sync_counter_overflow", "SYNC counter", _counter),
    ("identify", "identify new nodes", _on_off),
    ("boot_settle_ms", "wait after boot-up", lambda v: f"{v:g} ms"),
    ("node_ids", "node ids", node_ids.text),
    ("read_domains", "read DOMAIN objects", _on_off),
    ("read_pdos", "read the PDO configuration", _on_off),
    ("time_period_s", "TIME period", lambda v: f"{v:g} s"),
    ("time_local", "TIME as", lambda v: "local time" if v else "UTC"),
)
SYNC_FIELDS = ("sync_period_ms", "sync_counter_overflow")
TIME_FIELDS = ("time_period_s", "time_local")


def changes(old: CanopenSettings, new: CanopenSettings) -> list[str]:
    """What OK changed, one item each: "SYNC period 50 ms (was 100 ms)".

    Only what changed. Every setting on every OK was a paragraph in the Event
    Log that said the same thing each time, and hid the one that was new.
    """
    out = [
        f"{name} {show(getattr(new, attr))} (was {show(getattr(old, attr))})"
        for attr, name, show in _SHOWN
        if getattr(old, attr) != getattr(new, attr)
    ]
    for node_id in sorted({*old.channels, *new.channels}):
        was, now = _channel(node_id, old.channels), _channel(node_id, new.channels)
        if was != now:
            out.append(f"node {node_id} SDO channel {now} (was {was})")
    for node_id in sorted({*old.heartbeat_timeouts, *new.heartbeat_timeouts}):
        was = _heartbeat(node_id, old.heartbeat_timeouts)
        now = _heartbeat(node_id, new.heartbeat_timeouts)
        if was != now:
            out.append(f"node {node_id} heartbeat timeout {now} (was {was})")
    return out


def changed(old: CanopenSettings, new: CanopenSettings, fields) -> bool:
    return any(getattr(old, attr) != getattr(new, attr) for attr in fields)


def apply(manager, settings: CanopenSettings) -> None:
    manager.set_node_ids(settings.node_ids)
    manager.read_domains = settings.read_domains
    manager.read_pdos_when_found = settings.read_pdos
    manager.boot_settle_ms = settings.boot_settle_ms
    manager.set_sdo_timing(settings.timeout_ms / 1000, settings.retries)
    manager.set_sdo_channels(settings.channels)
    manager.set_heartbeat_timeouts(
        {node_id: ms / 1000 for node_id, ms in settings.heartbeat_timeouts.items()}
    )


@dataclass
class _Row:
    node_id: int
    request: int
    response: int
    heartbeat_ms: float | None


class CanopenSettingsDialog(Dialog):
    """Every node's SDO timing, and what one node needs that the rest do not."""

    def __init__(
        self, parent: QWidget | None, settings: CanopenSettings, selected_node: int | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("CANopen settings")
        self.resize(600, 440)
        self._selected = selected_node

        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(MIN_TIMEOUT_MS, MAX_TIMEOUT_MS)
        self.timeout.setDecimals(0)
        self.timeout.setSingleStep(100)
        self.timeout.setSuffix(" ms")
        self.timeout.setValue(settings.timeout_ms)
        self.timeout.setToolTip(TIMEOUT_TIP)
        self.retries = QSpinBox()
        self.retries.setRange(0, MAX_RETRIES)
        self.retries.setValue(settings.retries)
        self.retries.setToolTip(RETRIES_TIP)
        self.sync_period = QDoubleSpinBox()
        self.sync_period.setRange(MIN_SYNC_MS, MAX_SYNC_MS)
        self.sync_period.setDecimals(0)
        self.sync_period.setSingleStep(10)
        self.sync_period.setSuffix(" ms")
        self.sync_period.setValue(settings.sync_period_ms)
        self.sync_period.setToolTip(SYNC_TIP)
        self.sync_counter = QSpinBox()
        # One below the least counter stands for none, so the box cannot
        # hold 1, which 0x1019 does not allow.
        self.sync_counter.setRange(MIN_SYNC_OVERFLOW - 1, MAX_SYNC_OVERFLOW)
        self.sync_counter.setSpecialValueText("none")
        self.sync_counter.setValue(settings.sync_counter_overflow or MIN_SYNC_OVERFLOW - 1)
        self.sync_counter.setToolTip(SYNC_COUNTER_TIP)
        self.identify = QCheckBox("Identify a node when it is first heard")
        self.identify.setChecked(settings.identify)
        self.identify.setToolTip(IDENTIFY_TIP)
        self.boot_settle = QSpinBox()
        self.boot_settle.setRange(0, MAX_BOOT_SETTLE_MS)
        self.boot_settle.setSingleStep(50)
        self.boot_settle.setSuffix(" ms")
        self.boot_settle.setSpecialValueText("no wait")
        self.boot_settle.setValue(int(settings.boot_settle_ms))
        self.boot_settle.setToolTip(BOOT_SETTLE_TIP)
        self.boot_settle.setMinimumWidth(fonts.width_with_arrows(self.boot_settle, "10000 ms"))
        self.node_ids = QLineEdit(node_ids.text(settings.node_ids))
        self.node_ids.setPlaceholderText("1-127")
        self.node_ids.setToolTip(NODE_IDS_TIP)
        self.node_ids.setAccessibleName("Node ids")
        self.read_domains = QCheckBox("Read DOMAIN objects with Read all and Save DCF")
        self.read_domains.setChecked(settings.read_domains)
        self.read_domains.setToolTip(DOMAINS_TIP)
        self.read_pdos = QCheckBox("Read the PDO configuration from each node")
        self.read_pdos.setChecked(settings.read_pdos)
        self.read_pdos.setToolTip(READ_PDOS_TIP)
        self.time_period = QDoubleSpinBox()
        self.time_period.setRange(1, MAX_TIME_S)
        self.time_period.setDecimals(0)
        self.time_period.setSuffix(" s")
        self.time_period.setValue(settings.time_period_s)
        self.time_period.setToolTip(TIME_TIP)
        self.time_zone = QComboBox()
        self.time_zone.addItems(["Local time", "UTC"])
        self.time_zone.setCurrentIndex(0 if settings.time_local else 1)
        self.time_zone.setToolTip(TIME_ZONE_TIP)
        # "Every node" rather than "SDO, every node": the SYNC period is
        # not an SDO setting, and it moved in here the moment the rate
        # stopped being a box beside the button. What each row is about is
        # said by the row.
        every = QGroupBox("Every node")
        # Two to a line where they belong together: one to a line made the
        # dialog taller than many screens at a large text size.
        form = QGridLayout(every)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        pairs = (
            (("SDO timeout:", self.timeout), ("SDO retries:", self.retries)),
            (("SYNC period:", self.sync_period), ("SYNC counter:", self.sync_counter)),
            (("TIME period:", self.time_period), ("TIME as:", self.time_zone)),
            (("Wait after boot-up:", self.boot_settle),),
            (("Node ids:", self.node_ids),),
        )
        for at, pair in enumerate(pairs):
            for side, (text, box) in enumerate(pair):
                label = QLabel(text)
                label.setBuddy(box)
                form.addWidget(label, at, 2 * side)
                across = 3 if box is self.node_ids else 1
                form.addWidget(box, at, 2 * side + 1, 1, across)
            if box is self.boot_settle:
                form.addWidget(self.identify, at, 2, 1, 2)
        form.addWidget(self.read_pdos, len(pairs), 0, 1, 4)
        form.addWidget(self.read_domains, len(pairs) + 1, 0, 1, 4)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setTabKeyNavigation(False)  # Tab leaves it; the arrows move in it
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeaderItem(HEARTBEAT).setToolTip(HEARTBEAT_TIP)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        for node_id in sorted({*settings.channels, *settings.heartbeat_timeouts}):
            request, response = settings.channels.get(node_id, predefined(node_id))
            self._add_row(node_id, request, response, settings.heartbeat_timeouts.get(node_id))
        add = icons.beside(QPushButton("Add"), icons.ADD)
        add.setToolTip(
            "A row for the selected node, or the first node not listed, with nothing\n"
            "changed yet: its predefined SDO channel and its heartbeat timeout worked out."
        )
        add.clicked.connect(self._add)
        remove = icons.beside(QPushButton("Remove"), icons.REMOVE)
        remove.setToolTip("Put this node back on what pycangui works out for itself.")
        remove.clicked.connect(self._remove)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        note = QLabel(PER_NODE_NOTE)
        note.setWordWrap(True)
        per_node = QGroupBox("Per node")
        table_box = QVBoxLayout(per_node)
        table_box.addWidget(note)
        table_box.addWidget(self.table)
        table_box.addLayout(row)

        buttons = icons.on_buttons(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel))
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        inside = QWidget()
        groups = QVBoxLayout(inside)
        groups.setContentsMargins(0, 0, 0, 0)
        groups.addWidget(every)
        groups.addWidget(per_node, 1)
        layout = QVBoxLayout(self)
        layout.addWidget(Contents(inside), 1)
        layout.addWidget(buttons)

    # --- the table ---------------------------------------------------------------------
    def _add_row(
        self, node_id: int, request: int, response: int, heartbeat_ms: float | None = None
    ) -> int:
        at = self.table.rowCount()
        self.table.insertRow(at)
        heartbeat = "" if heartbeat_ms is None else f"{heartbeat_ms:g}"
        texts = (str(node_id), f"0x{request:03X}", f"0x{response:03X}", heartbeat)
        for column, text in enumerate(texts):
            item = QTableWidgetItem(text)
            if column == HEARTBEAT:
                item.setToolTip(HEARTBEAT_TIP)
            self.table.setItem(at, column, item)
        return at

    def _add(self) -> None:
        taken = {row.node_id for row in self._rows()[0]}
        if self._selected is not None and self._selected not in taken:
            node_id = self._selected
        else:
            node_id = next((n for n in range(1, 128) if n not in taken), None)
        if node_id is None:
            return
        at = self._add_row(node_id, *predefined(node_id))
        self.table.setCurrentCell(at, REQUEST)

    def _remove(self) -> None:
        if (at := self.table.currentRow()) >= 0:
            self.table.removeRow(at)

    def _text(self, at: int, column: int) -> str:
        item = self.table.item(at, column)
        return item.text().strip() if item is not None else ""

    def _rows(self) -> tuple[list[_Row], list[str]]:
        """The rows that will do, and what is wrong with the ones that will not."""
        rows: list[_Row] = []
        problems: list[str] = []
        for at in range(self.table.rowCount()):
            node_text = self._text(at, NODE)
            node_id = int(node_text) if node_text.isdigit() else None
            if node_id is None:
                problems.append(f"row {at + 1}: {node_text!r} is not a node id")
                continue
            request_text, response_text = self._text(at, REQUEST), self._text(at, RESPONSE)
            request, response = _cob_id(request_text), _cob_id(response_text)
            if request is None or response is None:
                bad = request_text if request is None else response_text
                problems.append(f"node {node_id}: {bad!r} is not a COB-ID")
                continue
            if reason := why_not(node_id, request, response):
                problems.append(reason)
                continue
            heartbeat_text = self._text(at, HEARTBEAT)
            heartbeat_ms = None
            if heartbeat_text:
                heartbeat_ms = _milliseconds(heartbeat_text.removesuffix("ms").strip())
                if heartbeat_ms is None:
                    problems.append(
                        f"node {node_id}: {heartbeat_text!r} is not a heartbeat timeout in ms"
                    )
                    continue
                if reason := why_not_heartbeat(node_id, heartbeat_ms):
                    problems.append(reason)
                    continue
            rows.append(_Row(node_id, request, response, heartbeat_ms))
        seen: set[int] = set()
        for row in rows:
            if row.node_id in seen:
                problems.append(f"node {row.node_id} is listed twice")
            seen.add(row.node_id)
        return rows, problems

    def _chosen_ids(self) -> frozenset[int]:
        """The node ids typed; every one when the box is left empty."""
        typed = self.node_ids.text().strip()
        return node_ids.parse(typed) if typed else node_ids.ALL

    def _accept(self) -> None:
        _rows, problems = self._rows()
        try:
            self._chosen_ids()
        except ValueError as exc:
            problems.insert(0, f"node ids: {exc}")
        if problems:
            messages.warning(self, "These settings will not do", "\n".join(problems))
            return
        self.accept()

    def settings(self) -> CanopenSettings:
        """What was chosen. Whatever a row leaves as it was is no override."""
        rows, _problems = self._rows()
        return CanopenSettings(
            timeout_ms=self.timeout.value(),
            retries=self.retries.value(),
            sync_period_ms=self.sync_period.value(),
            sync_counter_overflow=sync_overflow(self.sync_counter.value()),
            identify=self.identify.isChecked(),
            boot_settle_ms=self.boot_settle.value(),
            read_domains=self.read_domains.isChecked(),
            read_pdos=self.read_pdos.isChecked(),
            time_period_s=self.time_period.value(),
            time_local=self.time_zone.currentIndex() == 0,
            node_ids=self._ids_or_all(),
            channels={
                row.node_id: (row.request, row.response)
                for row in rows
                if (row.request, row.response) != predefined(row.node_id)
            },
            heartbeat_timeouts={
                row.node_id: row.heartbeat_ms for row in rows if row.heartbeat_ms is not None
            },
        )

    def _ids_or_all(self) -> frozenset[int]:
        try:
            return self._chosen_ids()
        except ValueError:  # refused by OK, so only for a dialog read without it
            return node_ids.ALL
