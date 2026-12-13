[&larr; Contents](manual.md)

# XCP / CCP

The **XCP / CCP** pane reads and writes a controller's memory by address, in
either protocol. **Engine** chooses which: *xcp-builtin*, or *ccp-builtin* for the protocol
XCP replaced, which plenty of controllers in service still speak. An engine
is named for the protocol it speaks and whose code speaks it, so one calling
into a library of your own would sit beside these as, say, *xcp-rust*. Everything else on the pane is the same either way -- the A2L,
the list, the reading and writing, the plot -- because the two differ in how
the bytes travel and not in what is being asked for.

The identifier boxes start empty, because neither protocol standardises a
pair and a guess would be sent to whatever answered on it: they come from the
A2L or from the supplier, and *Connect* waits until both are filled in. They
are labelled **Tx ID** and **Rx ID** rather than by protocol, since XCP calls
them the command and response identifiers and CCP the CRO and the DTO; the
tooltip says so.

Whether the identifiers are 11-bit or 29-bit is in how they are written, as in
[CAN Transmit](transmit.md): anything above `7FF` is 29-bit, and so is one
written out in eight digits, so there is no box to tick for it.

**IDs from A2L** appears when the A2L loaded gives the identifiers for XCP on
CAN, which most do. Ticked, the two boxes show the A2L's and cannot be typed
into; unticked, they are yours again. An A2L with none to give shows no tick
box, and nor does a CCP engine, since the identifiers in question are XCP's.

**Find** appears for XCP. It sends GET_SLAVE_ID on a broadcast identifier --
the A2L's `CAN_ID_BROADCAST` where it gives one, otherwise the one typed last --
and every XCP slave on the bus answers with the identifiers it is on. The
one found goes in the boxes, with **IDs from A2L** unticked; when several
answer, you choose. Nothing is connected to until you press **Connect**.

**Station** appears for CCP only. CCP addresses a controller by a station
number as well as by identifiers, so several controllers can share one pair
and answer in turn; a station the slave does not recognise gets no answer at
all, which is how it should be. XCP has no such thing, so the box is hidden.

Connecting says what the slave offers and, from XCP's GET_STATUS, what of
it is still locked. A seed or a key longer than one frame holds goes in
pieces, as XCP has it, so a key of eight bytes or more works on classic CAN.
A slave that addresses its memory in two- or four-byte elements says so on
connecting, and reads, writes, programming and checksums are counted in its
elements; a write that is not a whole number of them is refused.

**Block transfer.** A slave that offers XCP's block modes says so on
connecting (*block upload*, *block download*), and large transfers use them:
reading a map or uploading memory asks for up to 255 elements an UPLOAD and
takes the answer in as many packets as it needs, and writing or programming
sends a block of packets with only the last answered -- as many as the slave
says it takes, as far apart as it asks. A slave without them, and every CCP
slave, since CCP has none, is talked to a packet at a time. A block that goes
wrong is sent again whole, from where it started. CCP writes and programs six
bytes a frame with DNLOAD_6 and PROGRAM_6 where the slave has them, and five
with DNLOAD and PROGRAM where it does not.

Connecting over XCP also asks the slave, with GET_ID, which A2L it goes
with, and says so. A name that is not the A2L loaded is said but not warned
about, since files are renamed far more often than they are wrong; the EPK,
below, is the real check. GET_ID is optional, and a slave without it is
connected to all the same; an answer the slave has compressed or encrypted is
said and not read. Connecting also asks GET_VERSION, and says which versions
of the protocol and of XCP on CAN the slave follows, where it answers.

A slave can end the session itself, and says so with an event; pycangui is
then disconnected, as the slave already is.

GET_STATUS, asked on connecting, says more than what is locked. A slave
that has lost its calibration and page setup, or its DAQ lists -- an ECU
that changed state, say -- says so, and pycangui clears the flag, as XCP
asks before the setup is made again. One that changes state while connected
says so with an event, and pycangui asks again, reads the pages again and
sets its DAQ lists up again. The log also says when the slave is still
storing its calibration, or is already sending DAQ lists: those stored in
it to start at power-up are taken up, if pycangui stored them (see
*Stored lists* below).

