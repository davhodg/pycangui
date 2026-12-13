# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Light, dark, or whatever the operating system is set to.

Qt follows the system's choice by itself; this only adds a way to override it,
under *Tools > Settings > Theme*. The choice is kept per person on this machine, in
``QSettings`` beside the window's position, rather than in the workspace: a
workspace handed to somebody else should not change their colours.

Applied through Qt's own colour scheme rather than a palette of pycangui's, so
anything that reads the palette -- the Event Log's colours among them --
follows the change as it happens.

**Not every native style can be dark.** Windows 11's can; the one Qt uses on
Windows 10 (``windowsvista``) draws light whatever is asked for -- which is why
pycangui stayed light on a Windows 10 set to dark, and why choosing Dark there
did nothing. So where the native style cannot draw dark, Qt's own Fusion style
is used for both, from the start. Switching to it only when dark was chosen
would change the controls' sizes as well as their colours on every switch, and
the whole window would reflow; with one style, light and dark are colours only.
"""

from __future__ import annotations

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction, QActionGroup, QFontMetrics
from PySide6.QtWidgets import QApplication, QItemEditorFactory, QMenu, QWidget

from pycangui import resources
from pycangui.ui import explain, fonts

SETTING = "appearance/theme"
SYSTEM, LIGHT, DARK = "system", "light", "dark"
#: In the order the menu offers them.
CHOICES = ((SYSTEM, "Match the system"), (LIGHT, "Light"), (DARK, "Dark"))
#: Native styles that stay light whatever the colour scheme says.
LIGHT_ONLY = {"windowsvista", "windows"}
#: Qt's own style, which draws dark as well as light on every platform.
FUSION = "Fusion"
#: Qt's names for its styles, as the menu and the diagnostics say them.
STYLE_NAMES = {
    "windows11": "Windows 11",
    "windowsvista": "Windows Vista",  # Qt's native one up to Windows 10
    "windows": "Windows",
    "fusion": "Fusion",
    "macos": "macOS",
}
STYLE_TIP = (
    "The look Qt draws pycangui in. Windows 11 and macOS have their own, light and dark. "
    "Qt's style for Windows 10 and earlier has no dark version, so Fusion is used there "
    "for both. On Linux it is Fusion, or the desktop's own Qt style where it sets one."
)
#: Every kind of tick box: on its own, in a list, and on a group box.
TICK_BOXES = ("QCheckBox", "QAbstractItemView", "QGroupBox")
#: Styles whose tick boxes are drawn here rather than by the style, as the
#: style gets something wrong: Windows 11 draws the tick the same size
#: however large the box is, and Fusion in the dark draws an unticked box
#: a shade darker than a list, or on its own as blue as a ticked one.
DRAWN_HERE = {"windows11"}
DRAWN_HERE_IN_THE_DARK = DRAWN_HERE | {"fusion"}
#: The style's own name, noted before a style sheet is set: with one set,
#: the application's style is no longer the one to ask.
_style = ""
#: The applications whose colour scheme is already being followed.
_followed: set[int] = set()
#: The editor factory in use, kept here: Qt holds it, and Python must too.
_editors: QItemEditorFactory | None = None
TITLE = "Theme"
TIP = "Light, dark, or whichever the operating system is set to. Kept for you on this computer."


def chosen(settings: QSettings | None = None) -> str:
    """The choice remembered, or the system's when there is none or it is not one we know."""
    value = str((settings or QSettings()).value(SETTING, SYSTEM) or SYSTEM)
    return value if value in dict(CHOICES) else SYSTEM


def apply(choice: str, app: QApplication | None = None) -> None:
    """Ask Qt for this colour scheme, or give the choice back to the system,
    in a style that can draw both."""
    app = app or QApplication.instance()
    if app is None:
        return
    global _style
    if not app.styleSheet():  # see _style
        if app.style().name().lower() in LIGHT_ONLY:
            app.setStyle(FUSION)
        _style = app.style().name()
    hints = app.styleHints()
    if choice == LIGHT:
        hints.setColorScheme(Qt.ColorScheme.Light)
    elif choice == DARK:
        hints.setColorScheme(Qt.ColorScheme.Dark)
    else:
        hints.unsetColorScheme()
    size_to_text(app)
    opaque_cell_editors()
    if id(app) not in _followed:
        # Matching the system, the scheme changes when the system's does.
        _followed.add(id(app))
        hints.colorSchemeChanged.connect(lambda _scheme: recolour(app))
        app.fontChanged.connect(lambda _font: size_to_text(app))


def style_name(app: QApplication | None = None) -> str:
    """The style pycangui is drawn in, as a person would say it."""
    app = app or QApplication.instance()
    if app is None:
        return ""
    name = _style if (_style and app.styleSheet()) else app.style().name()  # see _style
    return STYLE_NAMES.get(name.lower(), name)


def describe(settings: QSettings | None = None, app: QApplication | None = None) -> str:
    """The choice, and for *Match the system* what the system gave."""
    choice = chosen(settings)
    label = dict(CHOICES)[choice]
    app = app or QApplication.instance()
    if choice != SYSTEM or app is None:
        return label
    scheme = app.styleHints().colorScheme()
    got = {Qt.ColorScheme.Dark: "dark", Qt.ColorScheme.Light: "light"}.get(scheme)
    return f"{label} ({got})" if got else label


def _for_tick_boxes(state: str, rules: str) -> str:
    return ", ".join(f"{box}::indicator{state}" for box in TICK_BOXES) + f" {{ {rules} }}"


