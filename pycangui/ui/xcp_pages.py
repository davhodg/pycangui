# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The XCP pane's Pages tab: which calibration page is in use, and switching.

A slave with calibration pages keeps more than one copy of its constants:
a working page, written while calibrating, and a reference page, usually
how they shipped. The ECU works from one and the master reads and writes
one -- in XCP not necessarily the same one, so a value can be prepared on
one page while the engine runs on the other, and then switched to at once.

CCP has one active page, which both use, and no way to list its pages:
the A2L's DEFINED_PAGES says where they are. XCP's slave says how many
segments and pages it has, and the A2L adds only which may be written.

An XCP slave can also be asked to store its calibration in non-volatile
memory, which it starts from at power-up. A segment frozen first has the
page in use stored as its page 0.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pycangui.ui import fonts, icons
from pycangui.ui.buttons import SplitButton
from pycangui.ui.confirm import Confirmations
from pycangui.ui.tick_cells import TickCells
from pycangui.xcp import CalPage
from pycangui.xcp.manager import XcpManager

COL_SEGMENT, COL_PAGE, COL_NAME, COL_ADDRESS, COL_SIZE, COL_WRITES, COL_FROZEN, COL_ECU, COL_XCP = (
    range(9)
)

READ_TIP = "Ask the slave which calibration pages it has, and which are in use."
USE_TIP = (
    "Switch the selected page's segment to it, for the ECU and for pycangui\n"
    "both. Values already read came from the page before: read them again.\n"
    "The arrow switches only one of the two, or every segment at once."
)
COPY_TIP = (
    "Copy the selected page over another page of its segment -- the\n"
    "reference page over the working page, to start again from it."
)
FREEZE_TIP = (
    "Freeze the selected page's segment: storing the calibration then saves\n"
    "the page pycangui is on as the segment's page 0, which the ECU starts on."
)
STORE_TIP = (
    "Have the slave store its calibration in non-volatile memory, to keep\n"
    "it through a power cycle. Frozen segments store the page in use."
)


