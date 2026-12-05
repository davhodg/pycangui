# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The object a plugin is handed, and the whole of what a plugin can do.

One object with one caller each way: a plugin calls into it to add things, and
it calls into the parts of pycangui that already know how to hold them -- the
pane facade for a dock, the menu bar for an entry, the toolbar for a button.
Nothing here reimplements any of that, which is the point. ``add_pane`` and
``View > New pane`` and a workspace reopening what it was closed with are three
callers of the same code, so they cannot drift apart.

Everything added is recorded against the plugin that added it, so that
reloading really is reloading. Without that, a plugin edited and loaded again
leaves its old pane, its old menu entries and its old buttons on screen beside
the new ones, and the second reload leaves three.
"""

from __future__ import annotations

import keyword
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget

from pycangui.core.plugins import API_VERSION, NO_VERSION
from pycangui.ui import folders, messages
from pycangui.ui.panes import PaneKind

#: What a plugin may say instead of importing Qt to name a dock area. A plugin
#: should not have to know what a ``Qt.DockWidgetArea`` is in order to say
#: "put it on the right".
AREAS = {
    "left": Qt.LeftDockWidgetArea,
    "right": Qt.RightDockWidgetArea,
    "top": Qt.TopDockWidgetArea,
    "bottom": Qt.BottomDockWidgetArea,
}


#: The most failures report_failures lists in its dialog; the rest are in the log.
FAILURES_LISTED = 15


class PluginApp:
    """What ``register(app)`` is given. One of these per plugin."""

    #: So a plugin can ask rather than guess, and degrade rather than fail.
    api_version = API_VERSION

    def __init__(self, window, plugin: str) -> None:
        self.plugin = plugin
        self.window = window
        self.ctx = window.ctx
        self.hooks = window.hooks
        self.panes = window.panes
        self.channels = window.channels
        self.bus = window.bus
        self.signals = window.signals
        self.canopen = window.canopen
        self.uds = window.uds
        self.j1939 = window.j1939
        self.xcp = window.xcp
        self.dbc = window.dbc
        self.confirm = window.confirm
        #: What this plugin has added, so that it can all be taken back.
        self._kinds: list[str] = []
        #: The instances those kinds opened, in the order they were added, so
        #: that a plugin just installed can be shown rather than merely being
        #: somewhere in the View menu.
        self._panes: list[str] = []
        self._actions: list[QAction] = []
        #: Connected to the pane facade's signals on this plugin's behalf,
        #: and disconnected when it is unloaded -- a relay left connected to
        #: code that is no longer there would run on the next pane change.
        self._watchers: list[Callable] = []
        #: Called as the window goes, and disconnected if the plugin goes
        #: first -- a closer left connected would run against code that had
        #: already been unloaded.
        self._closers: list[Callable] = []
        self._labellers: list[Callable] = []
        self._widget_kinds: list[str] = []
        #: Told of a pause and of Stop all, and disconnected on unloading.
        self._on_pause: list[Callable] = []
        self._on_stop_all: list[Callable] = []
        #: The pauses this plugin holds, given back if it is unloaded holding one.
        self._holding: list[str] = []
        self._devices = window.devices
        self._on_devices: list[Callable] = []
        #: The devices it brings, taken out of every list when it is unloaded.
        self._providers: list = []
        #: This plugin's own settings, in the workspace: see ``settings``.
        self.settings = self.ctx.settings.under(f"plugins.{plugin}")
        #: The hook modules it added, forgotten when it is unloaded.
        self._hook_modules: list[str] = []
        #: The names it put in the console, taken out when it is unloaded.
        self._console_names: dict[str, object] = {}
        #: The programs it runs beside pycangui, stopped when it is unloaded.
        self._helpers: list = []
        #: Told when the bus goes, and disconnected on unloading.
        self._on_bus_lost: list[Callable] = []

    # --- a screen of its own ------------------------------------------------------------
    def add_pane(
        self,
        name: str,
        title: str,
        build: Callable[[str], QWidget],
        area: str = "right",
        several: bool = False,
        shutdown: Callable[[QWidget], None] | None = None,
    ) -> str:
        """Add a dock, and open it hidden. Its title bar says the plugin's
        ``VERSION`` after ``title``: "EtherCAT v0.1".

        Hidden because a plugin's screen is one more pane among a dozen, and
        opening every one of them on top of whatever somebody was doing is how
        a tool becomes a wall. It is in the View menu, which is where every
        other pane is found.

        ``shutdown`` is called with the pane when it goes -- closed for good, or
        taken away because the plugin was unloaded. A plugin that has only put
        things on screen needs nothing here. One that has put a piece of
        equipment into a state does: the equipment does not stop because the
        window showing it did.
        """
        kind = f"{self.plugin}:{name}"
        where = AREAS.get(area.lower(), Qt.RightDockWidgetArea) if isinstance(area, str) else area
        record = self.window.plugins.loaded.get(self.plugin)
        version = record.version if record is not None and record.version != NO_VERSION else ""
        self.panes.register(
            PaneKind(kind, title, where, build, several=several, shutdown=shutdown, version=version)
        )
        self._kinds.append(kind)
        opened = self.panes.add(kind, show=False)
        if opened:
            self._panes.append(opened)
        return opened

    def open_pane(self, name: str) -> None:
        """Show one of this plugin's panes, for a plugin that has a reason to."""
        self.panes.show(f"{self.plugin}:{name}")

    def pane(self, name: str) -> QWidget | None:
        """One of this plugin's panes -- what its ``build`` returned -- by the
        name it was added with; None while it is not open. API 4.

        Plugins reached it through the pane manager by a name they had to
        assemble from ``plugin``, both of which are pycangui's business.
        """
        return self.panes.view(f"{self.plugin}:{name}")

    def on_pane_shown(self, callback: Callable[[str, bool], None]) -> None:
        """Be told when one of this plugin's panes appears or is put away.

        Added because the second plugin written through this API needed it and
        the first did not, which is the test the API was built to be put to.
        A pane that polls a bus should stop while nobody can see it -- every
        read is a round trip on somebody's equipment, and a pane put away is a
        pane with no reader.

        Only this plugin's own panes are reported, so that a plugin need not
        filter out the ones it has never heard of.
        """

        def relay(name: str, on: bool) -> None:
            if name in self._panes:
                callback(name, on)

        self.panes.pane_shown.connect(relay)
        self._watchers.append(relay)

    def on_closing(self, callback: Callable[[], None]) -> None:
        """Be told once, as the window goes, before anything is torn down.

        The other half of ``shutdown``: a pane is not removed when the tool is
        closed, it goes with the window, so a plugin that has left equipment
        running would otherwise never hear about the one moment it most needs
        to. Called on the GUI thread while the buses are still open, which is
        the only time a last write can still be sent.
        """
        self.window.closing.connect(callback)
        self._closers.append(callback)

    def show_panes(self) -> None:
        """Bring this plugin's panes out.

        Not called at load time -- a plugin's screen is one more pane among a
        dozen, and opening every one of them at start-up is how a tool becomes
        a wall. Called the moment a plugin is *installed*, because somebody
        who has just asked for it should be shown what they got rather than
        having to go and look for it in a menu.
        """
        for name in self._panes:
            self.panes.show(name, floating=True)

    # --- somewhere to press --------------------------------------------------------------
    def add_menu_action(
        self, text: str, callback: Callable[[], None], tooltip: str = ""
    ) -> QAction:
        """An entry under Plugins > <the plugin's name>, so each plugin's own are together."""
        action = self.window.plugin_menu(self.plugin).addAction(text, callback)
        action.setToolTip(tooltip)
        self._actions.append(action)
        return action

    def add_toolbar_button(
        self, text: str, callback: Callable[[], None], tooltip: str = "", checkable: bool = False
    ) -> QAction:
        action = self.window.connect_bar.addAction(text)
        action.setToolTip(tooltip or text)
        action.setCheckable(checkable)
        action.triggered.connect(callback)
        self._actions.append(action)
        return action

    # --- joining in with what is already there ---------------------------------------------
    def add_trace_labeller(self, labeller: Callable) -> None:
        """Name frames in the trace: ``f(frame) -> str | None``.

        Applied to every trace pane, the ones already open and the ones opened
        later, because a second trace showing different names from the first
        would be a puzzle rather than a feature.
        """
        self._labellers.append(labeller)
        self.window.add_trace_labeller(labeller)

    def add_field_widget(self, kind: str, widget_class: type) -> None:
        """An eighth way for a pane to show an object.

        The seven built in cover every configuration screen we know of, which
        is not the same as every screen there will ever be.
        """
        from pycangui.ui import field_widgets

        field_widgets.BY_KIND[kind] = widget_class
        self._widget_kinds.append(kind)

    # --- doing something slow --------------------------------------------------------------
    def run_in_background(self, job: Callable[[], Any], done: Callable[[Any, Any], None]) -> None:
        """Run ``job`` off the GUI thread and call ``done(result, error)`` on it.

        A plugin that reads five hundred objects on the GUI thread freezes the
        window until it has finished, and a frozen window is indistinguishable
        from a crashed one.

        The CANopen worker, which is what makes the requests sequential with
        the ones the panes make. A plugin doing UDS work wants
        ``ctx.uds.background`` instead, for the same reason applied to the
        other protocol.
        """
        self.canopen.background(job, done)

    # --- pycangui's own traffic: paused, and stopped -----------------------------------------
    @property
    def paused(self) -> bool:
        """Whether pycangui's own traffic is paused: see on_pause."""
        return self.ctx.pause.paused

    def on_pause(self, callback: Callable[[bool], None]) -> None:
        """Be told when pycangui's own traffic is paused, and when it goes on.

        During a flash, or by hand from the status bar. What pycangui does by
        itself -- polling, SYNC and TIME, reading a node unasked -- is held
        back until it lifts; a plugin that polls or repeats something should
        do the same. What somebody does by hand is never held. API 2.
        """
        self.ctx.pause.changed.connect(callback)
        self._on_pause.append(callback)

    def on_stop_all(self, callback: Callable[[], None]) -> None:
        """Be told when somebody asks for everything that repeats to stop.

        For good, unlike a pause: polling unticked, a demand taken away,
        anything this plugin keeps sending stopped until it is asked for
        again. API 2.
        """
        self.ctx.pause.stop_all_requested.connect(callback)
        self._on_stop_all.append(callback)

    def hold_traffic(self, why: str) -> None:
        """Pause pycangui's own traffic while this plugin does ``why``.

        For work that the bus being quiet matters to -- a firmware download.
        It lifts when ``release_traffic(why)`` is called, or the plugin is
        unloaded, and not before: a pause set by hand meanwhile stays. API 2.
        """
        if why not in self._holding:
            self._holding.append(why)
        self.ctx.pause.hold(why)

    def release_traffic(self, why: str) -> None:
        """This plugin no longer needs the pause it took for ``why``. API 2."""
        if why in self._holding:
            self._holding.remove(why)
        self.ctx.pause.release(why)

    # --- looking like the rest of pycangui, and doing what it does (API 3) ---------------------
    # So that a plugin imports nothing of pycangui's: what it imports from a
    # module can be renamed or moved by the next release, and a plugin in its
    # own repo would find out by failing to load.
    def with_icon(self, thing: Any, name: str) -> Any:
        """Give a button or menu item one of pycangui's icons, by name: ``"start"``.

        Drawn in the text colour, and redrawn when the theme changes or icons
        are turned off, as the built-in panes' are. Returns ``thing``, so it
        can wrap the line that makes it. API 3.
        """
        from pycangui.ui import icons

        return icons.beside(thing, name)

    def mono_font(self):
        """pycangui's fixed-pitch font, at the size the rest of its text is. API 3."""
        from pycangui.ui import fonts

        return fonts.mono()

    def signal(self, group: str, name: str, value: float, unit: str = "") -> None:
        """A value for Signals and Plot, timed now on the clock frames are timed
        on: listed under ``group``, plotted, exported and shared like any other
        signal. For values read over and over, as polling does. API 3."""
        self.signals.push(group, name, self.bus.now(), float(value), unit)
        self.signals.updated.emit()

    def emcy_text(self, code: int) -> str:
        """What CiA 301 calls an emergency error code, or its category. API 3."""
        from pycangui.canopen.emcy import describe_code

        return describe_code(code)

    def poller(self, parent=None):
        """Something that reads the same objects over and over, as custom panes do.

        Its keys are whatever the plugin reads by; it emits ``asked(key)``
        (``read(index, sub)`` for an ``(index, sub)`` key) and is told
        ``answered(key)``, so no read goes out before the last came back.
        ``MIN_HZ``, ``MAX_HZ`` and ``DEFAULT_HZ`` for a rate box, and
        ``rate_text()`` for beside it. Held back while pycangui is paused only
        if the plugin calls ``set_paused``: see ``on_pause``. API 3.
        """
        from pycangui.custom_panes.polling import Poller

        return Poller(parent)

    # --- a device, by whatever protocol reaches it (API 3) -------------------------------
    def devices(self) -> list:
        """The devices there are: each CANopen node now, and the devices a plugin
        for another protocol provides. See ``pycangui.core.device.Device``. API 3."""
        return self._devices.devices()

    def device(self, key):
        """One device by its ``key`` (a CANopen node's is its node ID), or None. API 3."""
        return self._devices.device(key)

    def add_device_provider(self, provider) -> None:
        """Add devices of this plugin's own to the list: a
        ``pycangui.core.device.DeviceProvider``. Its devices' keys must not be
        ints, which are CANopen node IDs. Taken out when the plugin is unloaded,
        each device that can still be reached saying ``leaving`` first. API 3."""
        self._devices.add_provider(provider)
        self._providers.append(provider)

    def on_devices_changed(self, callback: Callable[[], None]) -> None:
        """Be told when which devices there are changes. Not on every heartbeat:
        only when one appears or goes. API 3."""
        self._devices.changed.connect(callback)
        self._on_devices.append(callback)

    def on_bus_lost(self, callback: Callable[[], None]) -> None:
        """Be told when the bus is disconnected, by whoever or whatever. API 4.

        Through here rather than ``bus.disconnected`` so that it is
        disconnected when the plugin is unloaded. A pane's own method is
        dropped by Qt when the pane goes, as with ``on_devices_changed``.
        """
        self.bus.disconnected.connect(callback)
        self._on_bus_lost.append(callback)

    # --- asking, and files (API 4) ---------------------------------------------------------
    def ask(self, title: str, text: str, parent: QWidget | None = None) -> bool:
        """A yes-or-no question; True for Yes. API 4.

        pycangui's own boxes, which repeat the title inside the box: macOS
        does not show a message box's title, and a question that was only in
        the title bar arrived there as an explanation with Yes and No under it.
        """
        answer = messages.question(parent or self.window, title, text)
        return answer == messages.Button.Yes

    def inform(self, title: str, text: str, parent: QWidget | None = None) -> None:
        """Something to read and dismiss, in pycangui's own box. API 4."""
        messages.information(parent or self.window, title, text)

    def _file_kind(self, kind: str) -> str:
        """Each plugin's own folders to remember, apart from pycangui's."""
        return f"plugin.{self.plugin}.{kind}"

    def open_file(
        self,
        caption: str,
        filter: str = "All files (*)",
        start: str | Path = "",
        kind: str = "files",
        parent: QWidget | None = None,
    ) -> str:
        """Ask for a file to read; "" if nobody chose one. API 4.

        Opened where this ``kind`` of file was last chosen -- remembered per
        workspace, as pycangui's own dialogs are, and with the file type --
        or at ``start``, a path the plugin already has, when it is given.
        """
        return folders.open_file(
            parent or self.window,
            self.ctx,
            self._file_kind(kind),
            caption,
            filter,
            self.ctx.user_dir,
            start,
        )

    def save_file(
        self,
        caption: str,
        filter: str = "All files (*)",
        start: str | Path = "",
        kind: str = "files",
        suggested: str = "",
        confirm_overwrite: bool = True,
        parent: QWidget | None = None,
    ) -> str:
        """Ask where to write a file; "" if nobody chose. API 4.

        As ``open_file``, with ``suggested`` a name to offer, and
        ``confirm_overwrite=False`` for a plugin that asks about a file
        already there itself.
        """
        return folders.save_file(
            parent or self.window,
            self.ctx,
            self._file_kind(kind),
            caption,
            filter,
            self.ctx.user_dir,
            suggested,
            start,
            confirm_overwrite,
        )

    # --- its own settings, and its own name in the console (API 3) -------------------------
    # ``settings`` (set in __init__): get(key, default), set(key, value),
    # keys() and remove(key), kept in the workspace's settings under
    # ``plugins.<the plugin>.``, so another plugin's keys cannot collide with
    # these and moving to another workspace takes them along. Left when the
    # plugin is uninstalled, as a program's settings are. API 3.

    def add_console_name(self, name: str, obj: object) -> None:
        """Put ``obj`` in the Python Console and in scripts as ``name``.

        Taken out again when the plugin is unloaded. Refused if pycangui or
        another plugin already uses the name: a script written against
        ``canopen`` must not find a plugin's object there instead. API 3.
        """
        if not name.isidentifier() or keyword.iskeyword(name):
            raise ValueError(f"{name!r} cannot be a name in Python")
        taken = self.window.plugin_names.get(name, self._console_names.get(name))
        builtin = name in self.window._console_namespace() and taken is None
        if builtin or (taken is not None and name not in self._console_names):
            raise ValueError(f"{name!r} is already a name in the Python Console")
        self._console_names[name] = obj
        self.window.plugin_names[name] = obj
        if (console := getattr(self.window, "console", None)) is not None:
            console.namespace[name] = obj

    def add_hooks(self, module: str, defaults: str | Path) -> None:
        """This plugin's hooks, as ``hooks/<module>.py`` in the workspace.

        ``defaults`` is the file of them as the plugin ships it, relative to
        the plugin's folder or absolute. Every function in it whose name does
        not start with ``_`` is a hook, and takes ``ctx`` by keyword as
        pycangui's own do; call one with ``app.hooks.call(module, name, ...)``.
        The workspace copy is the user's to edit, kept up to date like the
        built-in hook files, and left behind when the plugin is uninstalled.
        Refused if pycangui or another plugin has a hook module of that name.
        API 3.
        """
        path = Path(defaults)
        if not path.is_absolute() and (record := self.window.plugins.loaded.get(self.plugin)):
            path = record.path.parent / path
        self.hooks.add_module(module, path)
        self._hook_modules.append(module)

    # --- a program of its own beside pycangui (API 3) ------------------------------------
    def helper(
        self,
        program: str | Path,
        *args: str,
        port: bool = True,
        on_ready: Callable[[int | None], None] | None = None,
        on_exit: Callable[[int], None] | None = None,
        timeout: float = 10.0,
    ):
        """Run ``program`` from the plugin's folder beside pycangui, and look after it.

        ``program`` is relative to the plugin's folder (``.exe`` may be left
        off on Windows); a ``.py`` file runs with pycangui's Python, which the
        Windows build does not have. Since API 4 one named for this computer's
        processor -- ``bin/helper-arm64`` beside ``bin/helper-x86_64`` -- is
        taken before the bare name, and one built for another machine is
        refused with ValueError, saying what it is built for. With ``port`` (the default), the first
        line it prints must be the port it listens on: ``on_ready(port)`` is
        called with it, and a helper that prints none within ``timeout``
        seconds is stopped. Without, ``on_ready(None)`` is called once it has
        started. Everything else it prints goes to the Event Log.

        It is stopped when the plugin is unloaded and when pycangui closes:
        its stdin is closed, and it is killed if it has not gone a second
        later. If it stops on its own, the Event Log says so and the user is
        offered a restart -- or ``on_exit(code)`` is called instead, if
        given. With ``port``, the first line it reads on stdin is a token,
        new each start: it should take only a connection that says it. Returns
        the helper: ``port``, ``token``, ``running``, ``stop()`` and
        ``start()``. API 3.
        """
        from pycangui.ui import plugin_helper

        folder = Path(self.window.plugins.loaded[self.plugin].path).parent
        made = plugin_helper.Helper(
            self,
            plugin_helper.command(folder, program, args),
            folder,
            port=port,
            on_ready=on_ready,
            on_exit=on_exit,
            timeout=timeout,
        )
        if not self._helpers:
            # After every plugin's ``on_closing``, not among them: a last write
            # to a device another plugin provides goes through this helper.
            self.window.closing_last.connect(self._stop_helpers)
        self._helpers.append(made)
        made.start()
        return made

    def program(self, name: str | Path) -> Path:
        """The file in the plugin's folder to run for ``name``, for a plugin
        that runs a program itself rather than through ``helper``: the one
        built for this computer, picked as ``helper`` picks it --
        ``bin/tool-arm64`` before ``bin/tool-x86_64`` on an ARM computer,
        ``.exe`` added on Windows, the bare name last. FileNotFoundError if
        there is none, ValueError saying what it is built for if there are
        only ones for another machine. API 4.
        """
        from pycangui.ui import plugin_helper

        folder = Path(self.window.plugins.loaded[self.plugin].path).parent
        return plugin_helper.find(folder, name)

    def _stop_helpers(self) -> None:
        for helper in self._helpers:
            helper.stop()

    # --- saying something -------------------------------------------------------------------
    def log(self, message: str) -> None:
        self.ctx.events.information(f"{self.plugin}: {message}")

    def warn(self, message: str) -> None:
        self.ctx.events.warning(f"{self.plugin}: {message}")

    def error(self, message: str) -> None:
        self.ctx.events.error(f"{self.plugin}: {message}")

    def report_failures(
        self, title: str, failures, tried: int | None = None, parent: QWidget | None = None
    ) -> None:
        """When a batch of writes or reads is over: each failure in the Event
        Log, and one dialog listing them all, rather than one per failure or
        none at all. ``failures`` is ``(what, why)`` pairs, and none says
        nothing; ``tried`` is how many there were, for "2 of 7"."""
        failures = [(str(what), str(why)) for what, why in failures]
        if not failures:
            return
        for what, why in failures:
            self.warn(f"{title}: {what}: {why}")
        listed = "\n".join(f"{what}: {why}" for what, why in failures[:FAILURES_LISTED])
        more = len(failures) - FAILURES_LISTED
        if more > 0:
            listed += f"\n... and {more} more, in the Event Log."
        head = f"{len(failures)} of {tried} failed:" if tried else f"{len(failures)} failed:"
        messages.warning(parent or self.window, title, f"{head}\n\n{listed}")

    # --- and taking it all back ----------------------------------------------------------------
    def remove_all(self) -> None:
        """Undo everything this plugin added. Called before it is loaded again."""
        # First, while its panes and helpers are still there: a device's
        # ``leaving`` is the last write to it, and has to be able to reach it.
        for provider in self._providers:
            self._devices.remove_provider(provider)
        self._providers.clear()
        for kind in self._kinds:
            self.panes.unregister(kind)
        self._kinds.clear()
        self._panes.clear()
        for watcher in self._watchers:
            self.panes.pane_shown.disconnect(watcher)
        self._watchers.clear()
        for closer in self._closers:
            self.window.closing.disconnect(closer)
        self._closers.clear()
        if self._helpers:
            self.window.closing_last.disconnect(self._stop_helpers)
        self._stop_helpers()
        self._helpers.clear()
        for signal, callbacks in (
            (self.ctx.pause.changed, self._on_pause),
            (self.ctx.pause.stop_all_requested, self._on_stop_all),
        ):
            for callback in callbacks:
                signal.disconnect(callback)
            callbacks.clear()
        for module in self._hook_modules:
            self.hooks.remove_module(module)
        self._hook_modules.clear()
        console = getattr(self.window, "console", None)
        for name, obj in self._console_names.items():
            if self.window.plugin_names.get(name) is obj:
                del self.window.plugin_names[name]
            if console is not None and console.namespace.get(name) is obj:
                del console.namespace[name]  # unless somebody has used the name since
        self._console_names.clear()
        for callback in self._on_devices:
            try:
                self._devices.changed.disconnect(callback)
            except (RuntimeError, TypeError):  # a pane's, gone with the pane
                pass
        self._on_devices.clear()
        for callback in self._on_bus_lost:
            try:
                self.bus.disconnected.disconnect(callback)
            except (RuntimeError, TypeError):  # a pane's, gone with the pane
                pass
        self._on_bus_lost.clear()
        for why in self._holding:
            self.ctx.pause.release(why)  # a plugin gone cannot finish what it held it for
        self._holding.clear()
        for action in self._actions:
            if (parent := action.parent()) is not None and hasattr(parent, "removeAction"):
                parent.removeAction(action)
            action.deleteLater()
        self._actions.clear()
        for labeller in self._labellers:
            self.window.remove_trace_labeller(labeller)
        self._labellers.clear()
        from pycangui.ui import field_widgets

        for kind in self._widget_kinds:
            field_widgets.BY_KIND.pop(kind, None)
        self._widget_kinds.clear()
        self.window.drop_plugin_menu(self.plugin)
