[&larr; Contents](manual.md)

# Databases, signals and the plot

**File > Load DBC...** decodes matching frames, from a DBC, KCD, SYM or ARXML
database. A database double-clicked in the file manager, or given on the command
line, is loaded the same way and the [Database](database.md) pane shown: *Tools >
Settings > Open .dcf, .eds and .dbc files with pycangui*, or the installer's tick
box, puts pycangui in *Open with* for `.dbc` files, and leaves the default alone so
another CAN tool keeps them until you choose. KCD, SYM and ARXML files are not
offered there, being more likely another tool's own, but one opened with pycangui
by hand is loaded all the same. *File > Remove DBC* lists the ones this workspace knows of, each with
how many messages it holds, and takes one off the list; *Remove all* at the
bottom clears the lot. A database that has moved since it was loaded is on
that list marked *(missing)*, which is how it is dropped without disturbing
the others. Databases are checked
strictly, and one that fails the check -- overlapping signals, a signal past
the end of its message, both common in files real tools produce -- is asked
about, and can be loaded anyway, rather than simply refused; turning off *Tools > Settings >
Strict DBC checks* stops the asking. Signals with a `VAL_` table are
picked from a list in [CAN Transmit](transmit.md), or typed by name or by number,
and are shown here with their names: *Run (1)* in the Value column, and in Min
and Max. So are a CANopen PDO's objects where the EDS or a hook names their
values. The plot and *Export* keep the numbers.

**A named value is written one way everywhere** -- the name, then the number
it stands for, *Run (1)* -- in this list, in CAN Transmit, in the CANopen
object dictionary and in custom panes. Where one can be typed, *1*, *Run* and
*Run (1)* all mean the same.
A loaded database is loaded again next time. One kept outside the workspace
can be copied into it when you load it, so it travels with the workspace; see
[Workspaces](workspaces.md).

**A database changed on disk is noticed.** When a newer version of a loaded
database is written -- a pull, a new release, another tool -- pycangui asks
whether to read it again, once for all the databases that changed together.
Yes reads each in its place among the others, so which of two databases
defining one message wins does not change; a message it no longer has leaves
Signals and Plot. A file that no longer reads leaves the version there was. No
leaves them, and is not asked again until the file changes again. A copy in the
workspace is watched through the file it was copied from, and copied in again.
Changes being made to the database in the [Database](database.md) pane are asked
about first. A file pycangui writes itself, with *Save as...*, is not asked about.

Once loaded: the trace shows the message
name and the **Signals and Plot** pane lists every signal with its live value.
CANopen PDO values appear there too, a node's TPDOs and the RPDOs it is
sent -- except a PDO a loaded database also describes, which is listed once,
as the database decodes it: the database has the names and scaling, and the
PDO decode would put the same frame beside it with raw numbers. A node's
emergencies are there too, as one *EMCY* signal under the node: see
*Emergencies* in [CANopen](canopen.md). Removing a
database takes its signals off the list and the plot, and a PDO it described
comes back as the PDO decode has it. Tick *Plot Y1* on any signal to draw it
alongside the list; drag the splitter to give the plot the whole pane, or the
list. `resources/demo.dbc` matches the demo device.

**The list goes beside the plot or below it**: the **View** button on the
plot's top row, or the list's right-click, puts it underneath, so the plot has
the whole width and the list room for its statistics columns -- in a pane
undocked and made full screen, say. Each Signals and Plot pane keeps its own
choice.

**The plot's colours** are chosen from the same *View* button: *Match the
theme*, so the plot is dark in the dark theme and light in the light one;
*Always light*, for pictures going into a report; or *Always dark*. The choice
is kept on this computer and applies to every plot, the graphs of maps in
custom panes as well. Each has its own set of curve colours, picked so that
every one stands out clearly from its background, and the first signal plotted
is blue in all of them.

**Shapes on the curves**, in the same menu, puts a circle, a square, a triangle
and so on along each curve and beside its name in the legend, for telling them
apart by more than their colour. They mark the curve and not the samples. Every
plot follows it, and it is kept on this computer. The graph of an XCP table
always has a different shape for each line.

The filter box above the list narrows it to the signals whose names match.
**Right-click** the list, or its *Plot Y1* or *Plot Y2* heading, to plot or
unplot several at once: *Plot all* and *Unplot all* for every signal, and over
a message the same two for that message's signals. Over the *Plot Y2* column
they go on the right axis, anywhere else on the left. *Plot all* means all
that are listed, so with *speed* typed in the filter it plots the speeds.

