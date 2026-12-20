[&larr; Contents](manual.md)

# Changes

What each version of pycangui added, changed and fixed, newest first. The format is [Keep a
Changelog](https://keepachangelog.com/en/1.1.0/), and versions are numbered as [Semantic
Versioning](https://semver.org/spec/v2.0.0.html) describes. *Unreleased* is what has been done
since the last version, and comes out in the next one.

## [Unreleased]

### Added

- **Ctrl+F1** shows the tooltip of whatever has the keyboard focus, in any window and in an open menu; **Ctrl+Shift+F1** explains the greyed controls near it.
- Warnings, errors, and the results of transfers and UDS requests are announced to a screen reader.
- Signals and Plot: *Shapes on the curves*, under *View*, tells curves apart by more than their colour.
- CAN Trace: the type of a bus error (no acknowledge, bit, stuff, form, CRC), on adapters that report it.

### Changed

- Event Log: a controller going error passive is a warning, and bus off an error.
- *Record* is in the File menu too, and reached with Tab.
- The lowest versions of the libraries pycangui needs are the ones it is tested with, among them PySide6 6.12.1, numpy 2.5 and cantools 46.

### Fixed

- A cyclic message that cannot be sent, as with no other node on the bus, keeps trying and is warned of once, rather than stopping and being reported as a bug in pycangui.
- PCAN: a bus in error, as when the other nodes go offline while a message is being sent, no longer takes a whole processor core, nor does an adapter that has been unplugged.
- PCAN: the line saying that nothing has been received says what the adapter reports.
- PCAN: the status dot goes red when the adapter itself has failed, as when it is unplugged, rather than staying green.
- PCAN: the adapter's status messages are no longer shown as frames with identifier 0x001.
- CAN Trace: an error frame shows no identifier, as it has none on the bus; the number the adapter gave it is in the tooltip, and in *Latest per ID* it no longer shares a row with a real frame of that number.
- A second, empty box no longer appears beside a tick box when its cell is clicked, in the transmit list and the other lists.
- Tick boxes: the tick grows with the text on Windows 11, boxes in lists are no longer cut off, and an unticked one in the dark is no longer blue on Windows 10 and Linux.
- The icons on buttons, and the channels' status dots, grow with the text.
- Signals and Plot: the bottom of the time axis's label is no longer cut off.
- Text cut off at large sizes: the trace's filter box, the UDS padding box, active faults, and the preview of a counter or checksum.
- Accessibility: every control in pycangui's own panes and dialogs, and in custom panes, has a name a screen reader can say.
- What a colour says is said by the text too: a changed value is in bold italics, and a failed check, an unreadable parameter and a message not in use say so in words.
- Tab leaves a table and the Console, where the keyboard could not get out before; the arrow keys move between a table's cells.
- **Alt+Down** or **F4** opens what is under the arrow beside a button such as *Unlock* or *Replay*, which only the mouse could open.
- Dialogs open tall enough for their contents, with the keyboard on the first thing in them, and Tab takes the buttons in the order shown.
- Custom panes: the tick in a changed tick box can be seen.
- Changing the theme while pycangui is running changes the whole window, rather than leaving parts of it in the old colours.
- Red, amber, green, grey and purple text has a shade for the light theme and one for the dark, so it can be read on both, as has the dot of a filtered channel.
- The buttons of CANopen and of Signals and Plot go on to another line when there is no room, so every pane fits a 1280 pixel screen at 200 % text.
- *Connect* and the rest of the toolbar are reached with the keyboard when large text has pushed them behind its arrow.
- Where the keyboard is can be seen in an empty list, the Event Log and a row of tabs, and Tab no longer stops on nothing at the edge of a pane.
- A curve plotted after another was taken off could be in the same colour as one still there.
- `--help` and a mistake on the command line are answered without a screen, and a `--run` quit at the notice no longer exits with 0.
- The *Counter and checksum* and *CANopen settings* dialogs scroll when taller than the screen, with their buttons in sight.

## [0.8.0] - 2026-12-07

### Added

- DAQ lists for XCP and CCP: a measurement polled, or sent by the ECU on one of its events, with the ECU's timestamps over XCP; static, predefined and stored (resume) lists, and the rate from the A2L. Both demo slaves have them.
- XCP on CAN FD; the A2L's `DAQ` block and DAQ identifiers, where the slave does not describe them.
- XCP: *Find* (GET_SLAVE_ID), GET_ID of every kind, and the slave's own A2L uploaded and loaded.
- XCP Transfer tab: the slave's flash sectors read, a flash driver downloaded, compressed or encrypted areas, and *Slave verifies* (PROGRAM_VERIFY).
- XCP Pages tab: *Store* and *Freeze*; a bit-masked value written in one step with MODIFY_BITS.
- A2L structures (`TYPEDEF`, `INSTANCE`), cuboids, `CURVE_AXIS` and `RES_AXIS`, and axis points stored as differences.
- A graph under each curve, map and axis table; calibration sets saved, loaded and compared as DCM.
- Simulated nodes: a node file's `ACTIONS` under *Act*.
- Plugin API 4: one dialog for a batch's failures, pycangui's message boxes and file dialogs, panes by name, being told the bus went, and a helper program per processor.
- Packages for candleLight, CANalyst-II, neoVI and NI-XNET adapters come with pycangui; *Adapters and systems* in the manual.

### Changed

- *Install and manage plugins...* comes first and stays open; the plugin lists are at the top, listing all they offer, with updates marked.
- A plugin's `REQUIRES` packages are installed from ready-made downloads only on Windows and macOS.
- Python 3.15 needs PySide6 6.12.1.
- CI: each release is also tested on Linux and Windows on ARM, and on Windows with Python 3.12, 3.13 and 3.15.

### Fixed

- XCP: an event during a command no longer fails it; a session the slave ends leaves pycangui disconnected; a checksum too big for the slave is summed in blocks; ERR_RESOURCE_TEMPORARY_NOT_ACCESSIBLE is asked again.
- An A2L `AXIS_PTS` that no table uses is read in full, not its first point alone.
- Seed and key DLLs are matched by processor: on Windows on ARM an x64 DLL goes to an x64 Python.
- A plugin with compiled code for another system, processor or Python is refused, saying what it is built for.
- Installing or reloading a plugin leaves the other plugins' panes open where they were; detaching a floating pane keeps it where it is.
- The listener that takes files from a second pycangui could never be freed; the demo XCP slave's ERR_ACCESS_DENIED is 0x24; the MDF reader message names the Python and processor.

## [0.7.0] - 2026-12-01

### Added

- Plugin API 3: devices, and devices a plugin provides by a protocol of its own; settings, Python Console names, hooks, values into Signals and Plot, needed packages (`REQUIRES` and a `lib` folder) and a helper program of a plugin's own, so a plugin imports nothing of pycangui's.
- A plugin's pane shows the plugin's version on its title bar.
- XCP and CCP calibration pages: a Pages tab lists them, ticks the ECU's and pycangui's, switches and copies them, and the connection bar says which is in use.
- CCP DNLOAD_6 and PROGRAM_6: six bytes a frame where the slave has them.
- XCP block transfer: uploads, downloads and programming in blocks where the slave offers it, so maps, memory uploads and flashing are faster.
- The CSS Electronics CANsub, on USB or Ethernet: its python-can plugin is installed with pycangui.
- CAN Transmit: rows put in order by dragging them, or with Alt+Up and Alt+Down; a row moved keeps repeating and counting.
- CANopen emergencies in Signals and Plot: one *EMCY* signal for each node, its error code named, 0 after a reset, to plot, export or send over UDP as a trigger.
- *Manage plugins*: *Check for plugins* reads plugin lists online -- pycangui's, and sites of your own -- to install or update from; any host, checked by sha256.

### Changed

- The CiA 402 plugin is 2.0, in its own repository (pycangui-cia402): it drives a device through plugin API 3 rather than reaching into pycangui.
- CI runs on every branch, not only master, and tests pull requests on macOS too.

### Removed

- Plugins supplied with pycangui, and *Plugins > Supplied with pycangui*: plugins come from the plugin lists or a zip.

### Fixed

- CAN Transmit: removing a row restarted every repeating message, and a counter below it took the count of the row above.
- A file double-clicked with pycangui open could open a second pycangui when the first answered quickly: the answer was missed.
- On Linux and macOS, a plugin's own program could not run once installed: installing lost its permission to run.
- On Windows, a plugin carrying its program for both Windows and Linux ran the Linux one, which failed: the `.exe` is run now.

## [0.6.2] - 2026-11-25

### Fixed

- A frame nobody acknowledges no longer floods the Event Log: an adapter's warnings that take turns, and the bus reader's error, are each said once and then counted.
- Connecting with the channel left empty, on an adapter that needs one (IXXAT, Kvaser, Vector, SLCAN), says to choose one, rather than an error from inside python-can.
- An object an EDS maps into a PDO but does not describe is said with the PDO that maps it, and whether that PDO is enabled, rather than canopen's bare "not found in Object Dictionary".
- A PDO keeps a mapped object the EDS does not describe: what follows it decodes at the right bits, the PDO tab shows it, and writing the PDO back no longer removes it.

## [0.6.1] - 2026-11-19

### Changed

- Questions and ideas are issues, with a *Question or idea* form, rather than Discussions; the links to Discussions are gone.

## [0.6.0] - 2026-11-18

### Added

- XCP / CCP pane: a *Transfer* tab to flash a file, upload memory and check it with BUILD_CHECKSUM, by the A2L's areas and order, which can be overridden.
- The demo XCP and CCP slaves have flash, and answer the programming and checksum commands.
- Python Console: several lines at once (Shift+Enter, or pasted), output shown as it is printed, and **Stop**.
- *Save all...* on the right-click of the Event Log, the Python Console and an ASCII log.
- XCP: seeds and keys longer than a frame, slaves with two- or four-byte elements, GET_STATUS on connecting, and `MAX_DLC_REQUIRED` padding.
- XCP / CCP: the A2L's EPK is compared with the slave's on connecting, and a different one is warned about.
- XCP / CCP: curves and maps, with their axes (kept with them, shared or fixed), opened as tables to read and write; record layouts are read in full, counts kept in the slave included.
- XCP / CCP: COMPU_TAB tables, FORM formulas and RAT_FUNC with a square are worked out, where they were shown raw.
- The demo device has a curve and a map.
- XCP / CCP: a *Group* box shows one of the A2L's GROUPs or FUNCTIONs at a time.
- XCP / CCP: values are shown to the A2L's FORMAT and with its PHYS_UNIT; ASCII characteristics are read and written as text.
- XCP: a command whose answer is lost is sent again after a SYNCH, with the memory pointer put back; a busy slave is asked again; the timeouts T1 to T7 come from the A2L's PROTOCOL_LAYER.
- XCP: connecting asks GET_ID for the slave's A2L, and says it.
- XCP / CCP: the A2L is watched, and a change on disk asks whether to read it again; *A2L > Reload* does so by hand, keeping plot ticks and open tables.
- Loaded databases are watched, and a change on disk asks whether to read them again, once for all that changed together.
- Custom panes over an XCP or CCP slave, by A2L name: measurements read and polled into Signals and Plot, characteristics written, curves and maps opened as tables.
- Custom panes over a UDS ECU: data identifiers read, polled and written, through the `did_*` hooks; a `text` field kind.

### Changed

- Python 3.15: the optional MDF reader installs there too.
- XCP / CCP: the *A2L* button is on its own row above the tabs, since the Transfer tab uses the file too.
- The Python Console's Clear button is gone: *Clear all* on its right-click does the same.
- The Replay menu shows the file loaded, ticks it in a *Recent files* submenu, and has icons; *Loop* is with the speeds.
- CANopen firmware download is a *Firmware* tab of the CANopen pane, no longer a plugin; a device's own sequence is set by firmware hooks in `hooks/canopen.py`, chosen by the node's identity.

## [0.5.2] - 2026-11-12

### Added

- CiA 402 plugin (1.12): *Poll* reads the demand of the mode in use (0x6062, 0x6043, 0x606B or 0x6074) beside the actual values, and a fault shows the drive's error code (0x603F).
- CiA 402 plugin (1.11): the selected node's NMT state beside it, with Pre-operational and Start; a warning when an enabled RPDO carries the controlword, the mode or the target.
- Icons on the controls that had none: LSS, Identify, Apply DCF, Compare, UDS Open and Values, J1939 Claim, Counter / checksum, and the CiA 402 (1.10) and firmware (1.4) plugins' buttons.

### Changed

- Each plugin's panes are in its own menu under *Plugins*, ticked as in the View menu.
- *Disconnect* on the last connected channel while recording asks whether to stop the recording, keep it, or cancel.
- CAN Trace's search box keeps its width while there is empty space beside it.
- *Report a bug...* only opens GitHub's bug form, and *Help > Diagnostics...* only opens the report: neither copies it or writes to the Event Log; *Copy* does.
- CANopen *Write to node* in the PDO tab writes every edited PDO, shaded until written; a refused one stays edited, and edits survive a re-read.
- CANopen *Apply DCF* writes each PDO switched off, mapped, then switched on, as CiA 301 asks, and offers Pre-operational first to an Operational node.
- A CANopen node with no heartbeat says its NMT state is not known, and why.
- The demo CANopen device refuses a PDO change made in the wrong order, as a real one may.
- The right-click menu of every text box uses pycangui's icons for Undo, Cut, Copy, Paste and Select All, not the system's.
- Icons are now Microsoft's Fluent UI System Icons, shipped with pycangui: the same on Windows, Linux and macOS, where Linux had only some.

### Fixed

- Switching workspace no longer keeps the old window in memory.
- CiA 402 plugin (1.12): position and velocity are shown in the drive's own units, from 0x60A8 and 0x60A9, not always as counts.
- CiA 402 plugin (1.12): *Set target* takes off a halt the pane left, so the drive follows the new target.
- CiA 402 plugin (1.11): Velocity mode (2) sets its own target, 0x6042, turns on the ramp bits it needs to move, and shows its own speed, 0x6044, in rpm.

## [0.5.1] - 2026-11-08

### Added

- *Clear* on the right-click of the Python Console and ASCII Log, as on the Event Log.
- *Report a bug...* in *Help > Diagnostics*: copies the report and opens GitHub's bug form.
- Standard icons beside the words on common buttons and menu items: Clear, Copy, Save, Add, Remove, Send, Stop and more. *Tools > Settings > Show icons* turns them off.
  The CiA 402 (1.9) and firmware (1.3) plugins have them too: *Update...* in *Plugins > Manage plugins...*.

### Changed

- *Stop all cyclic* in CAN Transmit is now *Stop all*, to save room.
- *Tools > Pause automatic traffic* reads *Resume automatic traffic* while paused, rather than showing a tick.
- A line repeated in the Event Log is said again with its count, not as "the line above".

## [0.5.0] - 2026-11-03

### Added

- The Qt style in use, greyed out in *Tools > Settings > Theme* and in *Help > Diagnostics*
  with the theme; the manual says which style each system gets.
- Signals and Plot: *Tools > Settings > UDP multicast > Signals for pyscopegui* sends
  the signals ticked in a new *UDP out* column, for pyscopegui to show and trigger on.
- CANopen: an EDS or DCF is checked as it is loaded -- mandatory objects, counts, PDO mappings,
  limits and COB-IDs -- and what is wrong is said once in the Event Log.
- CANopen: *Settings... > Wait after boot-up* holds pycangui's own reads of a node for a while
  after its boot-up, for devices that answer late.
- CANopen: *Add / Open > Scan for nodes...* finds nodes that send no heartbeat, by reading 0x1000
  from each node id, with a bar and Stop.
- UDS: *Tester present on* as a step of a flash sequence, after the extended session, turned
  off again when the sequence ends.
- CANopen: a cancelled EDS question is kept with the workspace, so that device is not asked
  about again until an EDS is loaded for it by hand.
- CANopen: a *Poll* column in the object dictionary and an *SDO poll* tick read the ticked
  objects over and over, into Signals and Plot.
- Signals and Plot: the signal list can go below the plot as well as beside it, from a new
  *View* button.
- Plots: dark to match the theme, or always light or always dark, from the same *View* button,
  with curve colours chosen to stand out on each.
- Signals and Plot: two cursors on the plot, moved by mouse or keyboard, with each signal's
  value at each, the change between them, and the lowest, highest and mean between them.
- Pausing pycangui's own traffic -- polling, CANopen SYNC and TIME, CANopen's unasked reads --
  while a UDS transfer or a CANopen firmware download runs, or by hand from the status bar's
  right-click or the Tools menu. *Stop all repeating traffic* beside it stops cyclic messages,
  polling, SYNC and TIME and plugins' own for good. Plugins (API 2) and simulated nodes
  (`on_pause`) are told of both; the CiA 402 pane halts its drive.
- Database pane: change a DBC -- messages, signals, multiplexing, value tables, nodes, signal
  groups and attributes -- saved as a new file that is read back to check it.
- CAN Trace: *Check counter / checksum...* checks a device's messages as they arrive, with
  CAN Transmit's settings: a Counter / checksum column, green or red, and faults counted in
  Signals and Plot.
- CANopen: a node's RPDOs are decoded as well as its TPDOs, in *Live PDOs* (which says which
  way each goes) and in Signals and Plot, for a bus where another master sends them.
