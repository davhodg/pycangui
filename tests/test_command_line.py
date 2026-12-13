# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The command line: --workspace, --run with its exit code, --skip-start-warning,
and a DCF or EDS handed to the pycangui already open."""

import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from pycangui import __main__ as entry
from pycangui.core import cli, script_run, workspaces
from pycangui.ui import handoff
from pycangui.ui.canopen_view import ROLE_FILE
from pycangui.ui.main_window import MainWindow
from pycangui.ui.session import Session

EDS = """[FileInfo]
FileName=drive.eds
[DeviceInfo]
VendorNumber=0x42
[MandatoryObjects]
SupportedObjects=1
1=0x1000
[1000]
ParameterName=Device type
ObjectType=0x7
DataType=0x0007
AccessType=ro
DefaultValue=0x00020192
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(workspaces, "_this_run", "")
    return tmp_path


def script(tmp_path, text, name="job.py"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# --- reading it -----------------------------------------------------------------------------
def test_files_and_options_are_told_apart(home):
    workspaces.create("rig")
    job = script(home, "pass")
    options = cli.parse(["pycangui", "--workspace", "rig", f"--run={job}", "a.dcf", "b.eds"])
    assert not options.problem
    assert options.workspace == "rig" and options.run == job.resolve()
    assert [f.name for f in options.files] == ["a.dcf", "b.eds"]
    assert not options.hand_over, "a workspace or a script means a pycangui of its own"


def test_qt_options_and_their_values_are_left_for_qt(home):
    options = cli.parse(["pycangui", "-platform", "offscreen", "-reverse", "--timing", "x.dcf"])
    assert not options.problem and [f.name for f in options.files] == ["x.dcf"]
    assert options.hand_over, "files alone go to the pycangui already open"


@pytest.mark.parametrize(
    "argv",
    [
        ["--wrokspace", "rig"],
        ["--workspace", "nowhere"],
        ["--run", "missing.py"],
        ["--workspace"],
        ["--skip-start-warning"],
        ["--skip_start_warning", "x.dcf"],
    ],
)
def test_a_command_line_that_cannot_be_followed_is_refused(home, argv):
    assert cli.parse(["pycangui", *argv]).problem


@pytest.mark.parametrize("flag", ["--skip-start-warning", "--skip_start_warning"])
def test_the_notice_can_be_skipped_only_for_a_run(home, flag):
    options = cli.parse(["pycangui", "--run", str(script(home, "pass")), flag])
    assert options.skip_notice and not options.problem


def test_a_workspace_named_on_the_command_line_is_for_this_run_only(home):
    workspaces.create("rig")
    workspaces.use("rig")
    assert workspaces.active() == "rig"
    workspaces.use("")
    assert workspaces.active() == workspaces.DEFAULT, "next time opens what it did before"
    workspaces.use("rig")
    workspaces.set_active(workspaces.DEFAULT)
    assert workspaces.active() == workspaces.DEFAULT, "a switch in the window is for good"


# --- running a script -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("x = 1", 0),
        ("import sys; sys.exit()", 0),
        ("import sys; sys.exit(3)", 3),
        ("import sys; sys.exit('no answer from node 5')", 1),
        ("raise RuntimeError('broken')", 1),
        ("assert value == 7", 0),
        ("assert value == 8", 1),
    ],
)
def test_the_exit_code_is_the_scripts(tmp_path, text, code):
    assert script_run.run(script(tmp_path, text), {"value": 7}, print, print) == code


def test_what_a_script_prints_is_kept_line_by_line(tmp_path):
    said = []
    script_run.run(script(tmp_path, "print('one'); print('two', end='')"), {}, said.append, print)
    assert said == ["one", "two"]


def test_a_script_that_is_not_there_fails(tmp_path):
    complained = []
    assert script_run.run(tmp_path / "gone.py", {}, print, complained.append) == 1
    assert complained


# --- in the window --------------------------------------------------------------------------
@pytest.fixture
def window(app, home):
    QSettings().clear()
    win = MainWindow()
    win.show()
    app.processEvents()
    yield win
    win.close()


def file_rows(window):
    rows = window.canopen_view.nodes
    return [rows.topLevelItem(i) for i in range(rows.topLevelItemCount())]


