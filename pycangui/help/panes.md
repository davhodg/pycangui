[&larr; Contents](manual.md)

# Panes and layout

pycangui opens with four panes: the **CAN Trace** with **CAN Transmit** under it
and the **Event Log** beside them, and **Signals and Plot** spanning underneath.
The rest (CANopen, UDS, J1939, XCP, ASCII Log, Python Console) start hidden, because which of them you want
depends on what you have plugged in; turn any on in the **View** menu, and
*View > Reset layout* puts everything back.

One of those opens **in front of the window** the first time, at a size it can
be read at, rather than as a strip down the edge of a window that is already
full. Only the first time: dock it where you want it, and that is where it
comes back. If an update changes the set of panes, the saved arrangement
cannot be restored -- pycangui says so in the [Event Log](event-log.md) -- and
every pane is a first time again.

Panes are dockable, so drag them
where you like: the arrangement is remembered.

Drag a pane out of the window, or double-click its title bar, and it floats.
Hold **Ctrl** while dragging one, or it will dock again at the first
opportunity -- the main window is looking for somewhere to put it the whole
time. Drag it back to dock it, or use *View > Dock all panes*.

A pane that is out grows two buttons at its top right, and loses them again
when it goes back. Each says what pressing it will do, so **Pin** becomes
**Unpin** and **Detach** becomes **Attach**; hover for what they mean.

Pinning keeps a pane above every other window, pycangui's and everyone
else's -- except while pycangui is asking a question, when a pinned pane
stands down so the dialog can be seen and answered, and goes back on top
afterwards. Detaching takes it out of its dock altogether, into a window with no
parent: nothing then tries to dock it, it gets a taskbar entry of its own, and
it can be sent to another display and left there. Attaching puts it back
where it came from -- floating if that is where it was, docked if not --
while closing that window closes the pane, as closing a docked one does, and
*View* shows it again. *View > Dock all panes* gathers everything up.

The *View* menu ticks every pane that is on screen, a detached one included.
Picking a pane that is out in a window of its own brings that window to the
front -- from behind the main window, or from minimised -- and leaves it open;
picking a docked one puts it away, and picking it again brings it back.

Which panes are out on their own, and which are pinned, are remembered like
the rest of the settings: a pane left on a second monitor is still there next
time.

## More than one of a pane

*View > Standard panes* opens a second [**CAN Trace**](trace.md),
[**Signals and Plot**](signals.md), [**CAN Transmit**](transmit.md) or
[**ASCII Log**](ascii-log.md) -- the panes pycangui comes with that you can have more than one
of -- numbered after the first: CAN Trace 2, CAN Trace 3. Each has settings
of its own: its own filter, its own mode, its own plotted signals, its own
list of messages, all remembered separately. Two traces of the same capture
filtered differently, a plot per subsystem, or the background traffic a rig
needs left running beside a scratch list to try something in, are what this is
for.

Each entry reads *Additional CAN Trace*, because that is what you get: a new
pane with settings of its own, not a copy of the one you were looking at and
not the one that is already open.

A pane you open arrives **in its own window**, in front of the main one, rather
than squeezing into the space the panes already on screen were using. Drag it
into the main window to dock it, or onto another pane to tab the two together;
wherever you leave it is where it opens next time. Otherwise it behaves like
any other pane -- pin it, detach it, close it.

The four protocol panes -- CANopen, UDS, J1939 and XCP / CCP -- go further the
first time: each opens **detached**, in a window of its own with a taskbar
entry, since they are worked in beside the trace rather than on top of it.
*Attach* puts one in the main window, and from then on it opens wherever it was
left.

*View > Rename pane* calls one whatever the job calls it: two traces are much
clearer as **Drive bus** and **Errors** than as CAN Trace and CAN Trace 2, and
so are two transmit lists as **Background** and **Scratch**. An empty name
puts the default back. Only the label changes -- what identifies a pane to the
saved layout is untouched, so renaming one cannot cost you the arrangement you
were renaming.

Closing one puts it away and *View* brings it back, exactly as for the panes
that are always there. *View > Remove pane* is the other thing: it closes one
for good and forgets it. The first pane of each sort cannot be removed --
that one is the pane.

Controls whose effect is not written on them explain themselves on hover: the
UDS service behind a button, what a routine's Start actually sends, that
clearing DTCs takes the freeze frames with them, that an RPDO needs the node's
configuration read first. The obvious ones -- Clear, Remove, Connect -- are
left alone, since a tooltip repeating its label is noise.

From the keyboard, **Ctrl+F1** shows the explanation of whatever has the focus, in any window
and in an open menu; pressed again, it goes away. **Ctrl+Shift+F1** explains the greyed controls
near it, which the keyboard passes over. Both are on the *Help* menu.

On a button with an arrow beside it, such as **Replay** or **Unlock**, **Alt+Down** or **F4**
opens what is under the arrow, as it opens the list of a drop-down; **Space** presses the button.

## Column widths

*Tools > Settings > Column widths* decides how wide the columns of the lists are
-- the CAN Trace, CAN Transmit, Signals and Plot, the CANopen, J1939 and XCP
lists.

- **Automatic**, to begin with: every column is as wide as what is in it. There
  is nothing to set and nothing can be dragged, and one long name takes the room
  it needs, whatever that pushes off the pane.
- **Manual**: a column fits what is in it up to a limit, and can be dragged to
  any width. A dragged width stays -- new rows do not undo it -- and is kept
  with the workspace. Double-click a column's edge to have that column fit its
  contents again.

The last column runs to the edge of the pane either way. The CAN Trace's ID
column is wide enough for a 29-bit identifier in both, until it is dragged.

## Light or dark

pycangui follows the operating system's light or dark setting. *Tools > Settings > Theme*
overrides it -- **Light** or **Dark** -- and **Match the system** hands it back.
Which look Qt draws it in depends on the system:

| System | Style |
|---|---|
| Windows 11 | Qt's Windows 11 style, light and dark |
| Windows 10 and earlier | Qt's style for these has no dark version, so Qt's Fusion style, light and dark alike |
| macOS | Qt's macOS style |
| Linux | Usually Fusion, or the desktop's own Qt style where it sets one |

The style in use is shown greyed out at the bottom of the *Theme* menu, and in the
menu's tooltip, and *Help > Diagnostics...* gives it with the theme.
The change is immediate, and the choice is kept for you on this computer rather
than in the workspace, so a workspace you give somebody does not change their
colours.

*Tools > Settings > Show icons* puts a standard icon beside the word on
common buttons and menu items -- Clear, Save, Stop, Copy and the like -- to find
them at a glance. It is on to start with; untick it for the words alone. The words
are there either way, and the choice is kept for you on this computer. The icons
are Microsoft's Fluent UI System Icons, shipped with pycangui, so they are the same
on Windows, Linux and macOS, drawn in the theme's text colour.