- CANopen: *Settings... > Node ids*, the node ids whose heartbeats make a node, so another
  protocol can share the identifiers CANopen reserves for heartbeats.
- *Tools > Settings > Time on Event Log lines*: the time of day in front of each line, to the
  second, kept when it is copied.
- A `.dbc` file double-clicked in the file manager is loaded, as *File > Load DBC...* does: the
  installer's file-type tick box and *Tools > Settings* add pycangui to *Open with* for it,
  without taking it over.

### Changed

- *Tools > Settings > UDP multicast*: off, this computer only, or the local network, for
  udp_multicast channels and signals alike, sent and received; a page of its own in the manual.
- CANopen: the object dictionary's *Watch* column is now *Bookmark*, and its button
  *Bookmarked*: it marks objects to find again, and reads nothing.
- *Help > Diagnostics...* opens in a window of its own, with Refresh, Copy and Save, and says
  what is being sent -- each channel's cyclic messages, whose they are and who keeps their time --
  with the pause, polling, simulated nodes, the protocols' state, what is loaded, recent warnings
  and errors, and running threads.
- CANopen: *Store* and *Restore defaults* show their result in a box.
- CANopen: nothing goes over SDO to a node whose heartbeat says Stopped: it is refused at once,
  saying why, rather than left to time out, and the node's SDO commands are greyed with the
  reason in their tooltip. Identifying it and reading its PDOs wait until it leaves Stopped. A
  boot-up counts as Pre-operational.