def _sized(size: int, in_a_list: int) -> str:
    return (
        _for_tick_boxes("", f"width: {size}px; height: {size}px;")
        + f" QAbstractItemView::indicator {{ width: {in_a_list}px; height: {in_a_list}px; }}"
    )


def tick_box_sheet(size: int, in_a_list: int, style: str, dark: bool) -> str:
    """The style sheet for tick boxes this many pixels square, outline included.

    ``in_a_list`` is the size of those in a list, whose rows are as tall as
    their text whatever the box is: one taller is cut off top and bottom.
    """
    if style.lower() not in (DRAWN_HERE_IN_THE_DARK if dark else DRAWN_HERE):
        return _sized(size, in_a_list)
    outline, faint = ("#9a9a9a", "#5a5a5a") if dark else ("#767676", "#c0c0c0")
    # The system's accent colour is light in the dark and dark in the light.
    tick = resources.path("tick_dark.svg" if dark else "tick.svg").as_posix()
    return " ".join(
        (
            # The outline goes outside the size a style sheet is given.
            _sized(size - 2, in_a_list - 2),
            _for_tick_boxes(
                "",
                f"border: 1px solid {outline}; border-radius: 3px; background: palette(base);",
            ),
            _for_tick_boxes(
                ":checked",
                "background: palette(accent); border-color: palette(accent); "
                f'image: url("{tick}");',
            ),
            _for_tick_boxes(":disabled", f"border-color: {faint}; background: transparent;"),
            _for_tick_boxes(":checked:disabled", f"background: {faint};"),
        )
    )


def icon_sheet(size: int) -> str:
    """The style sheet for the icon beside a button's word to be as tall as it.

    Not a menu's: Qt makes room there for the size asked for, and draws the
    icon at its own.
    """
    return f"QPushButton, QToolButton, QToolBar {{ icon-size: {size}px; }}"


def recolour(app: QApplication) -> None:
    """Have every widget take the colours of a scheme just changed to.

    A widget keeps the colours it had when the application's style sheet
    reached it, so the window was left half in one scheme and half in the
    other. Taken off and put on again, the sheet gives them the new ones.
    """
    app.setStyleSheet("")
    size_to_text(app)


def size_to_text(app: QApplication) -> None:
    """Size every tick box, the tick in it, and every button's icon with the text."""
    dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    size = QFontMetrics(app.font()).height()
    # Many lists are in the fixed-pitch font, whose lines are the shorter.
    in_a_list = min(size, QFontMetrics(fonts.mono()).height())
    wanted = f"{tick_box_sheet(size, in_a_list, _style, dark)} {icon_sheet(size)}"
    if app.styleSheet() != wanted:
        app.setStyleSheet(wanted)


#: A cell editor's background, for when the application has a style sheet:
#: Qt then draws what a sheet describes and turns off the background the
#: editor was asked to paint for itself.
OWN_BACKGROUND = "QLineEdit, QAbstractSpinBox { background: palette(base); }"


def paint_own_background(editor: QWidget) -> None:
    """Have a cell's editor hide the value it is over, style sheet or none.

    The Windows 11 style paints no background behind the box typed into
    over a cell, so the cell's old value showed through under the new one.
    The sheet is the editor's own and names only the box typed into, so
    it reaches the one inside a drop-down and leaves the rest of the
    drop-down to the style.
    """
    editor.setAutoFillBackground(True)
    for part in editor.findChildren(QWidget):
        part.setAutoFillBackground(True)
    editor.setStyleSheet(OWN_BACKGROUND)


class _OpaqueEditors(QItemEditorFactory):
    """Qt's own cell editors, each painting its own background."""

    def __init__(self, qt_own: QItemEditorFactory) -> None:
        super().__init__()
        self._qt_own = qt_own

    def createEditor(self, user_type, parent):
        editor = self._qt_own.createEditor(user_type, parent)
        if editor is not None:
            paint_own_background(editor)
        return editor


def opaque_cell_editors() -> None:
    """Have every cell typed into hide the value it is over, once."""
    global _editors
    if _editors is None:
        _editors = _OpaqueEditors(QItemEditorFactory.defaultFactory())
        QItemEditorFactory.setDefaultFactory(_editors)


def choose(choice: str, settings: QSettings | None = None, app: QApplication | None = None) -> None:
    """Remember a choice and apply it straight away."""
    (settings or QSettings()).setValue(SETTING, choice)
    apply(choice, app)


def menu(parent: QWidget, settings: QSettings | None = None) -> QMenu:
    """*Tools > Settings > Theme*: the three choices, the current one ticked,
    and the style in use greyed out below them.

    A greyed entry is skipped by the keyboard and by most screen readers, so
    the menu's own tooltip says the style as well.
    """
    out = QMenu(TITLE, parent)
    explain.in_menu(out)
    group = QActionGroup(out)
    group.setExclusive(True)
    current = chosen(settings)
    for value, label in CHOICES:
        action = QAction(label, out, checkable=True)
        action.setData(value)
        action.setChecked(value == current)
        action.triggered.connect(lambda _=False, v=value: choose(v, settings))
        group.addAction(action)
        out.addAction(action)
    out.addSeparator()
    style = QAction(out, enabled=False)
    style.setToolTip(STYLE_TIP)
    out.addAction(style)
    out.style_action = style

    def show_style() -> None:
        name = style_name()
        style.setText(f"Style: {name}")
        out.menuAction().setToolTip(f"{TIP} Drawn in Qt's {name} style." if name else TIP)

    show_style()
    out.aboutToShow.connect(show_style)
    return out
