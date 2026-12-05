# pycangui manual

## Basics

- [Your files](files.md) --- what pycangui keeps, where, and where the file dialogs open
- [Workspaces](workspaces.md) --- one folder per product or network; skip this if you only have one
- [Panes and layout](panes.md) --- docking, floating, pinning, more than one of a pane
- [Pausing and stopping](pause.md) --- holding back what pycangui sends by itself, as during a flash

## Panes

- [CAN Trace](trace.md) --- filtering and pausing without discarding anything
- [CAN Transmit](transmit.md) --- raw, DBC and CANopen RPDO messages, one-shot or cyclic
- [Databases, signals and the plot](signals.md) --- loading a DBC, watching signals, exporting CSV
- [Database](database.md) --- what is in a loaded DBC: messages, signals and where their bits are
- [Event Log](event-log.md) --- everything the tool says, and at what level
- [ASCII Log](ascii-log.md) --- reading messages from a single CAN-ID as text
- [CANopen](canopen.md) --- object dictionary, PDO configuration, EMCY, DCF, LSS
- [CANopen DCF compare](compare.md) --- two configurations side by side: files or nodes
- [UDS](uds.md) --- sessions, DIDs, DTCs, routines and firmware transfer over ISO-TP
- [J1939](j1939.md) --- address claims, DM1 faults, multi-packet messages
- [XCP / CCP](xcp.md) --- measurements and characteristics from an A2L, in either protocol
- [Custom panes](custom-panes.md) --- the objects a job needs, laid out as a form
- [Python Console](console.md) --- direct access to the underlying Python, or running a custom script 

## CAN bus

- [Adapters and systems](adapters.md) --- which interface each adapter is on each system, and what to install
- [CAN adapters and channels](channels.md) --- picking an adapter, bitrates and CAN FD, recording and replay
- [UDP multicast](udp-multicast.md) --- sharing frames with other programs, and how far they go
- [Virtual buses, simulated nodes and gateways](virtual.md) --- trying everything with no adapter plugged in, or testing a connected node

## Customise

- [Hooks](hooks.md) --- customisable Python functions to support any device
- [Plugins](plugins.md) --- code that adds a pane of its own, from the plugin lists or a file
- [CANopen firmware (CiA 302-3)](firmware.md) --- downloading a program to a CANopen node, from the CANopen pane
- [CANopen motor control (CiA 402)](https://github.com/davhodg/pycangui-cia402/blob/master/docs/cia402.md) --- a plugin from its own repository: driving a motor controller
- [Replaceable components](components.md) --- your own CAN interface, transport or engine for testing

## Also

- [About, licences and updates](about.md)
- [Changes](changelog.md) --- what each version added, changed and fixed
