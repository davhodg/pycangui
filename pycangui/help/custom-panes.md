[&larr; Contents](manual.md)

# Custom panes

The object dictionary lists one object per row sorted by index, which is the
right way to *find* an object and the wrong way to *use* one. A **custom pane**
is a named group of them laid out as a form: the six parameters a job actually
needs, labelled, with the units on them, in one place.

It is a pane like any other -- it opens as a dock, it is in the View menu, it
is removed under *Remove pane*. The only thing "custom" says is that you built
it rather than the tool shipping it.

**Building one takes no code.** In the CANopen pane, select the objects in the
object dictionary -- several at once -- right-click, and *Add to a custom pane*.
Pick an existing one or make a new one; you are asked what to call it once, not
once per object. *View > Custom panes* opens any you have, and *New custom
pane...* makes an empty one.

Its own *Edit...* has **Add...** too, which matters when the object dictionary
is not the way in: building one at a desk against a DCF or EDS with no bus
present, or adding an object whose index you already have in front of you. It
searches whatever the pane is bound to, and takes a typed index either way -- a
typed one that turns out to be in the file arrives named, the same as a picked
one. *Move up* and *Move down* set the order the fields appear in, and
*Remove* takes the selected one off the pane.

It opens in a window of its own, in front of the main one. Drag it in to dock
it, drop it onto another to tab them, or leave two out side by side comparing
two nodes -- which is what they are for. Wherever you leave one is where it
opens next time.

## Where the values come from

*Values from* at the top of a pane chooses a node on the bus, or a DCF or
EDS file. A custom pane is a statement about a *product*; which controller you
point it at this afternoon is not, so it is not in the file. Pointing one at a file is
how a configuration is built at a desk and taken to the machine: edits change
the file in memory, and **Save** writes a DCF through the original text so its
comments survive.

Until it is saved the pane says *Unsaved changes*. Pointing the pane somewhere
else, removing it, switching workspace or closing pycangui asks first whether
to save them. A pane pointed at an EDS saves with **Save as...**, so the EDS
stays as it came and the edits go to a DCF of their own; the pane then carries
on with that DCF.

## A pane over an XCP or CCP slave

A pane can read from the slave the [XCP / CCP](xcp.md) pane is connected to
instead. Choose *XCP or CCP* under *Values from* in *Edit...* while the pane is
still empty -- its fields are then the A2L's names rather than indexes, so it is
fixed once there are any. **Add...** lists the A2L's measurements and
characteristics that are one value each, or takes a name typed in, and a pane
like this is bound to the slave as soon as it opens.

What a field shows comes from the A2L: the unit, the places after the point,
the names of values and the limits. The values arrive already converted, so a
field's own factor and offset are not needed. **Polling** works the same way,
and puts the values in *Signals and Plot* under the slave's name.

A characteristic is written as on a CANopen pane: held until **Write all**, or
written on its own with Enter. The value typed is run back through the A2L's
conversion, and the field then shows what the slave holds -- read again after
the write, not assumed. A value outside the A2L's limits is refused before it
is sent; the XCP / CCP pane is where one is written beyond them on purpose. A
slave that has calibration locked says so against the field until it is
unlocked in the XCP / CCP pane.

A curve or a map is a `table` field: **Open table...** opens it in the XCP /
CCP pane's own table window and reads it, with its axes, and it is changed
there. It is read when opened rather than polled with the rest.

## A pane over a UDS ECU

Choosing *UDS* under *Values from* makes a pane of data identifiers, read from
and written to the ECU the [UDS](uds.md) pane has open. **Add...** lists the
identifiers the UDS pane's dropdown offers, or takes a DID typed in hex.

What an identifier is called, and how its bytes read as a value and a value
goes back into bytes, is the `did_*` [hooks](hooks.md) in `hooks/uds.py` -- the
same ones the UDS pane uses. Where they say nothing, a value is its bytes in
hex, and what is typed is taken as bytes the same way. A DID arrives as a
`text` field; one a hook reads as a plain number can be made a `number` field,
to step it and plot it. A write is read back afterwards, and a refusal -- a
locked ECU, the wrong session -- shows against the field and in the Event Log.