### Fixed

- All tick box indicators grow with the text size.
- Accessibility: the channel's + and - buttons have names a screen reader can say, Pin and
  Detach are reached with Tab, and the plot's legend and time box grow with large text.
- CANopen: two PDO configuration reads of one node queued together -- a boot-up during an EDS
  load -- say the configuration changed once, when both are done; CAN Transmit could rebuild
  its rows from a mapping half read.
- *Help > Diagnostics*: the demo device was always reported as running.
- Cyclic messages are stopped one at a time when a channel closes, and one that will not stop --
  possible where the adapter keeps the time itself -- is said in the Event Log rather than
  leaving the rest running.
- Selecting another channel stops cyclic messages and CANopen SYNC and TIME on the channel left
  behind, which stayed open and went on carrying them with nothing ticked for them.
- CAN Transmit: an extra transmit pane closed for good stops its cyclic messages; they went on
  with no row left to untick, out of reach of *Stop all cyclic*.
- CANopen: a frame on 0x701-0x77F that is not a heartbeat -- one byte, carrying a state -- is
  no longer taken for a node, listed, identified and sent SDO.
- Event Log: the SDO lines the CANopen library writes say which node and object they are
  about, *Node 5, 1018:01: Transfer aborted...*. Two nodes timing out showed as one error,
  the second taken for a repeat of the first.