On CAN FD, a value small enough goes in one SHORT_DOWNLOAD, address and
all, rather than SET_MTA and DOWNLOAD; classic CAN's eight bytes have no
room for it. A slave without SHORT_DOWNLOAD is written the usual way from
then on.

### When the slave does not answer

XCP says what to do when an answer goes missing, and pycangui does it. The
command is sent again, up to twice, each time after a SYNCH, which puts the
slave back to waiting for a command. Where the command moves the slave's
memory pointer -- UPLOAD, DOWNLOAD, PROGRAM -- the pointer is put back first,
so a lost answer cannot make a read or a write skip bytes or repeat them. A
slave that answers ERR_CMD_BUSY, or that it cannot reach what was asked for
just now, is asked again a moment later. The log says each time it happens;
three silences in a row and the command is given up on.

A slave may send an event at any moment, a command's answer still to come:
that DAQ has overrun, say, or that it has ended the session. The log says
which, no more than once a second for the same one, and the command goes on
waiting for its answer. A DAQ packet flagged as coming after a lost cycle is
read as any other. Lost cycles are counted in the log, whether the slave
flags them in its packets or says so with EV_DAQ_OVERLOAD.

The seed and key are not sent again piece by piece: an unlock that loses an
answer is started over, with Unlock. Nor is CONNECT, or PROGRAM_RESET, which
a slave that resets at once never answers.

How long to wait is the A2L's, from the `PROTOCOL_LAYER` in its XCP
`IF_DATA` (XCP on CAN's own, where it has one): T1 for most commands, T2 for
BUILD_CHECKSUM, T3 for PROGRAM_START, T4 for PROGRAM_CLEAR, T5 for PROGRAM
and PROGRAM_RESET, T6 for CONNECT, and T7 before a busy slave is asked again.
Without one, a second for most commands, thirty for erasing, summing and
programming, and a fifth of a second for T7. Loading an A2L says which it
gives. CCP has no SYNCH, and waits as it always has.

Two smaller differences are handled without asking. CCP is a Motorola-order
protocol, so values are read big-endian, where XCP uses the order the slave
declares on connecting. And every CCP command carries a counter which the
answer echoes; pycangui sends one and does not insist on it coming back
correct, because slaves in the field are careless with it and refusing a good
answer over a counter would waste an afternoon.

Set the identifiers, Connect,
choose **Load...** under the **A2L** button, on its own row above the tabs since both
tabs use the file, and the MEASUREMENTs and CHARACTERISTICs appear. A file
big enough to take more than a moment shows how far it has got, and *Cancel*
while it is being read leaves the A2L there was in use.
Double-click to read one, edit a characteristic's value to write it (unlock CAL
first -- the seed-to-key algorithm is
[`hooks/xcp.py::compute_key`](hooks.md), or the seed and key DLL named
with **Seed and key DLL...** under the arrow of the **Unlock CAL** button, which is the same one the [UDS](uds.md) pane
uses and is described there), and tick *Plot* to poll a measurement into the
**Signals and Plot** pane. A real A2L runs to hundreds of parameters, so the
box above the list filters them: match on the name, the address in either hex
or decimal, the type, the unit or the description, with several words all
having to match, and *MEASUREMENT* or *CHARACTERISTIC* narrowing it to one
kind. **Plotted** shows only the ones ticked for the plot, which a filter
would otherwise hide while they went on being read. Where the A2L sorts its
parameters into `GROUP`s and `FUNCTION`s, the **Group** box beside the filter
shows one of them at a time, with the groups inside it, each listed under the
one it is in; the filter then narrows that further. A file with none shows no
box. Structures, as A2L 1.7 writes them (a `TYPEDEF_STRUCTURE` and an
`INSTANCE` of it), are listed by their parts: `Engine.speed`, `Engine.inner.a`,
and `Engines[1].speed` for an array of them. A group that names the instance
holds all of its parts, and an `OVERWRITE` in the instance changes the
conversion, limits, unit or format of the part it names. A part reached
through a pointer (`ADDRESS_TYPE`) is listed and not read. The demo's
`Limits` is one. Which file the names came from is shown beside the
**A2L** button, and **Remove** under it forgets the file -- including one that has moved since, which
is reported at startup and then sits there marked *(missing)*. **Reload** reads it
again, after a new build has written it.

