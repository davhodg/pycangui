# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Entry point: `python -m pycangui`, or the `pycangui` command pip installs."""

# Deliberately out of order (hence the noqa): timing's clock starts when it is
# imported, so it has to come before the imports whose cost is being measured.
# It pulls in nothing but the standard library.
import importlib  # noqa: I001
import importlib.util
import os
import sys

from pycangui.core import timing
from PySide6.QtWidgets import QApplication

from pycangui import APP_NAME

#: Imported by ``--selftest``. These are the modules a packaged build is most
#: likely to be missing, because they are loaded by name at run time and so no
#: static analysis can see them.
SELFTEST_MODULES = (
    "canopen",
    "cantools",
    "isotp",
    "j1939",
    "udsoncan",
    "bincopy",
    "pyqtgraph",
    "numpy",
    "pycangui.canopen.manager",
    "pycangui.uds.manager",
    "pycangui.j1939.manager",
    "pycangui.xcp.manager",
    "pycangui.ui.handoff",
)


def selftest() -> int:
    """Import everything a build could plausibly be missing. Exit code only:
    a windowed build has nowhere to print to."""
    failures = []
    for name in SELFTEST_MODULES:
        try:
            importlib.import_module(name)
        except Exception as exc:
            failures.append(f"{name}: {exc}")
    # Adapter backends: ask whether the module is *present*, rather than
    # importing it. Importing pulls in vendor libraries that are legitimately
    # absent on a machine without that adapter, and several backends have
    # optional pip extras of their own; neither says anything about the bundle.
    try:
        import can.interfaces

        for module, _class in can.interfaces.BACKENDS.values():
            try:
                present = importlib.util.find_spec(module) is not None
            except (ImportError, ValueError):
                present = False
            if not present:
                failures.append(f"{module}: not in the build")
    except Exception as exc:
        failures.append(f"can.interfaces: {exc}")

    # CANsub is a python-can plugin, which python-can finds through the
    # package's metadata: a build without the metadata has no CANsub in the
    # adapter list, and the loop above, walking that list, cannot notice. The
    # plugin also checks a CANsub's certificate against a file beside its code.
    try:
        import can.interfaces

        if "cansub" not in can.interfaces.BACKENDS:
            failures.append("cansub: not one of python-can's interfaces")
        else:
            from python_can_cansub.cansub import CANSUB_ROOT_CERT

            if not CANSUB_ROOT_CERT.is_file():
                failures.append(f"{CANSUB_ROOT_CERT.name}: not shipped with this build")
    except Exception as exc:
        failures.append(f"python_can_cansub: {exc}")

    # The USB adapters (candleLight, CANalyst-II) reach the device through the
    # libusb that libusb-package carries as a DLL beside its code, which is
    # exactly what a build drops without a word. And candle, like CANsub, is a
    # plugin python-can finds through its metadata. A frozen build is Windows
    # x86-64 on Python 3.14, where both must be there; elsewhere, wherever they
    # are installed.
    try:
        from pycangui.core import usb_adapters

        frozen = getattr(sys, "frozen", False)
        if frozen or importlib.util.find_spec("libusb_package") is not None:
            if not usb_adapters.load_libusb():
                failures.append("libusb: pyusb cannot load the copy libusb-package brings")
        if frozen or importlib.util.find_spec("candle") is not None:
            import can.interfaces

            if "candle" not in can.interfaces.BACKENDS:
                failures.append("candle: not one of python-can's interfaces")
    except Exception as exc:
        failures.append(f"usb adapters: {exc}")

    # asammdf is optional for a pip installation and bundled in a frozen one,
    # so its absence is a failure only here. A build that lost it would turn
    # File > Import signals into a dialog saying the library cannot be
    # installed in this build -- true, and no use to anybody.
    if getattr(sys, "frozen", False):
        try:
            importlib.import_module("asammdf")
        except Exception as exc:
            failures.append(f"asammdf: {exc}")

    # The manual is package data, so it is exactly the kind of file a build
    # drops silently -- which is what happened to the demo EDS for months.
    # Every page, by name: one missing page is a topic that vanished, and a
    # manual that still opens is the worst way for that to be found.
    try:
        from pycangui.help import missing_images, missing_pages

        for page in missing_pages():
            failures.append(f"pycangui/help/{page}: not shipped with this build")
        for image in missing_images():
            failures.append(f"pycangui/help/{image}: shown in the manual but not shipped")
    except Exception as exc:
        failures.append(f"pycangui.help: {exc}")

    # Help > Licences reads these at run time from beside the executable. A
    # build that ships them where _find cannot see them would show three empty
    # tabs, and no import check would notice.
    try:
        from pycangui.ui.help_menu import missing_licence_files

        failures += [
            f"{name}: not found beside the application"
            for name in missing_licence_files(getattr(sys, "frozen", False))
        ]
    except Exception as exc:
        failures.append(f"pycangui.ui.help_menu: {exc}")

    if failures:
        sys.stderr.write("selftest failures:" + "".join(f"\n  {f}" for f in failures) + "\n")
        return 1
    return 0


