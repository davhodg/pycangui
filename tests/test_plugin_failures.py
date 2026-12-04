# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A plugin's failures at the end of a batch: each in the Event Log, and one
dialog listing them, rather than a dialog each or none."""

import pytest
from PySide6.QtCore import QSettings

from pycangui.ui import plugin_app
from pycangui.ui.main_window import MainWindow
from pycangui.ui.plugin_app import PluginApp


@pytest.fixture
def plugin(app, tmp_path, monkeypatch):
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path))
    QSettings().clear()
    window = MainWindow()
    shown = []
    monkeypatch.setattr(plugin_app.messages, "warning", lambda *a, **_k: shown.append(a))
    logged = []
    window.ctx.events.posted.connect(lambda _message, level: logged.append(level))
    window.logged = logged
    yield PluginApp(window, "thing"), window, shown
    window.close()


def warnings(window) -> int:
    return window.logged.count("warning")


def test_one_dialog_for_all_the_failures_and_each_in_the_log(plugin):
    app, window, shown = plugin
    before = warnings(window)
    app.report_failures("Write", [("A", "refused"), ("B", "timeout")], tried=5)
    assert len(shown) == 1
    assert warnings(window) - before == 2
    _parent, _title, text = shown[0]
    assert "A" in text and "B" in text


def test_nothing_failed_nothing_said(plugin):
    app, window, shown = plugin
    before = warnings(window)
    app.report_failures("Write", [])
    assert shown == [] and warnings(window) == before


def test_a_long_list_is_cut_short_in_the_dialog_and_whole_in_the_log(plugin):
    app, window, shown = plugin
    before = warnings(window)
    many = [(f"object {n}", "refused") for n in range(plugin_app.FAILURES_LISTED + 10)]
    app.report_failures("Write", many)
    assert warnings(window) - before == len(many)
    assert f"object {len(many) - 1}" not in shown[0][2]