The same right-click has **Columns**. **Min** and **Max** sit beside the value
they are the extremes of; **Count** is the samples received and **Rate** the
samples a second, over the last second of the signal's own samples -- how fast
it was arriving when it last arrived, and 0 once it has stopped: after a couple
of seconds with nothing, or three of its own periods if that is longer, so a
slow signal is not called stopped for being slow. Those four are hidden until
asked for.
**Unit** is there too: shown to begin with, and it can be hidden. The
statistics are kept for every signal as it
arrives, whether shown or not and however much of the history has been
trimmed, so they cost next to nothing; *Clear history* starts them again. Each
Signals and Plot pane remembers which it shows.

Tick *Plot Y2* instead to draw a signal against a second Y axis on the right of
the plot, with a scale of its own, so that a speed in thousands and a
temperature in tens can be read on the same plot. A signal is on one axis at a
time: ticking the other box moves it there, and unticking the ticked one takes
it off the plot. The Y2 axis is only there while a signal is on it, and its
signals are marked *(Y2)* in the legend. Where every signal on an axis has the
same unit, the axis is labelled with it.

Where every signal on an axis has the same named values, the axis is marked
with the names -- *Off*, *Run*, *Fault* -- in place of 0, 1 and 2. An axis
shared with a signal that has none keeps its numbers, so a state plotted with
a speed wants the Y2 axis to itself. To have numbers on every axis, right-click
the plot and untick *Value names on axis*; the choice is remembered.

Each Signals and Plot pane remembers which signals it plots, and on which axis,
from one run to the next. A signal comes back onto the plot as soon as it
appears again: when its first frame is decoded, or when its file is imported.

**Time** is which stretch of time the plot shows, one choice of three:

- **Follow** keeps the newest samples in view, for the number of seconds in
  the box beside it -- from half a second to an hour. It follows the **data**,
  not the clock, so it stops when the data does: a quiet bus, or a
  disconnected one, holds the trace still rather than scrolling it off the
  left edge.
- **All** shows everything held for the plotted signals, wherever in time it
  is, and goes on showing all of it as more arrives. Choose it again to fit
  again.
- **Manual** leaves the plot where you put it. Dragging or zooming the plot
  chooses it for you.

On the right, **Export...** writes the samples held for every decoded signal --
plotted or not -- to a file a spreadsheet can read, the same as *File > Export
signals*, and **Clear history** throws those samples away. Every decoded
signal is kept whether it is plotted or not, which is why plotting one later
shows its past -- and the status bar says how much that is, as *3 signals
(200k limit/signal), 1.2M total samples*: how many signals, the most kept of
any one of them, and how many samples are held between them all.

**The limit, and long traces.** 200,000 samples of each signal are kept to
begin with, the oldest going first, so a trace that runs long enough loses its
start: at a thousand samples a second that is a little over three minutes. The
limit is each signal's own, so the total passes it as soon as there are a few
signals, and a slow signal may never reach it. A signal is let grow to half as
much again and then cut back to the limit in one go, so the start of a plot
goes in steps and not a sample at a time. The status bar says how many signals
have lost samples that way: *2 reached*. The **Count** column is not held to the
limit: it is every sample that has arrived.
*Tools > Settings > Signal history* raises it -- 500,000, one million, two or five
million a signal -- and each choice says what it costs: the samples are held in
memory, at sixteen bytes each, and only a signal fast enough to fill the limit
uses it. Lowering it takes effect at once. *Count*, *Min* and *Max* cover every
sample that arrived, whatever has been dropped. A trace longer than the largest
choice holds needs the samples kept on disk, which pycangui does not do yet.

The first menu says how the plot keeps up, the same choice the
[trace](trace.md) has, with the same promise: it changes the screen and
nothing else, so every sample is still collected, plotted and exported.
**Live refresh** redraws twenty times a second; **Slow refresh** four times, for a bus
busy enough that the curve is a shimmer; **Paused** holds the plot still to be
looked at, and what arrived meanwhile is there when you go back.

Both Y axes share the one time axis, so the *Time* choice applies to signals
on either side, and *All* scales each Y axis to its own signals.

## Cursors

Tick **Cursors** on the plot's top row for two cursors, **A** and **B**: lines
across the plot at a third and two thirds of the time in view, to be dragged
wherever they are wanted. Beside the tick are the times of A and B and the
time between them, *B - A*.

They move from the keyboard too. **Tab** to the plot -- it gets a coloured
border while it has the keys -- and:

- **A** or **B** picks the cursor to move. The one picked is drawn solid and
  the other dashed; dragging one picks it as well.
- **Left** and **Right** move it a hundredth of the time in view, and with
  **Shift** a tenth.
- **Ctrl+Left** and **Ctrl+Right** move it to the previous or next sample of
  any plotted signal, to read the samples one at a time.

While they are on, the list has six more columns for each plotted signal:

- **At A** and **At B** -- its value at each cursor: the sample there, or the
  last one before it. A value between two samples is not made up, the same as
  in *Export*; before a signal's first sample there is nothing to show.