def import_can_without_mf4() -> None:
    """Import python-can without the MF4 support it loads at import.

    python-can loads its MF4 support, and the libraries that come with it,
    when it is imported. pycangui records and replays only the formats that do
    not need it, and reads MDF through asammdf itself (core/mdf.py), which is
    still imported normally when that is used -- so it is left out here, and
    start-up loads only what pycangui uses.

    asammdf is hidden only while python-can is imported, which python-can
    takes as asammdf not being installed.
    """
    if "can" in sys.modules or "asammdf" in sys.modules:
        return
    sys.modules["asammdf"] = None  # type: ignore[assignment]
    try:
        import can  # noqa: F401
    finally:
        if sys.modules.get("asammdf", False) is None:
            del sys.modules["asammdf"]


#: Who Windows thinks the windows belong to. Without one, a pycangui started
#: from source is grouped under pythonw.exe and the taskbar shows Python's
#: icon whatever the window says -- the window icon only reaches the title bar.
APP_USER_MODEL_ID = "davhodg.pycangui"


def set_icon(app) -> None:
    """The application icon, before any window exists.

    Set on the application rather than on the main window so that the notice
    shown during start-up carries it too. The .ico rather than the PNG:
    it holds each size drawn for that size, and Qt picks the nearest one.
    """
    from PySide6.QtGui import QIcon

    from pycangui import resources

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except (AttributeError, OSError):  # an unusual shell: the title bar still has it
            pass
    app.setWindowIcon(QIcon(str(resources.path("pycangui.ico"))))


#: The libraries Qt's X11 plugin needs that Debian, Ubuntu and Linux Mint can
#: leave out, each with the package it comes in. Without one, Qt stops with
#: "could not load the Qt platform plugin xcb" and does not say which.
XCB_LIBRARIES = (
    ("libxcb-cursor.so.0", "libxcb-cursor0"),
    ("libxcb-icccm.so.4", "libxcb-icccm4"),
    ("libxcb-image.so.0", "libxcb-image0"),
    ("libxcb-keysyms.so.1", "libxcb-keysyms1"),
    ("libxcb-render-util.so.0", "libxcb-render-util0"),
    ("libxkbcommon-x11.so.0", "libxkbcommon-x11-0"),
)


def uses_xcb(environ=None) -> bool:
    """Whether Qt will draw through X11 here, where XCB_LIBRARIES are needed."""
    if not sys.platform.startswith("linux"):
        return False
    environ = os.environ if environ is None else environ
    chosen = environ.get("QT_QPA_PLATFORM", "")
    if chosen:
        return chosen.startswith("xcb")
    return environ.get("XDG_SESSION_TYPE") != "wayland"