## Polling

*Read all* reads the pane once. **Poll** reads it over and over, so the values
follow the controller -- which is the only way to watch an object that is not
mapped to a PDO. The box beside it is how often, at most.

**The figure after the box is the rate actually achieved, not the one you
asked for**, and the difference is the point. An SDO read is a request and a
response on the bus against a controller that answers when it feels like it, so
a pane of twelve objects at 50 Hz is asking for six hundred round trips a
second and will not get them. When the two agree it just shows the rate; when
they do not it says so -- `12.0 Hz (asked for 50)` -- because a value read at
12 Hz that looks like it was read at 50 is the sort of thing conclusions get
built on.

A round only starts once the last one has finished, so asking for more than the
bus can do gets you as fast as it can rather than a growing backlog of stale
values. A box you are typing in, or one holding a value not yet written, is not
overwritten by an arriving value.

While polling, every numeric field is pushed to **Signals and Plot** under the
source's name, so a polled object plots and exports to CSV like any other
signal. Reading once by hand does not, since a series of one point would only
fill the signal list.

Polling is available for a node and not for a file: a file does not
change while you watch it.

## How an object is shown

Each field has one of nine kinds, changed in *Edit...*:

| Kind | What it is |
|---|---|
| `value` | read-only, shown in whatever units it is understood in |
| `number` | typed in its own units, refused if the EDS says it is out of range |
| `hex` | the same, in hex, for codes and masks rather than quantities |
| `enum` | a dropdown of the values that have names |
| `flags` | one named tick per bit |
| `bits` | a field packed into some of the bits of a larger object |
| `map` | an array as an editable table beside its graph (CANopen) |
| `table` | an A2L curve or map, opened in the XCP / CCP pane's table window (XCP) |
| `text` | text, typed and written as it is: a UDS identifier, a part number |

Names, units, scaling, limits and bit meanings come from the EDS where it
carries them and from [`hooks/canopen.py::object_display`](hooks.md) where it
does not --
the same place the object dictionary gets them, so a pane and the tree agree.

Two checks a pane is designed to make. It refuses to send a number outside the
limits the EDS declared, because a node is free to clamp it silently and a
parameter that did not take is worse than one that was not sent. And a `flags`
or `bits` field waits to write until it has read: those write part of an
object, part of an object cannot be written, and a word made mostly of zeroes
would clear every bit the pane is not showing. They are there to catch
mistakes, not to replace knowing what a value will do.

## Changing values: Read all and Write all

A change is held on the pane until it is written, whatever sort of field it
is in: typed into a box, chosen from a dropdown, ticked, or edited in a map.
Held, it is tinted amber and in bold italics, and a value arriving from polling does not replace
it.

- **Write all** writes every change held on the pane, each checked against its
  limits first. It says how many are waiting -- *Write all (3)* -- and is
  greyed out when there are none.
- **Read all** reads every object again, and throws away what has not been
  written. If anything is held it asks first, so nothing typed is lost without
  a question; *Cancel* keeps the changes.
- Choosing another source, removing the pane, switching workspace or closing
  pycangui with changes held offers to write them, throw them away, or cancel.

A ticked bit is written on top of the newest value read, so a bit that changed
in the rest of the word while yours was held is not put back.

## Typing a value

A `number`, `hex` or `bits` box can also be written on its own with **Enter**
or **Ctrl+Enter**. Clicking somewhere else or tabbing away leaves what you typed
in the box, held like any other change. **Esc** puts back the value last read.

In a `number` box, **Ctrl+Up** doubles the value and **Ctrl+Down** halves it,
without writing, so a gain can be walked up or down a step at a time and sent
with Enter. It works in the units shown. A value the object holds as a whole
number halves towards zero. The limits are checked when it is written, the
same as for anything typed. On macOS these are Cmd rather than Ctrl.

Custom panes are JSON in `workspaces\<name>\custom_panes\`, beside the hooks, and meant to
be edited: named bits, map axes and anything else the dialog does not cover
are a line in the file. One with something wrong in it still opens and
says what -- refusing would leave nobody able to see which field it was.