- **Change** -- the value at B less the value at A.
- **Lowest**, **Highest** and **Mean** -- of the samples between the cursors.
  These are not *Min* and *Max*, which are since the history was last cleared.
  The mean is of the samples, each counting the same however long it was
  until the next, so a signal sent faster at some times than others leans
  toward those times.

Named values are shown by name, the change and the mean as numbers. The
columns come with the cursors and go when they are unticked, and are not among
the ones chosen under *Columns*. The list is the place for them rather than
the plot, so they can be read out and copied and nothing covers the curves;
with several signals plotted, *List below the plot* gives them room.

The cursors stay at the times they were put, so in *Follow* they scroll off
the left with the data; *Manual* or *All* holds them in view. Each pane
remembers whether its cursors are on, but not where: those are times on one
connection's clock.

## Importing a measurement file

**File > Import signals...** reads an **MDF** or **MF4** file -- what a
measurement tool or a data logger records -- and puts its signals on the plot
beside the live ones.

A CAN log and a measurement file are different things with similar names, and
picking the wrong door is the usual confusion. A log holds **frames** and is
[replayed](channels.md) onto a channel; a measurement holds **signals somebody
already decoded**, and there are no frames in it to replay. A file can hold
both, and then the pane says so.

A real export holds thousands of channels, so nothing is read until you have
said what you want: the file is described from its header, and you filter and
tick. Frame fields -- the id, the length, the flags a bus log carries -- are
kept out of the list unless you ask for them, since there are hundreds and
they are plumbing rather than measurements.

Imported signals appear under the file's name, beside the live ones.

**They will not be on screen until you set *Time* to *All*.** A
file sits at the times it was recorded at -- 235 seconds into somebody's test,
or last Tuesday -- and *Follow* keeps the last few seconds of the live trace
in view, which is a different part of the number line entirely. *All* shows
whatever is plotted, wherever it is.

Reading MDF needs the `asammdf` library. The Windows installer includes it,
and a `pip` installation offers to fetch it the first time you open a file that
needs it, or you can ask for it up front with `pip install pycangui[all]`. The
download takes a while on a slow connection -- asammdf brings other libraries with
it -- so the window stays usable meanwhile, says what pip is doing, and has a
Cancel that stops it.

**File > Export signals...** writes what has been decoded to a CSV: DBC
signals, CANopen PDO values and XCP measurements alike. [Recording](channels.md) writes raw
CAN, which is right for a recording -- and what comes back the other way is
*Import signals*, above.

Each signal gets its own **Time (s)** column beside its values, with a blank
column between signals:

```
Time (s),DBC Engine/Speed (rpm),,Time (s),XCP/current (A)
0.010000,1500,,0.012000,12.4
0.020000,1520,,0.022000,12.6
0.030000,1490,,,
```

One shared time column would be tidier and would be a lie -- signals do not
arrive together, so a single timeline can only be built by interpolating, by
holding the last value, or by inventing a grid, and all three put numbers in
the file that were never on the bus. A signal that finishes early leaves its
cells empty for the same reason. The blank column between pairs is also what
stops a spreadsheet reading two signals as one series when you select a block
and ask it for a chart.

## Sending signals to pyscopegui

**Tools > Settings > UDP multicast > Signals for pyscopegui** lets chosen signals
go over UDP multicast, for pyscopegui to show beside its instruments and to start
a capture on -- a fault bit setting, a state changing -- which no probe can see.
It is off unless you turn it on. Turning it on shows a **UDP out** column in
Signals and Plot; tick the signals to send there. Until one is ticked no values
go, only a short description listing no signals, once a second, so pyscopegui
can see pycangui is there. The setting is kept for this computer, and which
signals for the workspace; a signal ticked before it has arrived goes as soon
as it does.

They go as far as *Tools > Settings > UDP multicast* says, as frames do: not at
all while it is off, when the setting is greyed, on this computer only, or on
the local network ([UDP multicast](udp-multicast.md)); a firewall on a computer
receiving them needs UDP port 43114 let in. They are JSON, on group `239.74.163.20`, port 43114 --
not the frames' 43113, whose sockets would get them too on Linux -- and each
carries `v` (the format, 1), `k` (what it is), `run` (an id for this run of
pycangui) and `gen` (the description's count):

- `"k": "description"`, every second and whenever a tick changes: `signals`,
  each with `n` (its number in the values), `group`, `name`, and `unit`, `min`,
  `max` and `names` (value names) where there are any; `clock`, this
  computer's monotonic clock and its wall clock read together; and `part` of
  `parts`, as a long list is split to keep each message under 1400 bytes.
- `"k": "values"`, as they arrive: `frames`, each `[time, [[n, value], ...]]`.
  The signals decoded from one frame share its time, which is on the
  monotonic clock pyscopegui lines its instruments up on.

A receiver reads values only against the description with the same `run` and
`gen`, so a restart or a tick changed never puts one signal's values on
another's channel.