def missing_xcb_packages(load=None) -> list[str]:
    """The packages to install for the XCB_LIBRARIES that cannot be loaded."""
    if load is None:
        import ctypes

        load = ctypes.CDLL
    missing = []
    for library, package in XCB_LIBRARIES:
        try:
            load(library)
        except OSError:
            missing.append(package)
    return missing


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    from pycangui.core import cli

    # Before Qt, which stops the program where there is no screen to draw on:
    # over SSH or in a CI job, --help and a mistyped option are still answered.
    options = cli.parse(sys.argv)
    asked = options.help or bool(options.problem)
    if asked and can_print(problem=bool(options.problem)):
        return tell(options.problem or cli.USAGE, problem=bool(options.problem))
    if uses_xcb() and (missing := missing_xcb_packages()):
        sys.stderr.write(
            "Qt needs libraries this system does not have to draw the window. On Debian,\n"
            "Ubuntu and Linux Mint:\n\n"
            f"    sudo apt install {' '.join(missing)}\n"
        )
        return 1
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)  # QSettings uses these two for the registry/ini path
    set_icon(app)
    if asked:
        return tell(options.problem or cli.USAGE, problem=bool(options.problem))
    # Before the notice and the libraries: a file double-clicked while
    # pycangui is open goes to that one, and this one has nothing more to do.
    from pycangui.ui import handoff

    if options.hand_over and handoff.hand_over(options.files):
        return 0
    listener = handoff.Listener(parent=app)
    listener.waiting += options.files
    if options.workspace:
        from pycangui.core import workspaces

        workspaces.use(options.workspace)
    # Before anything is drawn, so the notice is already in the colours chosen.
    from pycangui.ui import explain, focus_ring, theme

    theme.apply(theme.chosen())
    explain.follow(app)
    focus_ring.follow(app)
    timing.mark("Qt started")
    # From here on, which package each imported second belongs to. Installed
    # after Qt because Qt is already in by now, and its cost is its own line.
    timing.watch_imports()

    # confirm.py is cheap -- Qt widgets and nothing else -- and has to come
    # before the rest of the imports, because it is what covers them.
    from pycangui.ui.confirm import accept_notice

    loaded: dict = {}

    def load() -> None:
        """The slow half of starting up, done behind the notice.

        Loading the libraries with nothing on screen is how a tool comes to
        feel heavy.
        Behind a dialog somebody is reading, it is free. Run on a thread of
        its own, so imports only: the window is made on the GUI thread after.

        Imported here rather than at the top of the file for a second reason
        as well: a library which is not installed becomes a dialog. Started
        from pycangui.cmd there is no console -- it runs pythonw -- so an
        ImportError on the way up is a window that never appears and not one
        word about why.
        """
        try:
            import_can_without_mf4()
            from pycangui.ui.main_window import MainWindow
            from pycangui.ui.session import Session

            loaded["classes"] = (Session, MainWindow)
            timing.mark(timing.LIBRARIES_STEP)
        except Exception as exc:
            # Not ImportError alone. A library that is installed and will not
            # load fails however it likes -- a release of one that another was
            # not written for raised TypeError from inside an import -- and
            # anything not caught here is a window that never appears.
            loaded["error"] = exc

    # Before the window is built, and therefore before a workspace can reopen
    # its channels or a startup hook can connect one: a notice read after the
    # first connection is a notice that was too late.
    if options.skip_notice:
        load()
    elif not accept_notice(while_shown=load):
        # Quitting here is a choice, and not a failure -- unless a script was
        # to be run: whatever started it must not take 0 for "it ran".
        return 0 if options.run is None else 1
    # Its own line, because the libraries load behind the notice and the
    # window is built after it: without this, every step between the two
    # carries however long somebody took to read the notice and press
    # Continue, and the report blames the first thing the window does.
    timing.mark(timing.NOTICE_STEP)
    if not loaded:  # nothing ran it, so do it here rather than not at all
        load()
    if (failed := loaded.get("error")) is not None:
        from pycangui.ui import messages

        messages.critical(None, f"{APP_NAME} cannot start", why_it_cannot_start(failed))
        sys.stderr and sys.stderr.write(why_it_cannot_start(failed) + "\n")
        return 1

    session_class, window_class = loaded["classes"]
    # Held by a Session rather than a local, because switching workspace
    # replaces the window rather than reconfiguring it.
    loaded["session"] = session_class(window_class)
    session = loaded["session"]
    window = session.open()
    timing.mark("window on screen")
    if options.skip_notice:
        window.events.information(
            "Started with --skip-start-warning: the notice about real equipment was not shown."
        )
    note_a_slow_start(window)
    listener.deliver(session.open_files)
    if options.run is not None:
        run_when_started(window, options.run, loaded)
    finished = app.exec()
    listener.close()
    return loaded.get("exit code", finished)