def test_a_dcf_on_the_command_line_opens_in_the_canopen_pane(window, home):
    eds = home / "drive.eds"
    eds.write_text(EDS, encoding="utf-8")
    window.open_files([eds, home / "notes.txt"])
    assert [Path(r.data(0, ROLE_FILE)).name for r in file_rows(window)] == ["drive.eds"]
    assert window.panes.on_screen(window._canopen_pane)


def test_a_dbc_on_the_command_line_is_loaded_and_kept(window, home, monkeypatch):
    """Double-clicked in Explorer: loaded as File > Load DBC loads one, so it
    comes back next time and File > Remove DBC can take it off again."""
    import shutil

    from PySide6.QtWidgets import QMessageBox

    from pycangui import resources
    from pycangui.ui import messages

    dbc = home / "demo.dbc"
    shutil.copyfile(resources.path("demo.dbc"), dbc)
    asked = []
    monkeypatch.setattr(messages, "question", lambda *a, **_k: asked.append(a[1]) or QMessageBox.No)
    window.panes.docks["database"].hide()
    assert not window.panes.on_screen("database")
    window.open_files([dbc])
    assert str(dbc) in window.dbc.databases, "loaded"
    assert window.ctx.settings.get("dbc.paths") == [str(dbc)], "kept where it is, and remembered"
    assert len(asked) == 1, "offered a copy in the workspace, as Load DBC does"
    assert window.panes.on_screen("database")

    window.open_files([dbc])  # double-clicked again
    assert window.ctx.settings.get("dbc.paths") == [str(dbc)], "not remembered twice"
    assert len(asked) == 1, "and not asked about again"


def test_the_other_database_formats_are_taken_but_only_dbc_is_offered():
    from pycangui.core import file_types

    for extension in (".dbc", ".kcd", ".sym", ".arxml"):
        assert extension in cli.OPENS, "pycangui reads them all, so takes them all"
    registered = {extension for extension, _id, _what in file_types.TYPES}
    assert ".dbc" in registered
    assert not registered & {".kcd", ".sym", ".arxml"}, "more likely another tool's own"


def test_run_waits_for_the_startup_hook_then_closes_with_the_code(app, window, home):
    job = script(home, "import sys; sys.exit(0 if window is not None and canopen else 5)")
    loaded = {}
    entry.run_when_started(window, job, loaded)
    window.started.emit()
    app.processEvents()
    assert loaded["exit code"] == 0 and not window.isVisible()
    window.started.emit()  # a second start, from a workspace switch, runs nothing
    assert loaded["exit code"] == 0


def test_wait_lets_the_window_run(app, window):
    ticks = []
    from PySide6.QtCore import QTimer

    QTimer.singleShot(10, lambda: ticks.append(1))
    window._console_namespace()["wait"](0.1)
    assert ticks == [1], "time.sleep would have held the timer back"


def test_files_between_windows_wait_for_the_next(app, home):
    opened = []

    class Window:
        def open_files(self, files):
            opened.extend(files)

    session = Session(Window)
    session.open_files([Path("a.dcf")])
    assert opened == []
    session.window = Window()
    session.open_files([Path("b.dcf")])
    assert [f.name for f in opened] == ["a.dcf", "b.dcf"]


# --- handing over ---------------------------------------------------------------------------
@pytest.fixture
def name():
    return f"pycangui-test-{uuid.uuid4().hex[:12]}"


SECOND = """
import sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication
app = QCoreApplication([])
from pycangui.ui import handoff
# Half a second to connect is right for somebody waiting on a double-click, and
# not for a machine running two thousand tests at once: what is being tested is
# the handing over, not how quickly this one was given a turn.
handoff.CONNECT_MS = 10000
sys.exit(0 if handoff.hand_over([Path(f) for f in sys.argv[2:]], sys.argv[1]) else 1)
"""


def hand_over_from_a_second_pycangui(app, files, name):
    """A second pycangui, as a process of its own -- a local socket is between
    processes -- while this one's event loop answers."""
    second = subprocess.Popen(
        [sys.executable, "-c", SECOND, name, *map(str, files)],
        cwd=Path(__file__).parent.parent,
    )
    while second.poll() is None:
        app.processEvents()
        time.sleep(0.01)
    return second.returncode == 0