Two more entries under the **A2L** button ask a connected XCP slave with GET_ID.
**Load from the slave...** uploads the A2L the slave holds, saves it where you
choose, and loads it as **Load...** would; few slaves hold their own, and one that
does not says so. **Ask the slave** has the other things GET_ID can be asked for,
one at a time -- its text, its A2L's name, path or URL, its EPK, its ECU, its POD
system id -- and the output says what it answered. Which of them a slave answers
is up to it.

The file is watched while it is loaded, and when it is changed on disk -- once
it has been left alone for a second, and only if what is in it is different --
you are asked whether to read it again. *No* is not asked again until it
changes again, and a change during a transfer is asked about when the transfer
has finished. Reading it again keeps the parameters ticked for the plot and
the curves and maps open as tables, where the new file still has them. An A2L
copied into the workspace is a copy that never changes by itself, so it is the
file it was copied from that is watched, and Reload copies that in again
first; the tooltip on the file's name says where it came from. The demo device
answers XCP on 0x7A0/0x7A1 and CCP on 0x7B0/0x7B1 at station 1, and both match
`resources/demo.a2l`.

The parameters are on the **Parameters** tab. Flashing, reading memory out
and checksums are on the **Transfer** tab, and calibration pages on the
**Pages** tab, both described below.

## DAQ lists: measured by the ECU

A slave with DAQ lists can send a measurement itself, every time one of its
events happens -- every 10 ms, say -- with its own timestamp, instead of
being asked for it ten times a second. When the slave has them, connecting says
so in the output, with how many events it has, and the **Rate** column appears
beside *Plot*. Click a row's rate to choose *polled* or one of the events; the
choice is kept for next time. Until one is chosen, a measurement is on the
event its A2L gives it (`DAQ_EVENT` in its `IF_DATA XCP`); otherwise, where
the A2L says how often the ECU changes it (`MAX_REFRESH`), on the quickest
rate not faster than that -- the demo's CoolantTemp, every 100 ms, over CCP;
otherwise on the fastest. Where the slave has prescalers -- every CCP slave does -- each
event is offered every second, fifth and tenth time it happens too, *50 ms: 10
ms, 1 in 5*, unless another event already has that period. The events are named as the A2L's `DAQ` block names them, or as the
slave does where the A2L has none; a measurement the A2L ties to a
`FIXED_EVENT_LIST` can be put only on those.

Nothing has to be started: the lists are made, or on a slave with fixed
(static) lists cleared and filled, whenever what is ticked or its rate
changes, and started together. What the lists cannot hold -- too many values,
a value bigger than an entry, an event with no list left -- is polled instead,
and the output says which and why. The ECU's timestamps are put on pycangui's
clock, so its values line up with everything else in **Signals and Plot**,
and pausing stops the lists until the pause ends. Disconnecting stops them
too. A slave that loses DAQ cycles because it has too much to send says so in
its packets, and the output says how many so far, no more than once a second.

A slave that protects DAQ with its seed and key is unlocked on connecting, by
the same hook or DLL as **Unlock CAL**, before anything about DAQ is asked.
Without a key algorithm it says DAQ is not available, and everything is
polled.

What kind of DAQ the slave has is asked of it (GET_DAQ_PROCESSOR_INFO,
GET_DAQ_RESOLUTION_INFO and, for fixed lists, GET_DAQ_LIST_INFO). All three
are optional in XCP, and what a slave without one does not say is taken from
the A2L's `DAQ` block in its `IF_DATA XCP` -- XCP on CAN's own, where it has
one -- and the output says so. Without either, DAQ is not available.

What the slave says limits how the lists are filled. One that takes a single
address extension in each ODT, or in each list, has measurements in
different address spaces put apart; an entry's address must be a multiple of
the slave's entry size, and one that is not is polled. A fixed list the slave
keeps for stimulation is not used to measure, and an event that takes only so
many lists, or none just now, is given no more.

The lists' packets come on the slave's response identifier, unless the A2L's
`XCP_ON_CAN` gives a list or an event identifiers of their own
(`DAQ_LIST_CAN_ID ... FIXED`, `EVENT_CAN_ID_LIST`); those are listened to as
well, and so is the identifier the slave names for each list it sends, where
it answers GET_DAQ_ID. The trace marks them *XCP DAQ*.

