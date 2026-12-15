[&larr; Contents](manual.md)

# CAN adapters and channels

## Channels

pycangui talks to several CAN buses at once -- a second port on a multi-channel
adapter, or a second adapter entirely. Use **+** on the toolbar to add a
channel, then give it its own interface, bitrate and connection; each channel's
settings are remembered by name. **-** removes the selected channel.

Pick the interface and open the **Port** list: pycangui asks it which adapters
are attached and lists them, so the port is chosen rather than guessed (it
is `can0` on socketcan, `PCAN_USBBUS1` on a PEAK, and plain `0` on an IXXAT).
Detection also runs in the background when you change interface. It is
designed only to list adapters, without transmitting or applying a bitrate.

Channel numbers belong to an adapter, so **two identical dongles both offer
channels 0 and 1**. The list shows each one's hardware id or serial number to
tell them apart, and the whole configuration is used to open the bus -- picking
the second dongle really does connect to the second dongle, not to whichever
the driver enumerated first. Which one you chose is saved with the channel and
shown in its description.

Where an interface cannot enumerate, opening the list still offers something
rather than nothing: the conventional names for that interface, the default
the backend declares in its own signature (PCAN says `PCAN_USBBUS1`, NI-XNET
says `CAN1`), and for the serial adapters the serial ports actually present.
The box stays editable, so anything typed in is kept. An interface with no
channel at all shows it empty and greyed.

The status bar shows each channel's **bus load** -- an estimate from the
frames seen and the configured bitrate, including nominal bit stuffing --
beside a coloured dot for how its controller is doing (see *Controller state
and bus off* below). An asterisk marks the channel selected in the toolbar,
and after the channels come the recording in progress, if there is one, and
the total number of frames seen. A recording shows, in brackets, how long it
has run, the frames written to the file and the file's size. The size is
what is on disk, which grows in steps rather than frame by frame, because
frames are written out in blocks, and it is left out until the first block
is written, which on a quiet bus can take a while. The frame count shows the
recording is working in the meantime.
When it stops, the Event Log says the final figures. The trace's *Channel* column says which bus a frame came from.

The trace, the recorder and the decoders always see **every** connected
channel, on one shared clock, so an ECU forwarding messages between two buses
can be watched from both sides with comparable timestamps. The channel picked
in the toolbar is the one the protocol panes ([CANopen](canopen.md),
[UDS](uds.md), [J1939](j1939.md), [XCP](xcp.md)) work with; switching channel looks to them like a disconnect and a reconnect.

## Sharing frames with other programs

The **udp_multicast** interface shares frames with other programs built on
python-can, on this computer or the local network, with no adapter: a channel
like the others, and how far it reaches is *Tools > Settings > UDP multicast*.
[UDP multicast](udp-multicast.md) describes both.

## CSS Electronics CANsub

The **cansub** interface comes installed with pycangui. A CANsub connected
by USB shows up on the computer as a network adapter, so whether it is on
USB or Ethernet it is reached the same way: by its name, `[DEVICE-ID]-usb.local`
or `[DEVICE-ID]-eth.local`, with the channel after an `@`, counted from 1
(`aabbccdd-usb.local@1`). The device ID is on its label.

The **Port** list finds them by mDNS, which listens on UDP port 5353, so the
first scan can bring up the Windows firewall asking whether pycangui may use
the network. Refused, the scan finds nothing, but a name typed in still
connects. A connection is checked against the CANsub's own certificate.

The plugin also brings **socketcan_vcan**, on Linux only: a SocketCAN `vcan`
whose frames keep the timestamps they were sent with, which is how a CANsub's
frames are bridged onto a vcan with the device's times for other tools.

## Bitrates and CAN FD