## [0.4.1] - 2026-10-18

### Fixed

- CAN Transmit: a node's RPDOs read again, as at its boot-up after an NMT reset, no longer
  rebuild the list unless something in it changed: cyclic messages stopped with nothing said,
  a selected row lost its selection, and a value chosen from a menu was lost.

## [0.4.0] - 2026-10-18

### Added

- Python 3.15: pycangui runs and is tested on it; the optional MDF reader cannot be installed
  there yet.
- *Tools > Settings > Add shortcut to desktop* on Windows; both shortcuts for a pip
  installation too.
- *File > Workspace > New...* starts an empty workspace.
- *File > Run script...* and *File > Recent scripts*, the last five run in the workspace.
- A **Database** pane: the messages and signals of the loaded databases, each message's bit
  layout, and live values.
- CANopen **DBC** menu: a CAN database of the network's PDOs, heartbeats and emergencies, or
  of the selected node or DCF alone (also on its right-click).
- The *udp_multicast* Channel list offers the group [pyscopegui](https://github.com/davhodg/pyscopegui)
  sends the CAN it decodes from a scope to.

### Changed

- CANopen: a file's *Save* is in the DCF menu, named for the file, and *Save DCF...* on a
  file saves it as a new DCF, in place of the two buttons under the list.
- CANopen: a node's RPDOs, emergency COB-ID and heartbeat time are read from it with its
  TPDOs, and again at boot-up; *Settings...* can turn the reading off.
- The launchers no longer ask about a Start menu entry: the first start says in the Event
  Log where a shortcut is made.

### Fixed

- CANopen: a PDO moved off its default COB-ID keeps its own name -- node 1's TPDO5 on 0x123
  was named as node 35's RPDO in Signals and Plot and in a saved DBC.
- On Python 3.15, the Channel list finds attached adapters again (IXXAT and Vector among them),
  and a Vector channel connects.
- CAN Transmit: a message with a counter or a checksum keeps its period while the window is busy.
- CAN Transmit: double-clicking a named value offers its names as a menu, which no longer
  shuts as it opens on Windows; *Type a value...* or F2 is for a number.
- In the Windows 11 style, a cell being edited no longer shows its old value under the new one.
- A *udp_multicast* channel opens, shows what pycangui sent as sent, and works on
  Windows, so frames can be shared with other python-can programs, on the computer
  or the local network.
- A plugin behind the one pycangui ships was also said to differ from it at the same version.
- The first start after the launcher installs libraries says why it is slow, rather than
  listing the download as a slow step.
- Installing the MDF reader on Windows and macOS says at once when it has no ready-made
  download for the Python in use, rather than failing to build it.
- The launchers offer to set `.venv` up again when the Python it was made with has gone, and a
  failed first setup leaves no half-made `.venv`.

## [0.3.0] - 2026-10-12

### Added

- UDS: a download can be run as a **sequence** -- sessions, unlocks, DTC setting, communication,
  bitrate, fingerprint, erase, check and reset, ticked in *Before* and *After* menus.
- UDS: **Check** asks whether a bitrate is possible without changing to it.
- **DCF compare** is part of pycangui, not a plugin: *Compare...* in the CANopen pane. A copy
  of the plugin left in a workspace is no longer run.
- XCP / CCP: arrays and value blocks, named values, bit masks, address extensions, the A2L's
  byte order and included files are read; curves and maps are listed, in grey.
- XCP / CCP: **IDs from A2L**, and a value outside the A2L's limits is asked about before it
  is written.
- XCP / CCP: loading a large A2L shows its progress, and can be cancelled while it is read.
- *Tools > Settings > Column widths*: **Manual** makes list columns draggable and remembered.
- Plot: a Y axis whose signals share named values is marked with the names; right-click the
  plot to turn it off.
- An accessibility statement, `ACCESSIBILITY.md`, and a form for reporting a barrier.

### Changed

- Lists and hex boxes follow the system's text size, and a pane's float and close buttons
  are as tall as its title. The CiA 402 plugin's values do too (plugin 1.7).
- A floating or detached pane that would open partly off the screen is brought onto it.
- The toolbar's second *Channel* box, the adapter's, is labelled *Port*.
- Event Log: a warning's line begins *Warning:* and an error's *Error:*, as well as being
  coloured.
- The status bar says the signal history limit is per signal and the samples a total.
- CAN Transmit: no *Ext* column -- an id above `7FF`, or written in eight digits, is 29-bit;
  a DBC row's database file is in its tooltip, not the Unit column.
- CAN Transmit: a counter or checksum in a DBC signal is shown by position, *count 52:4*,
  with the name in the tooltip.
- Plot: a long time axis reads in minutes and hours, *12:30* and *1:02:30*, not thousands
  of seconds.
- Signals and Plot: the Rate of a signal that has stopped arriving is 0.
- CANopen: the per-node commands are in four menus -- Node, Access, EDS, DCF -- with
  *Add / Open* and *Remove* above the list; double-clicking a node's Access column reads
  its level.
- CANopen: NMT and the producers are framed; TIME is always there, with no setting to show it.
- CANopen: the `object_display` hook is told which node it is for.
- UDS: ECU control is a tab; in J1939 addressing the worked-out identifiers are one line,
  not three boxes; *Read all* for DTCs is under the arrow of *Read*.
- XCP / CCP: loading an A2L and removing it are under one *A2L* button, beside its name;
  the seed and key DLL is under the arrow of *Unlock CAL*, and of *Unlock* in the UDS pane.
- XCP / CCP: no 29-bit box -- an id above `7FF`, or in eight digits, is 29-bit.
- Simulated nodes each run on a thread of their own, and answer while the window is busy.

### Fixed

- Switching workspace frees the window it leaves, which used to stay in memory until exit.
- A pane closed in a window of its own opens straight into it, without appearing elsewhere first.
- *View*: a detached pane was shown unticked while open, and picking it did not bring it forward.
- In the dark on Windows 10, a tick box in a list has an outline and can be seen.
- J1939: the address, priority, destination and data boxes could be too narrow for what they hold.
- DCF compare says in a box, not only the Event Log, why nothing was compared.
- XCP / CCP: characteristics in a standard A2L were not listed at all.
- *Help > Licences* was empty of the licence and notice in a copy installed with pip.
- XCP and CCP: a command could time out while the window was busy, though the slave had answered.

## [0.2.0] - 2026-10-04

### Added

- CANopen **Open DCF/EDS...**: edit a configuration file's values and PDOs with no node or bus.
- Open a DCF or EDS from the command line or by double-click, with *Open with* registered by
  the installer or *Tools > Settings*.
- CANopen **Read EDS from node** (object 0x1021).
- CANopen **TIME** producer and **SYNC counter**, set up in *Settings...*.
- A **CANopen log** tab: every SDO, NMT, SYNC, state change, emergency and LSS step.
- CANopen **Remove node**, and *Move up* / *Move down* for PDO mapped objects.
- UDS **functional requests**, and a **baud rate change** that follows the ECUs and comes back;
  the top row shows the rate in use meanwhile.
- Signals and Plot: optional **Min**, **Max**, **Count** and **Rate** columns.
- **Signal history** limit in *Tools > Settings*, up to five million samples per signal.
- Custom panes: **Write all**, and *Read all* asks before discarding unwritten changes.
- Command line `--workspace`, `--run` and `--skip-start-warning`; `wait()` for scripts.

### Changed

- The protocol panes open in a window of their own the first time.
- The Event Log keeps everything, with *Clear* on its right-click; a library line repeated over
  and over is shown once and then counted.
- The CiA 402 (1.6) and DCF compare (1.2) plugins are updated: *Update...* in *Plugins > Manage plugins...*.
- CANopen *Read all* and *Save DCF* include DOMAIN objects, and they and *Apply DCF* show
  progress, can be stopped, and report failures by abort code.
- CANopen buttons that cannot act say so in a box, not only in the Event Log.
- CANopen *Settings...* logs only what changed, and offers to restart a running SYNC.
- CANopen *Read PDO config* reads both directions; the NMT button says who it goes to.
- Named values read the same everywhere, name first: *Run (1)*.
- CAN Transmit: named-value pick-lists, counter and checksum bytes tinted, a typed period,
  the source DBC shown, and buttons greyed until a row is selected.
- A DBC message clashing with one already loaded is reported in the Event Log.
- Plot: one **Time** choice (*Follow*, *All*, *Manual*), an *Export...* button, and *Plot all* /
  *Unplot all* on right-click.
- CAN Trace: *Live refresh*, *Slow refresh* or *Paused* in one choice; Data column sized for
  eight bytes.
- ASCII Log: **Send enable** and **Send disable** buttons. CiA 402: *Poll* is a tick box.
- J1939: **Request stop broadcasts (DM13)** is a tick box; DM4 with no freeze frames shows what came;
  no answer and a refused request are warnings.
- *Tools > Settings* submenu; the installer's desktop shortcut is ticked by default.
- Demo nodes use vendor and manufacturer ID 0, assigned to nobody.
- Code signing policy, code of conduct and build attestations for releases.

### Fixed

- CANopen object dictionary: only the value column can be edited.
- NMT could not be sent to all nodes once a node was listed.
- A TPDO enabled after the first read was not decoded; one also in a DBC was decoded twice.
- Removing a DBC left its signals in Signals and Plot.
- A CRC in a DBC signal was computed over the wrong bytes.
- A library that is installed but fails to load is reported as such.
- About wrapped long paths.
- A PDO object mapped with fewer bits than its type was not decoded, and flooded the Event
  Log with library errors, as did NMT frames with no data. The object is decoded as mapped,
  and the mismatch with the EDS flagged; a frame nothing can handle is said once.
- Moving a plotted signal with data to the other Y axis failed, and the curve stopped drawing.
- DCF compare: a DOMAIN value made its column too wide to use. Long values are cut short and
  every column can be widened.

## [0.1.1] - 2026-09-29

### Added

- UDS **ECU control**: CommunicationControl and a baud rate change (LinkControl), beside reset.
- UDS **Read all DTC data**, with extended data records and snapshot DIDs sized and named by
  `hooks/uds.py`.
- J1939 **requests from a list** -- DM1 to DM5, DM11 and identification -- each answer, or none,
  reported in the Event Log, and a warning when a node answers against the standard.
- J1939 **Request address claims**, and **Stop broadcasts** (DM13), held until started.
- A recording shows the frames written and the file's size in the status bar, and says both
  in the Event Log when it stops. The status bar's frame count is now labelled *Total frames*.
- **Check for updates** asks PyPI when pycangui was installed with pip.
- **About** says where pycangui is running from: the Python, its environment, and where the
  package came from -- including a source folder's copy running in an environment that does
  not have pycangui installed.
- Badges, tags, classifiers and more links on the PyPI page.

### Changed

- The UDS pane is in tabs, and needs much less width.
- J1939 messages are sent from the tester's address, claiming it first if need be, not 0xFE.
- Recording and exporting signals suggest a file name with the date and time in it, such as
  `capture_2026-09-25_143012.blf`, rather than the same name every time.
- The Windows installer shows the third-party notices before installing, not after.
- CANopen *Add node*, LSS and SYNC with no channel connected say it is the channel that is
  not connected, and *Add node* says so before asking for a node id.

### Fixed

- UDS extended data (0x06) and snapshot (0x04) reports, which could not be read.
- J1939 DM2 answers were shown as active faults.
- Installing the MDF reader on first use froze the window for the whole download, which
  looked like a crash. pip runs in the background, says what it is doing, and can be cancelled.
- A mistake typed in the Python Console was reported as a bug in pycangui.
- A development build from TestPyPI was taken as newer than the release it leads to.

## [0.1.0] - 2026-09-27

The first release, on PyPI (`pip install pycangui`) and as a Windows installer.

### Added

- **Live trace** of every connected channel on one clock, CAN FD included, with filtering that
  hides rather than discards, recording to six log formats, and replay of a log onto a bus.
- **Transmit** of raw frames, DBC messages edited by signal, or a CANopen RPDO, with counters
  and checksums.
- **CANopen**: node list, object dictionary, PDO configuration, EMCY and stored faults, LSS,
  SYNC, and DCF save and apply.
- **Custom panes**: the CANopen objects a job needs, laid out as a form with labels and units,
  built from the object dictionary with no code, and polled into Signals and Plot.
- **UDS** over ISO-TP: sessions, security access, DIDs, DTCs, routines, and firmware transfer in
  either direction, with the ECU's timing kept to, or relaxed for a slow bootloader.
- **J1939**: nodes from address claims, DM1 faults with lamp status and the failure mode in
  words, multi-packet messages, requesting and sending PGNs, and SPNs decoded from a J1939 DBC.
- **XCP and CCP on CAN**: connect, seed and key, and reading and writing A2L measurements and
  characteristics by polling.
- **Seed and key** from a hook or from a seed and key DLL, 32-bit included, for UDS, XCP and
  CCP.
- **ASCII Log**: any CAN identifier read as text.
- **Signals and Plot** from DBC decode, CANopen TPDOs or XCP and CCP polling, and out to CSV.
- **Python**: hooks with hot reload, replaceable components, a live console and *Run script*.
- **Plugins** that add a pane of their own. Three come with pycangui: CANopen firmware download
  (CiA 302-3), DCF compare, and CiA 402 motor control.
- **Simulated nodes** on a virtual bus or a real adapter, and gateways between channels.
- **Workspaces**, one per product, exported and imported as one zip.

[Unreleased]: https://github.com/davhodg/pycangui/compare/v0.8.0...HEAD
[0.8.0]: https://github.com/davhodg/pycangui/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/davhodg/pycangui/compare/v0.6.2...v0.7.0
[0.6.2]: https://github.com/davhodg/pycangui/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/davhodg/pycangui/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/davhodg/pycangui/compare/v0.5.2...v0.6.0
[0.5.2]: https://github.com/davhodg/pycangui/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/davhodg/pycangui/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/davhodg/pycangui/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/davhodg/pycangui/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/davhodg/pycangui/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/davhodg/pycangui/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/davhodg/pycangui/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/davhodg/pycangui/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/davhodg/pycangui/releases/tag/v0.1.0
