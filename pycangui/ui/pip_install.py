# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Installing a package with pip, from inside pycangui, without freezing it.

For a library a pip installation leaves out until something needs it -- the
MDF reader first. pip runs as a process of its own, in this interpreter, so
the package lands where pycangui will import it from; the window stays usable
while it does, says what pip is doing, and can stop it.

That last part is the reason this exists. pip was run on the window's own
thread, so for the whole download -- minutes on a slow connection, since a
package brings others with it -- the window could not repaint, and the
progress box it had put up looked like a crash.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence

from PySide6.QtCore import QEventLoop, QProcess, Qt, QTimer
from PySide6.QtWidgets import QProgressDialog, QWidget

from pycangui.core import binaries

#: Long enough for a slow connection; pip is stopped if it takes longer.
TIMEOUT_S = 900
#: The widest a line of pip's output is shown in the progress box.
SHOWN = 90


def pip_command(*packages: str, options: Sequence[str] = ()) -> list[str]:
    """pip, in this interpreter, saying a line at a time what it is doing.

    ``--progress-bar off`` leaves one line per step -- collecting, downloading
    and its size, installing -- rather than a bar redrawn in place, which is
    what can be shown in a dialog. ``options`` go before the packages.
    """
    return [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--progress-bar",
        "off",
        "--disable-pip-version-check",
        *options,
        *packages,
    ]


def downloads_only() -> list[str]:
    """What pip is told so that it builds nothing from source, where it cannot.

    On Windows and macOS there is usually no C compiler, so a library with no
    ready-made download for this Python and this processor -- isal, which the
    MDF reader needs, had none for 3.15 when it came out, and none for Windows
    on ARM -- is a page of build errors after minutes of trying. Told to take
    downloads only, pip says at once that there are none. Linux usually has a
    compiler, and builds what it has to.
    """
    if sys.platform in ("win32", "darwin"):
        return ["--only-binary", ":all:"]
    return []


def here() -> str:
    """ "Python 3.14 on Windows ARM64": what a download has to be made for."""
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    return f"Python {version} on {binaries.host_system()} {binaries.host()}"


def no_download(said: list[str], what: str = "it") -> str | None:
    """Why pip found nothing to install, where the reason is a missing download.

    pip, taking downloads only, cannot put together a set of the package and
    the libraries it needs, and says the dependencies conflict. Offline it
    finds no versions at all, which is another matter and keeps pip's words.
    """
    text = "\n".join(said)
    if "ResolutionImpossible" not in text and "conflicting dependencies" not in text:
        return None
    return (
        f"{what}, or a library it needs, has no ready-made download for {here()} "
        "yet, and building one needs a C compiler"
    )


def install(
    parent: QWidget | None,
    ctx,
    packages: list[str],
    command: list[str] | None = None,
    *,
    options: Sequence[str] = (),
    explain: Callable[[list[str]], str | None] | None = None,
) -> bool:
    """Install ``packages`` with pip, showing what it is doing. True if pip succeeded.

    Waits for pip as a dialog would, with the window still turning. A cancel,
    a failure and a timeout are said in the Event Log -- a failure with pip's
    own last lines, which are what says why, unless ``explain`` can say it
    better from everything pip said. ``options`` are handed to pip;
    ``command`` replaces pip itself, for tests.
    """
    names = ", ".join(packages)
    program, *arguments = command or pip_command(*packages, options=options)
    process = QProcess(parent)
    process.setProgram(program)
    process.setArguments(arguments)
    process.setProcessChannelMode(QProcess.MergedChannels)

    waiting = QProgressDialog(f"Installing {names}: starting pip...", "Cancel", 0, 0, parent)
    waiting.setWindowTitle(f"Installing {names}")
    waiting.setWindowModality(Qt.ApplicationModal)
    waiting.setMinimumDuration(0)
    waiting.setMinimumWidth(460)
    said: list[str] = []

    def read() -> None:
        text = bytes(process.readAll()).decode(errors="replace")
        for line in (part.strip() for part in text.splitlines()):
            if line:
                said.append(line)
                shown = line if len(line) <= SHOWN else line[: SHOWN - 3] + "..."
                waiting.setLabelText(f"Installing {names}, which can take a while:\n{shown}")

    loop = QEventLoop()
    process.readyRead.connect(read)
    process.finished.connect(loop.quit)
    process.errorOccurred.connect(lambda _error: loop.quit())
    waiting.canceled.connect(process.kill)
    timer = QTimer(parent, singleShot=True, interval=TIMEOUT_S * 1000)
    timer.timeout.connect(process.kill)
    waiting.show()
    process.start()
    timer.start()
    loop.exec()
    timed_out = not timer.isActive() and process.exitStatus() != QProcess.NormalExit
    timer.stop()
    read()
    cancelled = waiting.wasCanceled()
    waiting.close()

    if cancelled:
        ctx.warn(f"Installing {names} was cancelled")
        return False
    if process.error() == QProcess.FailedToStart:
        ctx.error(f"Installing {names} failed: pip could not be started")
        return False
    if timed_out:
        ctx.error(f"Installing {names} took over {TIMEOUT_S // 60} minutes and was stopped")
        return False
    if process.exitStatus() != QProcess.NormalExit or process.exitCode() != 0:
        if explain is not None and (why := explain(said)):
            ctx.error(f"Installing {names} failed: {why}")
            return False
        tail = said[-3:] or ["pip stopped without saying why"]
        ctx.error(f"Installing {names} failed:\n" + "\n".join(tail))
        return False
    return True