CCP has DAQ lists too, and they are always the slave's own: connecting asks
how many it has (GET_DAQ_SIZE, list by list), and they are filled and started
the same way. A CCP slave cannot be asked what its events are, so they are
the A2L's `RASTER`s in its `IF_DATA ASAP1B_CCP` -- without them there is
nothing to choose, and everything is polled. Where its `SOURCE`s tie a list to
one raster (`QP_BLOB ... RASTER`), that list is only started on that raster,
as such an ECU insists. A CCP packet carries no
timestamp, so its values are timed by when they arrive. A slave without
START_STOP_ALL has its lists started and stopped one at a time.

**Predefined lists** are the slave's own: made and filled before pycangui
connects, and not to be changed. No command asks a slave what is in one, so
it is the A2L that says, in the `PREDEFINED` block of the list's `DAQ_LIST`
-- each ODT and the address, size and address extension of each entry. A
measurement ticked that a predefined list already carries is measured with
that list, which is started as it is, on the event of the first measurement it
carries, unless the list is tied to an event of its own; whatever else the list
sends is passed over. A list is used only where the slave says too that it is
predefined: one of a dynamic slave's first lists, or a fixed list
GET_DAQ_LIST_INFO marks so. The output says which predefined lists are in use.
The demo XCP slave's list 0 is one, with EngineSpeed and BatteryVoltage in it.

**Stored lists.** The **DAQ** button beside *Read selected* (XCP only) has
the slave keep the lists it is sending in its own memory:

- **Store in the slave** stores them. On connecting again they are started as
  they are, nothing written to the slave, with the same measurements ticked on
  the same events.
- **Store and start at power-up** stores them for the slave to start by itself
  every time it powers up, before anything connects (XCP's resume mode). On
  connecting, pycangui reads what the slave is already sending, and leaves the
  lists running. Offered only for a slave that says it can resume, in
  GET_DAQ_PROCESSOR_INFO or with `RESUME_SUPPORTED` in the A2L.
- **Clear stored** has the slave forget them.

The lists are stored with a session configuration ID worked out from what is
in them, and pycangui keeps the same ID with what it stored. GET_STATUS says
which ID the slave holds: lists stored with another ID, by another tool or
another set-up, are left alone, and set up afresh once something is ticked.
The demo XCP slave can store its lists, and resume.

Not done: stimulation (STIM).

## Transfer: flashing, uploading and checksums

The **Transfer** tab is the [UDS](uds.md) pane's firmware transfer for a slave
flashed over XCP or CCP. The connection above it is the one it uses, and its
log is the pane's. **Operation** chooses what it does:

- **Program (flash)** erases each area the file has bytes for, then writes
  them: PROGRAM_START, PROGRAM_CLEAR and PROGRAM over XCP; CLEAR_MEMORY and
  PROGRAM over CCP.
- **Download (RAM)** writes with DOWNLOAD and erases nothing, for memory that
  is written like RAM, a calibration page say.
- **Upload to file** reads the ticked areas into an Intel HEX, S-record or raw
  binary file. A raw binary has no addresses, so it holds one area only.
- **Checksum** has the slave sum each ticked area with BUILD_CHECKSUM. With a
  file chosen, it sums the file's bytes in each area instead, and compares. An
  area bigger than the slave sums at once is summed in blocks: no bigger than
  the A2L's `MAX_BLOCK_SIZE`, and, where the slave refuses a block and says the
  most it takes, no bigger than that.

The file is an Intel HEX, S-record or raw binary, as on the UDS tab; a raw
binary needs its start address typed in.

### Areas

Where UDS sends each segment of a file where the file says, here the A2L has a
say as well. The **Areas** table lists the stretches of memory that may be
programmed, and the order they are erased in and written in. They come from the
A2L's programming `SECTOR`s, in the `PGM` block of its XCP `IF_DATA`, which give
both orders. A file with no sectors gives its `FLASH` memory segments instead,
taken in address order. Only the file's bytes inside a ticked area are sent.
**In file** says how many bytes, in hex, that is for each area.

An area the file has nothing for is not erased, since erasing it would only take
away what the slave had there. The demo A2L's header sector is erased first and
written last, which is the usual reason for the two orders: a flash cut short
leaves no valid header pointing at half an application.

The A2L is not always right, and not always there, so the table can be changed:

- untick an area to leave it alone;
- edit an area's address, size or either order;
- **Add** an area the A2L does not list;
- **From slave** asks an XCP slave for its own sectors, with GET_PGM_PROCESSOR_INFO
  and GET_SECTOR_INFO, names and orders and all, and makes them the areas;
- **From file** makes the file's own segments the areas, to flash it as it is;
- **Write bytes in no area too** sends the file's bytes that no area covers,
  each run of them as an area of its own, after the rest. Without it they are
  left out, and the log says which.

An edited table is kept, and comes back next time, until **From A2L** puts the
file's areas back.

### How it is done

- **Erase first** clears each area, whole, before anything is written.
- **Unlock** does the seed and key first, for the PGM resource to program and
  CAL to download. The key comes from the same hook or DLL as *Unlock CAL*.
- **Verify** checks what was written. *Checksum* has the slave sum each run it
  was sent, and compares that with the file. *Read back* reads it all out
  again, which is slower but says where it first differs.
- **Checksum** chooses the algorithm to compare with. Left as it is, that is
  the one an XCP slave says it used, or else the one the A2L names: the
  `CHECKSUM` block in XCP's `IF_DATA`, or `CHECKSUM_PARAM` in CCP's `TP_BLOB`,
  whose procedure numbers are XCP's checksum types. A CCP answer does not say
  which algorithm made it, so for CCP the A2L is what makes a comparison
  possible. A procedure number above XCP's is the maker's own: it is shown,
  and nothing is compared unless one is chosen here. The A2L's largest block
  (`MAX_BLOCK_SIZE`, or the second number of `CHECKSUM_PARAM`) is kept to:
  a longer stretch is summed a block at a time.
- **Reset after** sends PROGRAM_RESET, so the slave starts what it was given.
  It is XCP only, since CCP has no reset, and the pane is disconnected
  afterwards.
- **Flash driver** is code some slaves need in their RAM before they can
  program their flash. Each segment of the file chosen -- Intel HEX or
  S-record, so it says where it goes -- is announced with PROGRAM_PREPARE and
  downloaded, before PROGRAM_START. Most slaves need none, and it is left empty.
- **Slave verifies** sends PROGRAM_VERIFY once everything is written, before
  any reset, for the slave to check for itself that what it was given fits --
  its calibration areas, its code areas or the whole flash, as chosen beside
  it. With a value, in hex, the slave checks against that; left empty, the
  value is the A2L's `PGM_VERIFY` (in the XCP `SEGMENT` of an area's memory
  segment) where there is one, and otherwise the slave runs its own check.
  What either means is the project's to say. A slave that finds it wrong
  fails the flash. XCP only. The demo slave's own check is that the header
  starts *VALID*, and the value it takes is the CRC-32 of the code areas or
  of the whole flash.