def test_files_go_to_the_pycangui_already_open(app, name):
    listener = handoff.Listener(name)
    got = []
    listener.deliver(got.extend)
    try:
        assert listener.listening
        assert hand_over_from_a_second_pycangui(app, [Path("C:/x/drive.dcf")], name)
        app.processEvents()
        assert [f.name for f in got] == ["drive.dcf"]
    finally:
        listener.close()


def test_files_that_come_before_the_window_wait_for_it(app, name):
    listener = handoff.Listener(name)
    try:
        assert hand_over_from_a_second_pycangui(app, [Path("early.eds")], name)
        app.processEvents()
        got = []
        listener.deliver(got.extend)
        assert [f.name for f in got] == ["early.eds"]
    finally:
        listener.close()


#: A second pycangui that connects, and only then, a moment later, sends its
#: files: they come by readyRead, after the connection has been taken.
LATE = """
import sys, time
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalSocket
app = QCoreApplication([])
socket = QLocalSocket()
socket.connectToServer(sys.argv[1])
assert socket.waitForConnected(10000)
time.sleep(0.5)
socket.write(b'["late.dcf"]\\n')
socket.waitForBytesWritten(10000)
sys.exit(0 if socket.waitForReadyRead(10000) and socket.readAll().data() == b"ok\\n" else 1)
"""


def test_files_sent_after_connecting_still_arrive(app, name):
    listener = handoff.Listener(name)
    got = []
    listener.deliver(got.extend)
    try:
        second = subprocess.Popen([sys.executable, "-c", LATE, name])
        while second.poll() is None:
            app.processEvents()
            time.sleep(0.01)
        assert second.returncode == 0, "the open pycangui said it took them"
        assert [f.name for f in got] == ["late.dcf"]
    finally:
        listener.close()


def test_a_listener_that_took_files_can_still_be_freed(app, name):
    """Its sockets must not keep it alive, holding the name and its memory."""
    import gc
    import weakref

    listener = handoff.Listener(name)
    assert hand_over_from_a_second_pycangui(app, [Path("a.dcf")], name)
    app.processEvents()
    listener.close()
    gone = weakref.ref(listener)
    del listener
    gc.collect()
    assert gone() is None


def test_with_nobody_open_this_one_opens_them(name):
    assert not handoff.hand_over([Path("a.dcf")], name)


def test_a_second_copy_leaves_the_first_listening(app, name):
    first = handoff.Listener(name)
    second = handoff.Listener(name)
    try:
        assert first.listening and not second.listening
    finally:
        second.close()
        first.close()


def test_the_name_belongs_to_the_user_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path / "one"))
    one = handoff.server_name()
    monkeypatch.setenv("PYCANGUI_HOME", str(tmp_path / "two"))
    assert handoff.server_name() != one


#: An open pycangui that says it took the files the moment it is reached,
#: before it has read them.
QUICK = """
import sys
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalServer
app = QCoreApplication([])
server = QLocalServer()
server.listen(sys.argv[1])


def answer():
    socket = server.nextPendingConnection()
    socket.readyRead.connect(socket.readAll)
    socket.disconnected.connect(app.quit)
    socket.write(b"ok\\n")
    socket.flush()


server.newConnection.connect(answer)
print("listening", flush=True)
app.exec()
"""


def test_an_answer_that_comes_during_the_writing_still_counts(name):
    """More files than the pipe holds at once, so the writing waits on the open
    pycangui reading them -- and the answer, already sent, is read during that
    wait. It is there before the wait for it starts, which would see only more."""
    first = subprocess.Popen([sys.executable, "-c", QUICK, name], stdout=subprocess.PIPE, text=True)
    try:
        assert first.stdout.readline().strip() == "listening"
        many = [Path(f"C:/a/long/folder/name/{n:05}/" + "x" * 200 + ".dcf") for n in range(4000)]
        assert handoff.hand_over(many, name)
    finally:
        first.kill()
        first.wait()


# --- answered before there is a window ---------------------------------------------------------
@pytest.mark.parametrize(("argument", "code"), [("--help", 0), ("--wrokspace", 2)])
def test_help_and_a_mistake_are_answered_with_no_screen_to_draw_on(home, argument, code):
    import os

    done = subprocess.run(
        [sys.executable, "-m", "pycangui", argument],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "QT_QPA_PLATFORM": "there-is-none"},
    )
    assert done.returncode == code
    assert done.stderr if code else done.stdout
