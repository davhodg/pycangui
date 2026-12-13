[&larr; Contents](manual.md)

# CANopen

## Nodes

Nodes appear in the list as they are heard on the bus, with their name, NMT
state and the EDS matched to them. Heard means a heartbeat, or a node-guarding
reply: one byte on 0x701-0x77F carrying boot-up, Stopped, Operational or
Pre-operational. Anything else on those identifiers is somebody else's use of
them, said once in the Event Log for each identifier, and is not taken for a
node, identified or named in the trace. The EDS is found from the node's identity,
by [`hooks/canopen.py::eds_for_node`](hooks.md), or by **Load EDS...**, which
chooses one by hand for the selected node. The **name** is whatever
[`hooks/canopen.py::node_name`](hooks.md) answers, or the EDS's ProductName,
or `Node <id>` until one of those says otherwise.

**A node with no heartbeat has no NMT state shown.** pycangui learns a node's
state only from its heartbeat, so a node added by hand or found by a scan says
*not known: no heartbeat* in the State column, and its tooltip says why. When
its PDO configuration is read and its heartbeat time (0x1017) is 0, the Event
Log says once that the heartbeat is off. Nothing is changed on the node to find
the state out: turning a heartbeat on is a change to the machine, and is left to you.

**A node that goes away and comes back** -- which is what a controller does
while it is reflashed -- keeps its row, because which node went is the news.
Its identity is *not* read again: probing a node that has just recovered
would be pycangui deciding to put traffic on your bus. What does happen is
that `node_name` and `eds_for_node` are asked again, so a hook that knows a
reflashed controller wants a different file or a different name can say so,
and can read the device itself to find out. Only those two: the remembered
choice, the search of the EDS folder and the file dialog are for a node
nobody has an answer for yet, and a dialog opening every time a heartbeat
came back would be a way of making people unplug things. **Cancel** in that file
dialog is remembered with the workspace: the device is not asked about again,
only named in the Event Log, until **Load EDS...** on its node gives it one -- so a
bootloader with no EDS of its own no longer opens a dialog at every start.

**NMT**, with the send button beside it, sends Start, Pre-operational,
Stop, Reset node or Reset communication to the selected node, or to every node
when none is selected, and the button says which: *Send to node 5*, or
*Send to all*. The first node heard is selected for you, so to send
to all of them, click an empty part of the node list, or press Esc in it, to
select none.
**SYNC**, in the frame marked *Producers*, transmits SYNC (0x080) for as long as it is ticked, so
synchronous PDOs are exchanged; how often is under *Settings...*, since a rate
is a fact about the bus rather than a decision to take each time. So is the
**SYNC counter**, for devices that use one: under *Settings...*, *none* unless
it is set. Set to the devices' object 0x1019 (2 to 240), SYNC carries one byte
counting 1 to that number and round again, which is what a PDO's SYNC start
value refers to, and what a device set up with a counter expects to see.
Changing either while SYNC is running asks whether to restart it with the new
settings, since otherwise it carries on as it was; restarting starts the counter
from 1 again.

**TIME** (0x100) tells every node the date and time, for devices that keep a
clock. In the **Producers** frame beside SYNC, the **TIME** tick sends it now and
again at the period in *Settings...*, and **Send TIME** sends it once. CiA 301 does
not say whose midnight it counts from, so *Settings...* also chooses local time
or UTC; local is what a device showing its clock usually wants.

The list is the dividing line. What is above it acts on the network -- NMT
and SYNC are services the whole bus hears, and **Add / Open** and **Remove**
put a row in the list or take one out rather than doing anything to a
node. Everything below it acts on the
node highlighted in it, and is switched off while no node is highlighted, or
while the highlighted one is lost or stopped, with the reason added to its
tooltip: a button that looks pressable and then says "no node selected" is a
worse way to find that out than one that is plainly not.