Before programming, the slave is asked how it programs
(GET_PGM_PROCESSOR_INFO), or the A2L's `PGM` block is taken for one that will
not say. One that programs only by block sequence (functional mode) is not
programmed: pycangui sends physical addresses. One that insists on compressed or
encrypted data says so in the log.

Compressed or encrypted data is the file's, not pycangui's doing: the file is
sent as it is, and the slave told which methods it is in with PROGRAM_FORMAT.
They come from the A2L -- the sector's programming method, and the compression
and encryption of the XCP `SEGMENT` of the memory segment it is in -- and
an area with none is sent without PROGRAM_FORMAT, as most are. Such an area is
not verified, since what the slave stores is not the bytes sent. The demo slave
takes one encryption, every byte inverted, to show it working.

Programming asks first, once a session, and says what will be erased and
written, in order. *Cancel* stops after the piece being sent now. Polling waits
while a transfer runs, and the DAQ lists are stopped and started again after
it, set up afresh since a reset loses them. The demo device's XCP and CCP slaves have flash from
0x4000: erased to FF, and programming can only turn ones into zeros, as real
flash does. Their checksums are CRC_32 over XCP and ADD_12 over CCP, as the
demo A2L says, in blocks of up to 0x100 bytes. The XCP slave takes a flash
driver from 0x3000.

## Calibration sets

A calibration set is the values of characteristics kept in a file, to put
back later, hand to someone else, or compare. pycangui writes and reads
**DCM**, the plain text every calibration tool exchanges, with the values
physical -- after conversion -- so a set can be read and edited by hand. The
three entries are under the **A2L** button, once connected:

- **Save calibration set...** reads the characteristics the list shows -- all
  of them, or those the filter and the group leave -- from the ECU into a
  file: values, arrays, text, curves and maps with their axis points, and
  shared axes.
- **Load calibration set...** writes a file's characteristics into the ECU,
  after asking. Shared axes go first, since the curves and maps that use them
  are laid out by them; a curve's own axis points go with it. Left out, and
  listed in the output: a name the A2L does not have, a value outside the
  A2L's limits, a size that is not the ECU's, and a curve or map whose shared
  or fixed axis is not the file's, since its values would then be against
  other points.
- **Compare with calibration set...** reads the ECU and opens a window of
  what differs from the file, and in what: values, an axis, the size, text.

Parameters that share memory, as the demo's `Limits` and `SpeedLimit` do,
are each in a set: loading one with both writes the second over the first.
Writing needs calibration unlocked, as a single value does.

## Pages: calibration pages

A slave with calibration pages keeps more than one copy of its constants: a
working page, which calibration writes, and a reference page, usually how
they shipped. The **Pages** tab lists them, and ticks the page the ECU works
from and the page pycangui reads and writes. Connecting reads them where the
A2L lists pages, and the connection bar then says which is in use; **Read**
asks again.

- **Use page** switches the selected page's segment to it, for the ECU and
  pycangui both. Its arrow switches only the ECU, or only pycangui -- so a
  value can be prepared on one page while the ECU runs on the other, then
  switched to at once -- or every segment to that page number. Values
  already shown were read from the page before: read them again.
- **Copy over** copies the selected page over another of its segment, the
  reference over the working page to start again from it. It asks first,
  since what was on that page is lost. A read-only page is not offered.
- **Freeze** marks the selected page's segment, where the slave can freeze
  segments; the *Frozen* column says which are.
- **Store** has the slave store its calibration in non-volatile memory, to
  keep it through a power cycle, and waits until the slave says it has. A
  frozen segment stores the page pycangui is on as its page 0, which the
  ECU starts on -- the way to make a page prepared on the side the one the
  ECU wakes up with. It asks first. XCP only, with SET_REQUEST; a slave
  without it says so.

Over XCP the slave says which segments and pages it has
(GET_PAG_PROCESSOR_INFO, GET_SEGMENT_INFO, GET_PAGE_INFO), and switching and
copying are SET_CAL_PAGE and COPY_CAL_PAGE. A slave that will not say has the
pages the A2L's `SEGMENT` and `PAGE` blocks list. CCP has one active page,
which the ECU and pycangui both use, and knows a page only by where it
starts, so the pages are those of the A2L's `DEFINED_PAGES`: switching is
SELECT_CAL_PAGE, and copying MOVE. The demo device's slaves have a working
and a read-only reference page for their constants, as the demo A2L says;
the XCP one can freeze its segment and store its calibration.

## What is read from an A2L

Single values, and rows of them:

- **Measurements**, and **characteristics** of type `VALUE`. A characteristic's
  data type comes from the record layout it names, as the standard has it.
- **Conversions**: `LINEAR`, `IDENTICAL` and `RAT_FUNC`, including one over a
  straight line (a period shown as a frequency) and one with a square in it,
  whose two answers are chosen between by the parameter's limits. A
  `COMPU_TAB` of numbers is looked up, interpolated between its rows for
  `TAB_INTP` and not for `TAB_NOINTP`, which uses the table's default for a
  raw value it does not list. A `FORM` formula is worked out, with `X1` the
  raw value; it can be written only where the file gives `FORMULA_INV` as
  well. A formula is checked when the file is read: arithmetic, comparisons,
  bit operations and the usual functions (`sqrt`, `exp`, `log`, `sin` ...)
  only, so nothing in an A2L is ever run as code. Anything else -- a formula
  with more than that in it, a conversion of another kind -- and the value is
  shown **raw**, with *raw* as its unit: a true raw number rather than a wrong
  converted one.
- **Named values** from a `COMPU_VTAB` or `COMPU_VTAB_RANGE`: shown as *Run (1)*,
  and written as the name, the number, or both.