def why_it_cannot_start(failed: BaseException) -> str:
    """What to tell somebody whose libraries would not load, and what to do.

    Two different faults. A library that is not there is put right by
    installing it. One that is there and will not load is usually two
    libraries that no longer agree -- a new release of one, which the other
    was not written for -- and installing again changes nothing: it wants the
    name of the file that failed, so that the pair can be found.
    """
    if isinstance(failed, ModuleNotFoundError):
        return (
            f"A library {APP_NAME} needs is missing:\n\n    {failed}\n\n"
            "Start it with pycangui.cmd (or pycangui.sh), which installs "
            "anything missing before starting, or install it with pip."
        )
    import traceback

    where = traceback.extract_tb(failed.__traceback__)
    place = f"\n    in {where[-1].filename}, line {where[-1].lineno}" if where else ""
    return (
        f"A library {APP_NAME} needs is installed but would not load:\n\n"
        f"    {type(failed).__name__}: {failed}{place}\n\n"
        "This is usually two libraries that no longer agree, after a new release "
        "of one of them. Upgrading the one named above, or going back a version "
        "of the one it was loading, normally puts it right; in a source folder, "
        "deleting .venv and starting the launcher installs them all again."
    )


def run_when_started(window, script, loaded: dict) -> None:
    """Run ``--run``'s script once the window and its startup hook are done,
    then close. The exit code is kept for main to return: closing can be
    refused -- a pane with changes not saved asks -- and then the code waits
    until pycangui is closed by hand."""

    def run() -> None:
        window.started.disconnect(run)
        loaded["exit code"] = window.run_script(script)
        window.close()

    window.started.connect(run)


def can_print(problem: bool) -> bool:
    """Whether there is a terminal, or a file, for ``tell`` to write to."""
    return (sys.stderr if problem else sys.stdout) is not None


def tell(text: str, problem: bool) -> int:
    """Say something about the command line before there is a window: on the
    terminal if there is one, or in a message box if there is not -- pip's
    launcher and the installed pycangui.exe have none."""
    if can_print(problem):
        (sys.stderr if problem else sys.stdout).write(text + "\n")
    else:
        from pycangui.ui import messages

        (messages.critical if problem else messages.information)(None, APP_NAME, text)
    return 2 if problem else 0


def note_a_slow_start(window) -> None:
    """What starting had to do and how long it took, as far as it is worth saying.

    Two separate lines, each only when there is something to say: how many
    files Python compiled, and -- for a slow start -- what took over a second,
    with a pointer to *Help > Diagnostics*, which always has the whole report.
    ``--timing`` puts the whole report in the Event Log after every start.
    """
    from pycangui.core import slow_start

    # After a setup the slow-start line says it all: compiling every file is
    # what a first start does.
    compiled = None if timing.just_set_up() else slow_start.compiled_note(timing.started_at())
    if compiled is not None:
        window.events.information(compiled)
    slow = slow_start.message(
        timing.total_work(),
        steps=timing.step_times(),
        packages=timing.import_times(),
        set_up=timing.just_set_up(),
    )
    if slow is not None:
        window.events.information(slow)
    if timing.enabled():
        report(window)


def report(window) -> None:
    """Say where the time went, in the Event Log and in a file.

    Both, because the launcher starts pythonw and there is no console to
    print to, and because a number somebody has to read off the screen is a
    number that does not reach a bug report.
    """
    for line in [timing.why_shown(), *timing.report_lines()]:
        window.events.information(line)
    if (path := timing.write_report(window.ctx.user_dir)) is not None:
        window.events.information(f"Startup timing written to {path}")


if __name__ == "__main__":
    sys.exit(main())