class PagesTab(QWidget):
    def __init__(self, manager: XcpManager, confirm: Confirmations) -> None:
        super().__init__()
        self.manager = manager
        self.confirm = confirm
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Calibration pages")
        self.tree.setItemDelegate(TickCells(self.tree))
        self.tree.setFont(fonts.mono())
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.itemSelectionChanged.connect(self._enable)
        self.tree.itemDoubleClicked.connect(lambda _item, _col: self._use())

        self.read_btn = icons.beside(QPushButton("Read"), icons.READ)
        self.read_btn.setToolTip(READ_TIP)
        self.read_btn.clicked.connect(lambda _checked=False: manager.read_pages())
        self.use_btn = SplitButton("Use page", USE_TIP, self._use)
        self.ecu_only = self.use_btn.add(
            "For the ECU only", "The ECU works from it; pycangui stays where it is.", self._ecu
        )
        self.xcp_only = self.use_btn.add(
            "For pycangui only",
            "pycangui reads and writes it; the ECU goes on working from its page.",
            self._xcp,
        )
        self.every = self.use_btn.add(
            "Every segment",
            "Every segment to this page number, for the ECU and pycangui both.",
            lambda: self._use(every=True),
        )
        self.copy_btn = icons.beside(QPushButton("Copy over"), icons.COPY)
        self.copy_btn.setToolTip(COPY_TIP)
        self.copy_menu = QMenu(self.copy_btn)
        self.copy_menu.aboutToShow.connect(self._fill_copy)
        self.copy_btn.setMenu(self.copy_menu)
        self.freeze_btn = icons.beside(QPushButton("Freeze"), icons.PIN)
        self.freeze_btn.setToolTip(FREEZE_TIP)
        self.freeze_btn.setCheckable(True)
        self.freeze_btn.clicked.connect(self._freeze)
        self.store_btn = icons.beside(QPushButton("Store"), icons.SAVE)
        self.store_btn.setToolTip(STORE_TIP)
        self.store_btn.clicked.connect(lambda _checked=False: self.store())

        buttons = QHBoxLayout()
        buttons.addWidget(self.read_btn)
        buttons.addWidget(self.use_btn)
        buttons.addWidget(self.copy_btn)
        buttons.addWidget(self.freeze_btn)
        buttons.addStretch()
        buttons.addWidget(self.store_btn)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(buttons)
        layout.addWidget(self.tree, 1)

        manager.paged.connect(self._show)
        manager.connected.connect(lambda _on: self._enable())
        self._show(manager.pages, manager.active)

    # --- what is shown -------------------------------------------------------------------
    @property
    def _apart(self) -> bool:
        return bool(getattr(self.manager.engine, "pages_apart", True))

    @Slot(object, object)
    def _show(self, pages: list[CalPage], active: dict) -> None:
        apart = self._apart
        protocol = self.manager.protocol
        self.tree.setHeaderLabels(
            ["Segment", "Page", "Name", "Address", "Size", "Writes", "Frozen"]
            + ["ECU" if apart else "In use"]
            + ([protocol] if apart else [])
        )
        chosen = self._chosen()
        self.tree.clear()
        for page in pages:
            ecu, xcp = active.get(page.segment, (None, None))
            item = QTreeWidgetItem(
                [
                    str(page.segment),
                    str(page.number),
                    page.name or page.segment_name,
                    "" if page.address is None else f"0x{page.address:X}",
                    f"0x{page.size:X}" if page.size else "",
                    "yes" if page.writable else "read-only",
                    "" if page.frozen is None else "yes" if page.frozen else "no",
                ]
            )
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            item.setData(0, Qt.UserRole, page)
            item.setCheckState(COL_ECU, Qt.Checked if ecu == page.number else Qt.Unchecked)
            if apart:
                item.setCheckState(COL_XCP, Qt.Checked if xcp == page.number else Qt.Unchecked)
            self.tree.addTopLevelItem(item)
            if chosen is not None and (chosen.segment, chosen.number) == (
                page.segment,
                page.number,
            ):
                item.setSelected(True)
        for column in range(self.tree.columnCount()):
            self.tree.resizeColumnToContents(column)
        self._enable()

    def _chosen(self) -> CalPage | None:
        items = self.tree.selectedItems()
        return items[0].data(0, Qt.UserRole) if items else None

    def _enable(self) -> None:
        connected = self.manager.is_connected
        page = self._chosen()
        chosen = page is not None
        self.read_btn.setEnabled(connected)
        self.use_btn.setEnabled(connected and chosen)
        self.copy_btn.setEnabled(connected and chosen)
        freezes = connected and chosen and page.frozen is not None
        self.freeze_btn.setEnabled(freezes)
        self.freeze_btn.setChecked(bool(freezes and page.frozen))
        self.store_btn.setEnabled(connected and self.manager.can_store)
        for action in (self.ecu_only, self.xcp_only):
            action.setEnabled(self._apart)

    # --- switching and copying -----------------------------------------------------------
    def _use(self, ecu: bool = True, xcp: bool = True, every: bool = False) -> None:
        page = self._chosen()
        if page is None or not self.manager.is_connected:
            return
        self.manager.set_page(page.segment, page.number, ecu=ecu, xcp=xcp, every=every)

    def _ecu(self) -> None:
        self._use(xcp=False)

    def _xcp(self) -> None:
        self._use(ecu=False)

    def copy_targets(self) -> list[CalPage]:
        """The pages the selected one can be copied over: its segment's others
        that may be written."""
        source = self._chosen()
        if source is None:
            return []
        return [
            page
            for page in self.manager.pages
            if page.segment == source.segment and page.number != source.number and page.writable
        ]

    def _fill_copy(self) -> None:
        self.copy_menu.clear()
        targets = self.copy_targets()
        for page in targets:
            action = self.copy_menu.addAction(page.shown)
            action.triggered.connect(lambda _checked=False, p=page: self.copy_over(p))
        if not targets:
            self.copy_menu.addAction("No page of this segment may be written").setEnabled(False)

    def copy_over(self, target: CalPage) -> None:
        source = self._chosen()
        if source is None:
            return
        if not self.confirm.ask(
            self,
            "xcp.pages.copy",
            "Copy over the page?",
            f"Everything on {target.shown} is replaced with {source.shown}'s values, "
            "and what was written there is lost.",
        ):
            return
        self.manager.copy_page(source.segment, source.number, target.number)

    # --- freezing and storing ------------------------------------------------------------
    def _freeze(self, on: bool) -> None:
        page = self._chosen()
        if page is None or page.frozen is None or not self.manager.is_connected:
            return
        self.manager.set_freeze(page.segment, on)

    def store(self) -> None:
        if not self.confirm.ask(
            self,
            "xcp.pages.store",
            "Store the calibration?",
            "The slave saves its calibration in non-volatile memory, over what it "
            "started from, and starts from it at power-up.",
        ):
            return
        self.manager.store_calibration()
