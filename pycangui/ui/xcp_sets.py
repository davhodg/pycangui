# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Calibration sets in the XCP pane: saved, loaded and compared, from the A2L
button's menu.

What is saved is the characteristics the list shows -- all of them, or as
the filter and the group box have narrowed it -- read from the ECU into a
DCM file. Loading writes a file's characteristics into the ECU, after
asking; comparing reads the ECU and lists what differs from the file.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtWidgets import (
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pycangui.ui import folders, icons, messages
from pycangui.ui.dialog import Dialog
from pycangui.xcp.manager import XcpManager

FILTER = "DCM calibration set (*.dcm);;All files (*)"

#: The columns of the comparison.
COLUMNS = ("Name", "Differs in", "ECU", "File")


class SetActions(QObject):
    """The menu's entries for sets, and what they open."""

    def __init__(self, view: QWidget, manager: XcpManager, menu: QMenu, shown) -> None:
        """``shown`` gives the names the list is showing now."""
        super().__init__(view)
        self.view, self.manager, self.ctx, self._shown = view, manager, view.ctx, shown
        self._progress: QProgressDialog | None = None
        self.compare_window: CompareWindow | None = None
        menu.addSeparator()
        self.save = icons.beside(menu.addAction("Save calibration set..."), icons.SAVE)
        self.save.setToolTip(
            "Read the characteristics the list shows -- all of them, or those the\n"
            "filter and the group leave -- from the ECU into a DCM file."
        )
        self.save.triggered.connect(lambda _checked=False: self.save_set())
        self.load = icons.beside(menu.addAction("Load calibration set..."), icons.OPEN)
        self.load.setToolTip(
            "Write a DCM file's characteristics into the ECU: those the A2L has,\n"
            "within its limits. You are asked first."
        )
        self.load.triggered.connect(lambda _checked=False: self.load_set())
        self.compare = icons.beside(
            menu.addAction("Compare with calibration set..."), icons.COMPARE
        )
        self.compare.setToolTip("Read the ECU and list what differs from a DCM file.")
        self.compare.triggered.connect(lambda _checked=False: self.compare_set())
        manager.set_step.connect(self._on_step)
        manager.set_finished.connect(self._on_finished)
        manager.compared.connect(self._on_compared)
        manager.connected.connect(lambda _on: self._enable())
        manager.a2l_loaded.connect(lambda _n: self._enable())
        self._enable()

    def _enable(self) -> None:
        ready = self.manager.is_connected and self.manager.a2l is not None
        for action in (self.save, self.load, self.compare):
            action.setEnabled(ready)

    def save_set(self, path: str = "") -> None:
        names = self.manager.set_names(list(self._shown()))
        if not names:
            messages.information(
                self.view, "Save calibration set", "The list shows no characteristic to save."
            )
            return
        path = path or folders.save_file(
            self.view,
            self.ctx,
            folders.CALSET,
            "Save calibration set",
            FILTER,
            self.ctx.user_dir,
            folders.stamped("calibration", ".dcm"),
        )
        if path:
            self.manager.save_set(path, names)

    def load_set(self, path: str = "", ask: bool = True) -> None:
        path = path or self._open("Load calibration set")
        if not path:
            return
        if ask:
            answer = messages.question(
                self.view,
                "Load calibration set",
                f"Write the characteristics in {Path(path).name} into the ECU?\n\n"
                "Those the A2L does not have, and values outside its limits, are left\n"
                "out and listed in the output.",
            )
            if answer != QMessageBox.Yes:
                return
        self.manager.load_set(path)

    def compare_set(self, path: str = "") -> None:
        path = path or self._open("Compare with calibration set")
        if path:
            self.manager.compare_set(path)

    def _open(self, caption: str) -> str:
        return folders.open_file(
            self.view, self.ctx, folders.CALSET, caption, FILTER, self.ctx.user_dir
        )

    @Slot(str, int, int)
    def _on_step(self, what: str, done: int, total: int) -> None:
        if self._progress is None:
            self._progress = QProgressDialog(what, "", 0, total, self.view)
            self._progress.setCancelButton(None)
            self._progress.setWindowTitle("Calibration set")
            self._progress.setWindowModality(Qt.WindowModal)
        self._progress.setLabelText(what)
        self._progress.setMaximum(total)
        self._progress.setValue(done)

    @Slot()
    def _on_finished(self) -> None:
        if self._progress is not None:
            self._progress.close()
            self._progress.deleteLater()
            self._progress = None

    @Slot(object, str)
    def _on_compared(self, differences, path: str) -> None:
        if self.compare_window is None:
            self.compare_window = CompareWindow(self.view)
        self.compare_window.show_differences(differences, path)
        self.compare_window.show()
        self.compare_window.raise_()


class CompareWindow(Dialog):
    """What differs between the ECU and a set: a row for each characteristic."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Calibration set compared")
        self.resize(720, 400)
        self.summary = QLabel()
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setTabKeyNavigation(False)  # Tab leaves it; the arrows move in it
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setAccessibleName("Differences")
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.summary)
        layout.addWidget(self.table, 1)
        layout.addWidget(buttons)

    def show_differences(self, differences, path: str) -> None:
        name = Path(path).name
        self.summary.setText(
            f"The ECU holds what {name} says."
            if not differences
            else f"{len(differences)} characteristic(s) differ between the ECU and {name}."
        )
        self.table.setRowCount(len(differences))
        for row, d in enumerate(differences):
            for column, text in enumerate((d.name, d.what, d.ours, d.theirs)):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