**Nothing goes over SDO to a stopped node.** CiA 301 serves SDO only in
Pre-operational and Operational, so a request to a node whose heartbeat says
Stopped could only wait for the timeout. It is refused at once instead, from
wherever it comes -- the object dictionary, Read all, the PDO tab, the faults,
a DCF, a comparison, the console, a script or a plugin through `node.sdo` --
and the CANopen log and the Event Log say why. A boot-up is the node entering
Pre-operational, and is shown as that; SDO goes straight out after one. What
pycangui reads unasked -- identifying a node first heard, reading its PDO
configuration again -- waits while the node is stopped and is done when it
leaves Stopped. NMT, LSS and the heartbeat are not SDO, and are unaffected:
**Load EDS...** stays offered too, since it asks the node nothing.

Under the list, what is pressed often is a button and what is done once to a
node is in one of four menus, each named for what it is about: **Node**
(Identify, Store, Restore defaults), **Access** (Login, Read access level),
**EDS** (Load EDS, Read EDS from node) and **DCF** (Save DCF, Apply DCF,
Compare). Right-clicking a node offers the same. A menu with nothing in it
that can be done -- no node selected -- cannot be opened.

**Identify** asks the selected node who it is -- 0x1018 and 0x1000 -- which
is what an EDS is matched from. It happens by itself the first time a node is
heard, and *only* then: nothing re-reads it afterwards, so a node you have
reflashed keeps what it said before until this is pressed.

Above the list, **Add / Open** holds the ways a row gets into it.
**Add node...** puts in a node that has not been heard from:
one with its heartbeat switched off, held in pre-operational, or sitting in its
bootloader. It is identified straight away. **Scan for nodes...** finds such
nodes instead of you naming them: it reads object 0x1000 from every id in
*Settings... > Node ids* whose heartbeat is not heard, one at a time, waiting a
tenth of a second for each, with a bar and **Stop** -- so all 127 ids take
about thirteen seconds. Any answer, a refusal included, means a node is there,
and it is put in the list as *not known: no heartbeat (found by scan)* (and identified, if *Identify a
node when it is first heard* is on). It is only ever started by hand, so a
pause does not hold it; *Stop all* ends it. The Event Log and a box say which
ids answered; the ids that did not are in the SDO log, not the Event Log.
**Remove** takes the selected
node out of the list -- one added at the wrong id, or unplugged for good -- and
works on a lost node too. A node still on the bus comes back with its next
heartbeat, because it is there. **Login...** asks the selected
node for an access level, with a password if the device wants one, and **Read
access level** asks which level is held; the **Access** column shows the
answer, and double-clicking a node's entry in that column asks again.
CANopen has no standard way to log in, so both are done by `login` and
`current_level` in [`hooks/canopen.py`](hooks.md), written for your device.
The password is passed to the hook and is neither logged nor kept.