Bitrates run from 50 kbit/s to 1 Mbit/s.
Ticking **FD** adds a **Data** rate beside it -- 500 kbit/s to 10 Mbit/s, and
2 Mbit/s unless you change it -- since the arbitration phase still runs at the
bitrate on the left. python-can has no way to ask an
adapter which rates it supports, and no common way to set an FD data rate
either: only the IXXAT and Vector backends take a `data_bitrate`, socketcan
takes `fd=True` and gets its data rate from `ip link`, and PCAN, Kvaser and
slcan take neither -- FD is a `can.BitTimingFd` to them, which needs the
controller's clock frequency and cannot be worked out from a bitrate. Where
the choice cannot be sent, the Event Log says so rather than letting the
channel open as classic CAN with FD ticked on screen.

On an FD channel the [**UDS**](uds.md) pane offers **CAN-DL** beside the transport:
how many bytes go in one ISO-TP frame. Eight is all a classic bus can
carry, and the FD lengths -- 12, 16, 20, 24, 32, 48, 64 -- are what makes
running UDS over FD worth the trouble, since at 64 there are eight times
fewer flow control rounds. **BRS** beside it switches the data phase to
the faster rate; without it an FD frame runs end to end at the arbitration
bitrate and the data rate never gets used. Both follow the channel rather
than the box that was ticked: a channel that opened classic offers 8 and
nothing else.

## Controller state and bus off

A CAN controller counts the errors it is involved in, and the count decides
how far it is still allowed to take part. Each channel in the status bar has
a dot for where it stands:

| Dot | State | What it means |
|-----|-------|---------------|
| Grey | down | Not connected. |
| Green | error active | Taking part in the bus normally. |
| Amber | warning, error passive | Errors are being counted. The controller still works, but something is wrong -- usually the bitrate, the wiring or the termination. Error passive is the last step before bus off. |
| Red | bus off | The controller has stopped taking part altogether, and hears nothing until it is restarted. |
| Red | adapter fault | The adapter itself is not working, for example because it was unplugged. Check it, then disconnect and connect again. Only PCAN reports this. |

The text beside the dot names the state whenever it is not green, and
hovering over a channel says how the state is known -- because python-can has
no common way to ask, and only some adapters tell. **socketcan** reports it
in its error frames, **PCAN** answers a status query, and **IXXAT** reports
bus off. Everything else is judged on error frames alone: amber while they
arrive, but a controller that has gone bus off quietly looks exactly like an
idle bus. On those adapters, a channel that falls silent after a burst of
errors is worth suspecting.

The [Event Log](event-log.md) says when a controller goes *error passive*
as a warning, *bus off* or *adapter fault* as an error, and when it is back.

**Recover from bus off** is on the menu that opens when you click a channel.
It restarts the controller: PCAN, Vector and NI adapters through their own
reset; socketcan with `ip link set <channel> type can restart`, which needs
the right to configure the interface (if pycangui does not have it, the Event
Log gives the command, and a `restart-ms` set when the interface is brought
up makes the kernel restart it by itself); and anything else by closing the
channel and opening it again, which the protocol panes see as a disconnect and
a reconnect.

pycangui is designed not to restart a controller by itself. One that goes bus off again
straight away is saying the cause is still there, and restarting it onto the
wrong bitrate only puts more error frames on a bus that has working nodes on
it. Fix the cause, then recover.

## Message filter

**Filter** on the toolbar, beside Connect, sets which identifiers the
selected channel accepts. The same dialog is on each channel in the status
bar, by left click or right click. It is the one thing in pycangui that loses
frames.

Everywhere else that narrows what you see -- the [trace](trace.md)'s filter
box and Filter menu, Pause, Latest per ID -- hides rows and keeps the data,
and relaxing it brings everything back. A message filter is handed to
python-can, which gives it to the adapter's driver where the adapter can do
the work and drops the frames as it reads them where it cannot. Either way
they never reach pycangui: not traced, not decoded, not counted, not
recorded, not exported, and not answered. A filter that leaves out a node's
SDO replies stops [CANopen](canopen.md) talking to that node, and nothing
about the symptom will point at the filter.