- **How a value is shown**: to the places after the point the `FORMAT` asks
  for -- the parameter's own, then its conversion's, so `%6.1` shows 13.2 --
  and with the parameter's own `PHYS_UNIT` where it gives one, in place of its
  conversion's. A value shown raw is shown as it is, whatever either says.
- **Text**: an `ASCII` characteristic, as many bytes as its `NUMBER` or
  `MATRIX_DIM` says, is read as text up to its first NUL and written as text,
  with NULs after it to fill the space; text longer than the space is not
  written.
- **Groups and functions**: `GROUP` (with `REF_CHARACTERISTIC`,
  `REF_MEASUREMENT` and `SUB_GROUP`), `FUNCTION` (with what it defines, uses and
  puts out, and `SUB_FUNCTION`), and the `FUNCTION_LIST` an older file puts in a
  parameter, for the **Group** box.
- **Bit masks.** A masked value is read as its own bits. Writing one has the
  slave change just those bits with MODIFY_BITS, in one step, so that nothing
  else sharing the value can change it in between. A slave without
  MODIFY_BITS, or bits it cannot reach (more than 16 apart, or in a value whose
  byte order is not the slave's), has the stored value read first and written
  back with the other bits as they were.
- **Byte order**: the parameter's own where it states one, then the file's, and
  only then what the slave said when it connected.
- **Address extensions**: a parameter's `ECU_ADDRESS_EXTENSION` goes out with
  its address, for a slave with more than one address space.
- **Older files**, from before `ECU_ADDRESS`: a measurement's address is taken
  from the `KP_BLOB` in its `IF_DATA`, for the CCP, ETK and KWP2000 layouts.
- **Included files** (`/include`), beside the file that names them.
- **The EPK**: `EPK` and `ADDR_EPK` in `MOD_PAR` name the software build the
  file was made for and where the slave keeps its own. On connecting, or on
  loading the file while connected, the slave's is read and compared, and a
  different one is a warning in the Event Log: an A2L for another build has
  addresses that may be wrong, and reads and writes there go to the wrong
  place without anything else saying so.
- **`MAX_DLC_REQUIRED`** in `XCP_ON_CAN`: every command is sent as a full
  eight-byte frame, for a slave that ignores a shorter one.
- **CAN FD**: a `CAN_FD` block in `XCP_ON_CAN`, or an identifier with bit 30
  set, has commands sent as CAN FD frames, each a length CAN FD has, and up to
  the block's `MAX_DLC` with `MAX_DLC_REQUIRED`; with a data bit rate given, the
  data goes at it. The bus must be connected for CAN FD too, and connecting
  warns when it is not.
- **`CAN_ID_BROADCAST`** is offered by **Find**, and
  **`CAN_ID_MASTER_INCREMENTAL`** has each packet of a block sent on the
  command identifier one higher than the last.
- **Arrays**: a measurement with `MATRIX_DIM` or `ARRAY_SIZE`, and a `VAL_BLK`
  characteristic. The row shows the type and how many, `UWORD[16]`.
  Double-click it to read every value, which opens it into a row for each,
  `name[0]` onwards; or expand it and read, edit or tick *Plot* on one value.
  The output gives the whole row on one line. An array is written one value at
  a time, not as a whole. Up to 1,024 values are read in one go; a bigger array,
  up to 4,096 values, is still opened, and its values read one at a time.
- **Arrays of two and three dimensions**, shown as `UBYTE[2][24]`. The values
  are read in the order they are stored and named the way C names them, so the
  names count up with the last index changing fastest: `name[0][0]` to
  `name[0][23]`, then `name[1][0]`. An A2L gives the sizes as `MATRIX_DIM 24 2`
  and stores the values row by row unless it says column by column; row by row,
  the first size is the one that changes fastest, so that is two rows of
  twenty-four. Generators do not all agree on this, so the array's tooltip says
  what the file wrote and how it was taken. If the sizes look the wrong way
  round for your controller, the values are still each at the right address,
  in order: only the split into rows is in question.

## Curves, maps and cuboids

A **CURVE** is values over one axis, a **MAP** values over two, and an
**AXIS_PTS** is axis points kept apart, which several curves and maps share.
Double-click one to open it as a table, with its axes along the top and down
the side, and read it. Each cell is a value of its own: type into it to write
it, after unlocking CAL, as for any characteristic. Expand the row in the list
to read, write or plot one value from it. A map's values are named `[x][y]` --
`IgnitionMap[2][3]` is the third speed and the fourth load -- whichever way
round they are stored, and a curve's own axis points are `IdleCurve:x[0]`
onwards, which are written the same way.

A **CUBOID** is values over three axes: a map for each point of its Z axis,
stored one after the other, each as a map is. Its values are named `[x][y][z]`,
and its table shows one map at a time, for the Z point chosen beside *Read*;
the graph is that map's. The demo's `IgnitionCorrection` is one, by speed,
load and coolant temperature. A DCM file has no block for one, so a
calibration set leaves it out and says so.

Below the table is a graph of the same values: a curve against its axis, a
map as a line for each point of its Y axis (the legend says which), and an
AXIS_PTS as its points in order. It is drawn again as values are read or
written, in the colours chosen for Signals and Plot, and a point not read yet
is left out. Drag the bar between the two to give either more room.

Where everything is comes from the **record layout**, which lists the parts in
order: the number of axis points, the points, the values, and anything else a
generator keeps there. Each part starts after the one before it, moved on to
its type's alignment (`ALIGNMENT_*` in the layout or `MOD_COMMON`, and
otherwise the type's own size). Where the number of points is kept in the
slave (`NO_AXIS_PTS_X`), it is read first, and the table laid out from it: a
curve of six points takes less room than one of eight, unless the layout says
`STATIC_RECORD_LAYOUT`. Until then the list shows the type as `UWORD[?]`.

The axes read are those whose points are somewhere to be read: kept with the
curve (`STD_AXIS`), in an `AXIS_PTS` (`COM_AXIS`, through `AXIS_PTS_REF`), or
worked out from the file (`FIX_AXIS`, by `FIX_AXIS_PAR`, `FIX_AXIS_PAR_DIST` or
`FIX_AXIS_PAR_LIST`), which are shown and cannot be typed into because the
slave keeps none. The demo device has one of each: `IdleCurve`, whose number of
points is in the slave, and `IgnitionMap`, with a shared speed axis and a fixed
load axis.

An axis normalised by something else -- a `CURVE_AXIS`, by the curve its
`CURVE_AXIS_REF` names, or a `RES_AXIS`, by the rescale pairs of the
`AXIS_PTS` its `AXIS_PTS_REF` names -- keeps no points: the ECU turns the
input into a place along the table, and the table's values are at places 0, 1,
2 and on. That is what its axis shows, labelled with what normalises it; what
input each place stands for is in the normalising curve, which is read and
shown as a curve of its own. The demo's `IdleTrim` is one, normalised by
`IdleTrimPlace`. The rescale pairs themselves are not read.

Axis points stored as differences (`DEPOSIT DIFFERENCE`, on an `AXIS_PTS` or
on an axis kept with its curve) are each what the point is more than the one
before, the first more than nothing: they are added up as they are read, and
shown as the points they make. Writing one point also changes the next one's
difference, so that the points after it stay where they were. One point is not
measured on its own, since what is stored there is only its difference.

## What is not read

Listed, in grey, and not read: maps of four and five dimensions
(`CUBE_4`, `CUBE_5`), the rescale pairs of a `RES_AXIS`, a part of a
record reached through a pointer, arrays of more than 4,096 values, a
measurement the file gives no address, and a characteristic whose record
layout is missing. They are listed so that
the file is seen whole, and the
*Value* column says why. A characteristic marked `READ_ONLY` is read and cannot be edited.
Hovering over any parameter gives its description, address, type and limits.

Where the A2L gives the XCP on CAN identifiers, loading it says so in the pane's
output, and **IDs from A2L** puts them in the boxes.

## Limits

An A2L gives each characteristic a lower and an upper limit: whoever wrote it
saying what the controller is meant to be given. They are in the parameter's
tooltip. A value typed outside them is asked about before it is sent, every
time, with the limits shown; *Cancel* is the default and puts the cell back as
it was. Limits of 0 and 0 are a generator with nothing to say, and stop
nothing. From the [console](console.md), `xcp.write(name, value)` refuses a
value outside the limits, and `xcp.write(name, value, beyond_limits=True)` is
how a script says it is meant.

The A2L is loaded again next time. One kept outside the workspace can be copied
into it when you load it, so it travels with the workspace; see
[Workspaces](workspaces.md).