The rest is what the node holds. **Load EDS...** chooses
its description by hand. **Read EDS from node** is for a node with no EDS to
hand: it reads the file the device keeps in itself (CiA 301's object 0x1021),
with no EDS loaded, asks where to save it -- the workspace's EDS folder, named
for the vendor and product where the node has been identified -- and uses it
for the node, which finds it by itself from then on. Few devices keep one, and
one that does not says so. It is thousands of frames for a real file, so it
shows how far it has got and can be stopped. A device that says (in 0x1022) it
keeps the file in a format of its maker's own is not guessed at: what it sent
can be saved as it came. The demo device keeps its EDS this way. **The PDO configuration is read from
the node itself** once its EDS is loaded -- both directions, its emergency
COB-ID (0x1014) and its heartbeat time (0x1017) -- and again when it sends a
boot-up, and after a write of pycangui's own that changes a mapping. The EDS
says how a node shipped; this is how it is set up now, so [Signals and
Plot](signals.md) decode the TPDOs a remapped node actually sends, and [CAN
Transmit](transmit.md) offers the RPDOs it receives. **Read PDO config** reads
it again -- the same as *Read from node* in the PDO tab -- for a mapping
something else has changed since, or for every read where *Settings...* has
reading it turned off. **Store** and **Restore defaults** are 0x1010 and 0x1011, and what
came of them is shown in a box as well as the Event Log. Neither is offered for a
stopped node, and pycangui does not change its state, since it may not be the NMT
master. Which state a node will store in is the device's choice, not the standard's:
many store only in Pre-operational, and a drive may also want its power stage off. A
node that refuses in its present state answers abort 0800 0022h, and the box says so.
**Save
DCF...** and **Apply DCF...** read every parameter out to a file and write one
back in. Both show how far they have got and can be stopped: a stopped *Save
DCF* writes no file, since half a configuration is not one, and a stopped
*Apply DCF* says how many it had written. Either ends with a box if any object
could not be read or written, with how many failed for each reason -- each
abort code and its meaning -- and the Event Log lists every one of them by name,
under its reason.

*Apply DCF* writes the PDO records last, one PDO at a time, in the order CiA 301
asks: the PDO switched off (bit 31 of its COB-ID), its settings, its mapping
count set to 0, the mapped objects, the count, and then the COB-ID the file
gives. Written in file order, a device that holds to the standard refuses the
mapping of every PDO that is switched on. If the node's heartbeat says it is
**Operational**, *Apply DCF* first offers to put it in **Pre-operational**, where
many devices take parameter and PDO changes they refuse otherwise; it is left
there afterwards. When objects are refused, the box also says the node's NMT
state, or that it is not known because the node sends no heartbeat.

A DCF is written as CiA 306 describes: the EDS's own text, unchanged, with a
`ParameterValue` added after the last entry of each object the node gave a value
for, and a `[DeviceComissioning]` section with the node ID. Numbers are written
in decimal, strings as text, and DOMAIN and octet-string objects as hex.

A button that cannot do what it was pressed for says so in a box, as well as in
the Event Log: the log can be behind the window the button was pressed in.

Everything under the list is on the right-click menu of a node as well, so a
node can be worked on where it is rather than by selecting it and then
reaching for a row of buttons.

**Settings...** holds what is set once rather than done, and is kept in the
workspace. *OK* writes what it changed to the Event Log, and only that:

- **Identify a node when it is first heard** is on to begin with: five SDO
  uploads as its row appears. Turn it off, and the next one too, and nothing
  goes out that you did not ask for, which is what watching somebody else's
  live machine wants -- at the cost that a new node stays `Node <id>` with no
  EDS until *Identify* or *Load EDS* is pressed.
- **Wait after boot-up** is how long pycangui holds back its own reads of a
  node after its boot-up: *Identify*, and reading the PDO configuration again.
  *No wait* to begin with, as CANopen allows SDO from the boot-up on; some
  devices send it before they answer, and their first reads then time out.
  What you ask for by hand goes straight out.
- **Node ids** are those whose heartbeats make a node: `1-127`, every one, to
  begin with, or fewer as `1-20` or `1-10, 32`. Narrowed, heartbeat
  identifiers outside them are left alone -- not listed, not identified, not
  named in the trace -- so another protocol can use them on the same bus, and
  a node already listed outside them is taken off the list. A node added by
  hand is heard whatever this says.
- **Read the PDO configuration from each node** is on to begin with: the
  reading described above, when its EDS is loaded, at each boot-up and after a
  write that changes a mapping. Off, nothing is read without asking, and the
  EDS's mapping is shown and decoded by until *Read PDO config* is pressed --
  for a node that sends a boot-up from its bootloader, which has no PDOs to read
  and may be busy with something else.
- **SDO timeout** is how long to wait for a node to answer each SDO request,
  and **retries** is how many more times to ask before giving up. The
  defaults, 300 ms and none, are those of the `canopen` library pycangui uses.
  Raise them for a node that is slow to answer or a bus that is busy.
- **Per node** is for a node that needs something other than what pycangui
  works out. **Add** starts a row for the selected node with nothing changed;
  **Remove** puts the node back.
  - **SDO request** and **SDO response** are for a node whose SDO server is not
    on the channel CiA 301 predefines, requests to 0x600 + node and answers on
    0x580 + node. Change the COB-IDs, in hex, to where its server is. Its
    heartbeat, emergencies and NMT are not affected.
  - **Heartbeat timeout**, in milliseconds, is how long without a heartbeat
    before the node is called lost, instead of the timeout worked out for it.
    Leave it blank to keep that.

The SDO settings apply to every SDO pycangui sends: the object dictionary,
custom panes, DCFs and plugins.

## The object dictionary

The selected node's dictionary fills from its EDS. Double-click an entry to
read it from the node, and edit a value to write it back. The filter box
matches the index or the name, and several words must all match.

Tick **Bookmark** against the objects a job uses and **Bookmarked** shows only
those; nothing is read because of a bookmark. The list is kept per device, so
the next controller of the same kind opens with the objects you were using on
the last one.

**Polling.** Tick **Poll** against objects to follow, and **SDO poll**, beside
*Bookmarked*, reads them over and over, on every node that has some ticked, up
to the rate in the box beside it; the rate actually managed is shown
after it, since every SDO read is a request and an answer and is often slower
than asked. Their values update in the *Value* column, and numbers go to
[Signals and Plot](signals.md) under *Node 5* (for node 5), to plot and export
like any other signal. The ticks are kept per device, like bookmarks; polling
itself starts only when *SDO poll* is ticked, never on its own when
pycangui opens. A node that is stopped or has lost its heartbeat is left alone
until it is back, a failing object is warned about once until it reads again,
a pause of pycangui's own traffic holds the polling, and *Stop all repeating
traffic* stops it. A [custom pane](custom-panes.md) polls the objects on it in
the same way.

**Read all** reads every readable
entry, one SDO at a time, which takes a while on a large node: while it runs,
a bar in its place says how far it has got, with **Stop** beside it. Objects
it could not read are counted rather than each given a warning: a box at the
end says how many failed for each reason, and the Event Log lists each one by
name, under its reason. The *CANopen log* tab has every transfer, failed or
not. Only the
*Value* column can be typed into, and only for an object that can be written:
the index, name, type and access are what the EDS says. Select some
entries and right-click to add them to a [custom pane](custom-panes.md).

**DOMAIN objects** -- blocks of bytes of any length, such as a file or a block
of data a device keeps -- are read with the rest, by *Read all* and by *Save
DCF*, so a block is captured in the DCF and written back by *Apply DCF* where
the object is writable. A large one is many frames and takes that much longer:
*Settings...* has **Read DOMAIN objects with Read all and Save DCF**, ticked to
begin with, to leave them out. While a block is being read its cell says so --
*reading...*, then how far it has got -- since a large one is many frames; the
read is in the background, so everything else carries on. Once read, a long
block shows its first bytes and how long it is, and a block shown cut short
cannot be edited in the cell.

## A DCF or EDS with no node

**Open DCF/EDS...**, under *Add / Open* with *Add node...*, puts a configuration file in the node
list as a row of its own -- *File* in the Node column -- with no node on the
bus and no channel connected. Selecting it fills the object dictionary from the
file: a DCF's values, and an EDS's defaults where there are none. It is how a
configuration is built at a desk, and how a colleague's is reviewed without a
machine.

Edit a value in the tree to change it. It is checked the way a write to a node
is -- in the units shown, and against the limits the file declares -- and held
in memory, tinted and in bold italics, until it is saved; the row says *edited* meanwhile.
Double-click an entry to show the file's value again; *Read all* is for a node,
and is not there for a file.

With a file row selected, the node's commands are greyed, and *Apply DCF...*,
which writes into a node, is not in the menu: there is nothing on the bus to ask. **DCF > Save drive.dcf** writes the changes into the file -- it is in the
menu only for a file, and greyed until something in it has changed; **DCF > Save DCF...** writes its values
to a new DCF, and the list goes on with that one. *Remove*
above the list closes the file, asking first if it has changes not saved. Save writes a DCF through the file's own text, so its comments -- often
where the units and descriptions are -- survive. An EDS is saved under a new
name, as a DCF, so it keeps the defaults it came with. Closing a file, the pane
or pycangui with changes not saved asks first. The files open when pycangui
closes are opened again next time, and disconnecting the bus leaves them in the
list.

`pycangui drive.dcf` opens one from the command line. To open one with a
double-click, pycangui has to be in *Open with* for `.dcf` and `.eds` files: the
installer has a tick box for it beside the desktop shortcut, and *Tools > Settings >
Open .dcf, .eds and .dbc files with pycangui* does the same at any time, for a source
folder or a pip installation as well (Windows and Linux). Either puts pycangui
in *Open with* and leaves the default alone, so another CANopen tool that has
these files keeps them until you choose. The same goes for `.dbc` files, which
are [loaded](signals.md) rather than opened here. With pycangui already open, the file
goes to that one, which comes to the front: not a second pycangui fighting the
first for the adapter.

The *PDO configuration* tab works for a file as it does for a node. It shows the
file's TPDOs and RPDOs, read out of its communication and mapping objects
(0x1400, 0x1600, 0x1800 and 0x1A00), and they are edited the same way: a cell,
*Map object...*, *Unmap object*, *Move up* and *Move down*. Each change goes
into those objects as it is made, as a value typed into the dictionary does,
tinted in the tree, so closing the file with it unsaved asks first. In place of
*Write to node* is **Save file**, which writes the file to disk -- the same as
*Save* under the list. Only what changed is put in, and no more objects can be mapped than the
file's mapping record has entries for; a change that will not go is said in a
box and the tab goes back to what the file holds. An EDS usually gives a COB-ID as `$NODEID+0x180`; the tab shows
the base, the tooltip says so, and it stays as that text unless the COB-ID or
*Enabled* is changed, when it becomes a plain number.

A [custom pane](custom-panes.md) can work from a DCF or EDS too, with *Open a DCF or
EDS...* in its own selector.

## PDOs, emergencies and DCFs

The lower half of the pane is a row of tabs, the **Object dictionary** first:
it, the live PDOs and LSS each want the whole height, and sharing it between
them left every one too short to read. The *Firmware* tab downloads a program
to the node selected, by CiA 302-3 or by your own sequence; see
[CANopen firmware](firmware.md).

The *PDO configuration* tab shows
every TPDO and RPDO with its COB-ID, transmission type, inhibit time, event
timer and mapped objects. **Read from node** reads what the node is actually
configured to send and receive, rather than what its EDS says it was built
with; edit a cell, or use **Map object...** and **Unmap object**, and
**Write to node** writes every edited PDO's communication and mapping records
back over SDO, each in the order CiA 301 asks. Nothing reaches the node until
then: mapping, unmapping and editing a cell all change a working copy, and a
PDO changed there is **shaded**, in bold italics and marked *(edited)*, as an edited value in the object dictionary
is, until it is written, with a count beside the buttons. A PDO the node
refuses stays shaded, with a box saying why, and
*Write to node* tries it again. The edits are kept when the configuration is
read again by something else -- *Apply DCF*, a boot-up -- and when another node
is chosen and this one chosen back. **Read from node** is what throws them away
and asks the node again, and asks first while there are any. As with *Apply
DCF*, an Operational node is offered Pre-operational first.

**Map object...** lists what the node's EDS says it has from 0x2000 up, each
with the width its data type gives it, which is the length written into the
mapping entry. Two things are left out: the communication profile below
0x2000, which is how a node is configured rather than what it measures, and
anything whose length is not known in advance -- a string, a domain -- since
a PDO is eight bytes with a layout agreed beforehand and there is no length
to write for those. A node with no EDS loaded has nothing to offer here.

A PDO carries eight bytes, and an object that will not fit is refused with
a box saying how full the PDO already is and by how much the object
overflows it.

**The COB-ID column is a number, not a name.** Hover over one and pycangui
says what CiA 301's predefined connection set gives that identifier to --
0x181 to node 1's TPDO1, and so on -- or says plainly that the identifier is
not one the standard gives a meaning to. That is given as a convention and
nothing more: the predefined set describes a bus nobody has configured, so
reading it backwards off a configured node is how a TPDO at 0x151 comes to
be labelled as node 81's RPDO. True about the number, and about nothing else
on the screen. What a PDO actually carries is the mapped objects underneath
it.

The *Live PDOs* tab shows each PDO with its receive count and rate, and
which way it goes: a TPDO the node sends, or an RPDO it is sent. Both are
decoded, since pycangui may only be listening while another master sends the
RPDOs; an RPDO sent from CAN Transmit is decoded too, from the frame as it
comes back from the bus. A frame shorter than its mapping is said
once in the Event Log, with the numbers -- *expected 64 bits, received 48 bits*
-- as an error if the mapping was read from the node, since the node is then
sending it short.

**An EDS or DCF is checked as it is loaded**, for a node or with *Open DCF/EDS...*,
and what is wrong is said once in the Event Log, object by object. The file is
loaded either way, since a device is often worked with in spite of its file. Checked:
the mandatory objects (0x1000, 0x1001, 0x1018); the object lists' counts and
entries, and *[DeviceInfo]*'s PDO counts, against what the file describes; each
PDO mapping's objects -- there, marked mappable, readable for a TPDO and
writable for an RPDO, no longer than their type, and 64 bits at most in all;
limits the right way round, and defaults inside them and their type; PDO and
emergency COB-IDs that a frame can carry, `$NODEID` included. Not checked: the
rest of CiA 306, and anything a device profile adds -- a dedicated EDS checker
does that.

**A mapped size that is not the size of the object's type is flagged.** A
mapping entry carries a length and the EDS a data type; where they differ --
an object the EDS types INTEGER16 mapped as 8 bits, say -- the Event Log warns
when the mapping is read, naming each PDO and object, for TPDOs and RPDOs, and
the *PDO configuration* tab shows the row's bits in amber as *8 (type 16)*.
Either the node maps part of the object, or the EDS has its type wrong. The
object is decoded, and sent in an RPDO, as the bits the mapping gives it, signed
if its type is. **Store** / **Restore
defaults** are objects 0x1010 / 0x1011, and **Save DCF** reads every parameter
from the node into a `.dcf` file while **Apply DCF** writes a `.dcf` back into a
node -- so a device can be commissioned, captured and cloned. What is *different* between two of them is **Compare...**, in the same menu: it opens the [CANopen DCF compare](compare.md) window with the node or file selected on the left.

### Save as DBC

**DBC > Save network as DBC...** writes a CAN database of every node and file in
the list, which any tool that reads a DBC can decode the network with -- pycangui
too, through [File > Load DBC...](signals.md), on a machine with no EDS for the
devices. The first entry in the same menu saves the selected one alone, and says
which: **Save node 5 as DBC...**, or a DCF's name when a DCF is selected. It is
also **Save as DBC...** on the node's or the file's right-click.

- Each enabled PDO is a message, from its node for a TPDO and to it for an RPDO,
  with a signal for each mapped object in the order mapped. A dummy entry is a
  gap. One node's TPDO that another node receives as an RPDO is one message,
  with both nodes as receivers.
- **It describes the network as it is set up, which an EDS cannot say.** An
  EDS's COB-IDs are the predefined connection set's suggestion, its mapping is
  what the device ships with, and it does not say whether there is a heartbeat
  or where emergencies go. So a node is described by what was read from it:
  its PDOs, both directions, its emergency COB-ID (0x1014) and its heartbeat
  time (0x1017), read when it was found or by **Read PDO config**. It can have
  gone since; what it said still stands. A node whose configuration was not read has its PDOs left out,
  and the Event Log says so; saved on its own, a box says so and no file is
  written.
- A DCF in the list is described by the values it holds, as saved -- not edits
  made here since, and none of the EDS defaults it falls back on. An EDS in the
  list is left out, and cannot be saved as DBC on its own.
- Signals are named after their objects, made into names a DBC takes: *Motor
  speed* is *Motor_speed*. Units, scaling and named values are the ones the EDS
  or [hooks/canopen.py::object_display](hooks.md) give; most EDS files give none,
  and the values are then raw. The object's index is in each signal's comment.
- A node's heartbeat, with its states named, is there if one has been heard or
  the node sends one; its emergency, on whatever COB-ID it is set to, if it has
  one. For the network, NMT, SYNC and TIME. SDO and LSS are not: their bytes are
  protocol, not signals, and a DBC cannot say what they mean.

The file is read back once written and compared with what was meant; anything
that differs, and anything left out -- a PDO on the same identifier as one
already there, a mapping longer than a frame -- is said in the Event Log.
Nothing is asked of any node.

### Emergencies: what arrived, and what is still wrong

The *Emergencies* tab decodes EMCY objects -- the CiA 301 error code, the
error register bit by bit, and the five manufacturer-specific bytes as decoded
by [`hooks/canopen.py::emcy_manufacturer`](hooks.md), since only the device
maker knows what those mean.

They are **grouped by node**, and each one says whether it is **active** or
**cleared**: an emergency stands until that same node sends a reset (code
`0000`), which clears what that node had outstanding and nothing else -- one
drive recovering says nothing about another. Each node's own row says how many
of its faults are still active, or *all clear*. An arrival log answers "what
happened"; somebody with a machine that will not run is asking "what is still
wrong", and that question is per node.

**Save...** writes the lot to CSV, each entry with its state, the raw error
register byte beside its decoding, and the manufacturer bytes -- something to
attach to a report or send to a maker. **Clear** empties pycangui's record and
does not touch what the nodes kept, which is the next section.

**Each node's emergencies are a signal** in Signals and Plot, *EMCY* under
*Node 5*: the error code of the last emergency, back to 0 when the node sends
its reset. Tick it to plot it beside the currents and voltages around the
fault, export it, or send it over [UDP multicast](udp-multicast.md) for another
program -- pyscopegui -- to trigger a capture on. Each code that has come is
named, so with *Value names on axis* on, the plot marks its axis *2310
Continuous over current* rather than 8976.

### Faults: what the node says when asked

The *Emergencies* tab holds what was broadcast **while pycangui was
listening**. Plug in after a controller has faulted and it is empty, which
reads as "no faults" and is not. The *Faults* tab asks the selected node
instead, so the answer does not depend on having been there:

- **the error register** (0x1001) -- mandatory in CiA 301, so every node has
  one. Non-zero means the node considers itself faulted *now*, and the node
  list's **Error** column says which categories, unless a hook has listed the
  faults themselves;
- **the manufacturer status register** (0x1002) -- optional, and its meaning
  is the maker's alone;
- **the stored errors** (0x1003) -- optional, the codes the node kept, newest
  first, with the high word of each entry manufacturer-specific.

**Two of the three are optional, and the pane says which answer it is
giving.** A node with no 0x1003 says so in place of the list and its *Clear
stored errors* is switched off; a node with an empty 0x1003 says it is holding
none. Those are different facts and an empty list for both would be wrong half
the time. The same goes for 0x1002: "no manufacturer status register" is not
the same as one reading zero.

Nothing is read until you press **Read** -- the stored list costs an SDO per
entry, and clicking through a node list is not a reason to spend them. What
was read stays, so coming back to a node shows its last answer rather than an
empty pane. **Clear stored errors** writes 0 to 0x1003 sub 0, which is how CiA
301 says to empty it; the Emergencies tab is untouched, because what pycangui
saw and what the node kept are two different records.

A stored error is history. A node that faulted this morning and recovered
still holds the entry, so only the error register answers "is it faulted now".

**What is wrong *now*, on a device that can list it.** CiA 301 has no object
for that, which is worth saying plainly: 0x1001 gives categories -- current,
voltage, temperature -- rather than faults, and 0x1002 is one word a maker may
use for anything or not implement at all. A device that can list its active
faults does it its own way, so
[`hooks/canopen.py::active_faults`](hooks.md) is the only place it fits.
Return the entries and the Faults tab lists them, and the node list's **Error**
column says which fault rather than which category; return an empty list and
the device is saying it is healthy, which is shown as such; return None and
the error register is the only answer, as before.

**A device that keeps its faults somewhere of its own** is read by
[`hooks/canopen.py::stored_errors`](hooks.md), and cleared by
`clear_stored_errors` beside it. 0x1003 is the standard's answer and plenty of
makers have another -- a block of manufacturer objects, one object holding a
packed array, a list you ask for by writing an index first -- and that is a
fact about the device, so it lives in your hooks file. Return the entries and
pycangui shows them in place of 0x1003; return None and it reads 0x1003 as
usual. An entry can carry its own text, for a device whose numbering is its
own and which the CiA table would name wrongly or not at all.

**What Apply DCF reports.** Every parameter the node refused is listed,
grouped by the reason the node itself gave -- `abort 0x06010002, Attempt to
write a read only object` once with the objects under it, rather than the same
line two hundred times. The code is what a maker wants quoted at them; the
meaning is what tells you whether it was a read-only object or a value outside
the range the device allows.

The parameters *not* listed were accepted: that is what an SDO write with no
abort means, and reading one straight back would only prove the node can
remember it until the next question. Whether it **keeps** it is a different
matter -- a value that was never stored, or that the device clamped on its way
into the saved image, reads back perfectly until the power goes off. So
pycangui says so instead of implying its own check was the last word: store,
power-cycle the node, and compare it against the DCF in the
[compare](compare.md) pane. That is the check that means something.

A node that stops sending heartbeats is marked **lost** in the node list and
reported in the Event Log. The timeout is three heartbeats, from the producer
time in object 0x1017 or the interval actually observed on the bus, unless one
is set for that node under *Settings...*. The *LSS* tab
commissions a device that has no node-ID yet (CiA 305), in the three steps it
is laid out in.

1. **Select the node.** *Fastscan* discovers an unconfigured node's identity
   and leaves it in configuration state, *Select by address* picks a node whose
   identity you already know, and *All nodes* takes every node at once, which
   is only safe with a single device on the bus. *Inquire* reads back the
   selected node's identity and node-ID.
2. **Configure.** *Set node-ID* takes effect once the node is reset. *Set bit
   rate* changes nothing until *Activate*, which switches every node over
   together -- the ones left behind could no longer talk to it -- so reconnect
   pycangui at the new rate afterwards.
3. **Store and finish.** *Store configuration* makes the node-ID and bit rate
   survive a power cycle, and *Back to waiting state* leaves configuration
   state.

### The CANopen log

The *CANopen log* tab is everything that happens once rather than over and
over, a line each, on the trace's clock:

- **SDO** -- every read and write pycangui makes, whatever asked for it: the
  object dictionary, identifying a node, checking an EDS against it, reading
  its PDO mapping, a DCF, a custom pane polling, a plugin. With the object and
  its name, what was read or written -- as bytes, and as the number they make
  when they are one -- and how long it took. One that failed says why: an
  abort with its code and what CiA 301 says it means, or no answer at all.
- **NMT** -- each command pycangui sends, to one node or to all of them, and
  the SYNC producer starting and stopping.
- **State** -- a node's NMT state when its heartbeat changes it, not every
  heartbeat that repeats it; boot-up; and its heartbeat stopping and coming
  back.
- **EMCY** -- each emergency, as the *Emergencies* tab decodes it.
- **LSS** -- each step and what came of it.

PDOs, SYNC frames and heartbeats themselves are left out: they repeat, and
the trace has them. It is a tab of its own rather than lines in the
[Event Log](event-log.md), because a pane polling a few objects writes
several SDO lines a second; the Event Log keeps its summary.

The ticks choose what is shown, not what is kept, so hiding SDO to see the rest
and ticking it back loses nothing. *Selected node only* leaves out the other
nodes, keeping what went to all of them. *Clear* empties it, and *Save...*
writes what is shown to a text file. The newest few thousand lines are kept.

A firmware download's block transfer is not in it; the Firmware tab reports
its own progress.