So a filtered channel **says FILTERED and blinks**, in the status bar and on
the toolbar button both, for as long as the filter is on. The two share one
clock, so they are never caught in opposite phases. That is deliberate and there is no way to quieten
it: somebody who set a filter an hour ago and forgot is exactly who it is
for. Applying one is also a warning in the [Event Log](event-log.md), and it
is said again on every connect.

A rule is an identifier and a mask, and a frame is accepted when its
identifier, masked, equals the rule's identifier masked. All bits set -- the
default -- is one identifier exactly. Clearing the low bits widens the rule
to a block, so `0x180/0x780` is every id from 0x180 to 0x1FF, which on
CANopen is TPDO1 from any node. Standard and 29-bit identifiers are separate,
so a bus carrying both needs a rule for each. **No rules at all means every
frame is accepted**, which is the normal state.

Type an identifier into the box at the bottom of the dialog to be told
whether the rules as they stand would let it through, before finding out on
a bus. Rules are kept per channel in the workspace, and are back in force as
soon as the channel is opened -- including one that was left in place when
the workspace was last closed.

## Before it disturbs equipment

Every time pycangui starts it shows a notice saying what it is capable of, which you click through with **Continue**, or leave with **Quit**. 

**It is the one dialog here you cannot switch off.** It costs no time as the libraries pycangui needs load behind it.

After that, pycangui is designed to ask before it can disturb equipment that is not its own,
once a session for each: joining a **real bus** (naming the bitrate, because a
controller at the wrong one cannot read a frame and signals an error on every
one it sees, which can drive the working nodes off the bus), **transmitting**
onto one, **replaying** a log onto one, and starting a
[**simulated node**](virtual.md) on one. A `virtual` channel does not ask about
any of those, since it is designed to stay inside pycangui. Change the bitrate, FD or the adapter
and the connect question comes back, since getting those wrong is what the
question is for.

A few actions ask for themselves wherever they happen: switching
[workspace](workspaces.md) while a channel is connected, because it closes the
bus; writing to an ECU in a [UDS](uds.md) transfer; and enabling a drive from
the [CiA 402 plugin](https://github.com/davhodg/pycangui-cia402/blob/master/docs/cia402.md), which is the moment a motor can move.

Each carries a **Do not ask me this again on this machine** tick box.

*Tools > Reset > Re-enable all confirmations* brings the whole lot back.

## Recording and replay

**Record** and **Replay** sit together on the toolbar, and Record is in the
*File* menu too. Record writes every
connected channel to a log file -- `.blf` (Vector binary), `.asc` (Vector
ASCII), `.trc` (PEAK), `.log` (candump), `.csv` or `.db` (SQLite); the format
follows the file extension, and each frame is tagged with the channel it
arrived on. A recording is not tied to the channel you have selected, so
switching channel, or a channel dropping, leaves it running.

Error frames are recorded as each format allows, which is not the same in
all of them. `.blf`, `.csv` and `.db` keep what the adapter reported, from
which the type of error can be worked out again. `.asc` marks that there was
one, and no more. `.log` (candump) records every error frame the same way, so
its type is lost. `.trc` leaves them out altogether. To keep bus errors,
record to `.blf`.

**Disconnect** on the last connected channel while recording asks first, since
it sits beside Record and is easily pressed for it. *Disconnect and stop
recording* ends the file; *Disconnect, keep recording* leaves it running, and
it goes on in the same file once a channel is connected again -- at a new
bitrate, say; *Cancel*, the default, changes nothing. With another channel
still connected it is not asked, as the recording is still getting frames.

Replay plays a log back onto the selected channel with its original timing.
The arrow beside the button names the file loaded, greyed, at the top; then
*Choose file...*, *Recent files* with the loaded one ticked, and *Speed and
loop*, which holds the speed (0.1x to 20x) and *Loop*. There is no separate offline mode: replaying onto a
**virtual** channel feeds the trace, the decoders, the signal hub and the plot
without touching any hardware, which is how a recording is
examined with nothing attached -- and if nothing is connected when you press
Replay, pycangui offers to create that virtual channel for you. Replaying
onto a real bus is real traffic, so it asks first.
