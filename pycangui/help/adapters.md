[&larr; Contents](manual.md)

# Adapters and systems

pycangui reaches an adapter through [python-can](https://github.com/hardbyte/python-can),
which has one *interface* for each kind of adapter: pick it in the toolbar, then the port (see
[CAN adapters and channels](channels.md)). The table says which interface to pick for an
adapter on each system, and what to install besides pycangui. The Python packages these
interfaces need come with pycangui, both from pip and with the Windows installer. The exceptions
are under the table.

If you find an adapter that works where the table says it does not, or the other way round,
please [open an issue](https://github.com/davhodg/pycangui/issues) so it can be corrected.

| Adapter | Windows | Linux | macOS | What to install |
|---|---|---|---|---|
| 8devices USB2CAN | `usb2can` | `socketcan` | -- | Windows: 8devices' driver. Linux: nothing, the kernel drives it |
| CANalyst-II | `canalystii` | `canalystii` | `canalystii` | Windows: a WinUSB driver for the device |
| candleLight and other gs_usb devices (CANable 2, InnoMaker USB2CAN, ...) | `gs_usb` or `candle` | `socketcan` | `gs_usb` or `candle` | Nothing: Windows takes it as a WinUSB device, and on Linux the kernel drives it |
| CANtact | `cantact` | `cantact` | -- | Not included: see below |
| CSS Electronics CANsub | `cansub` | `cansub` | `cansub` | Nothing |
| ETAS | `etas` | -- | -- | ETAS's ECU and bus interfaces package (BOA) |
| Intrepid neoVI and ValueCAN | `neovi` | `neovi` | `neovi` | Intrepid's driver |
| isCAN | `iscan` | -- | -- | Thorsis's driver |
| Ixxat | `ixxat` | `socketcan` | -- | HMS's driver: VCI on Windows, its SocketCAN driver on Linux |
| Kvaser | `kvaser` | `kvaser` or `socketcan` | -- | Windows: Kvaser's driver. Linux: Kvaser's linuxcan for `kvaser`; nothing for `socketcan` |
| Neousys | `neousys` | `neousys` | -- | Neousys's WDT_DIO library |
| NI-CAN | `nican` | -- | -- | NI-CAN |
| NI-XNET | `nixnet` | -- | -- | NI-XNET |
| PEAK PCAN | `pcan` | `pcan` or `socketcan` | `pcan` | Windows: PEAK's driver. Linux: PEAK's driver and PCAN-Basic for `pcan`; nothing for `socketcan`. macOS: the PCBUSB library from MacCAN |
| SYS TEC USB-CANmodul | `systec` | -- | -- | SYS TEC's driver |
| Vector | `vector` | -- | -- | Vector's driver and XL Driver Library |
| SLCAN serial adapters (CANable with slcan firmware, Lawicel) | `slcan` | `slcan` | `slcan` | Nothing, unless the system lacks a driver for its serial port |
| Robotell, Seeed Studio and other serial adapters | `robotell`, `seeedstudio`, `serial` | the same | the same | As SLCAN |
| SocketCAN on another machine | `socketcand` | `socketcand` | `socketcand` | socketcand, on the machine with the adapter |

A `socketcan` adapter has to be brought up before pycangui can open it, at the bitrate it is to
run at: `sudo ip link set can0 up type can bitrate 500000`.

## Not everywhere

- **CANtact**: its package is published only for Python 3.12 and older, on Windows and Linux
  x86-64, so it is not included. With pycangui installed by pip on such a system,
  `pip install cantact` adds it. The Windows installer runs its own Python 3.14, so CANtact
  cannot be used with it.
- **candle** needs Python 3.14 or older. On Python 3.15, use `gs_usb` for the same adapters.
- **gs_usb and candle on Linux** are not included, as the kernel drives these adapters as
  `socketcan`. `pip install gs-usb` adds the first, for an adapter the kernel does not take.
- **Windows ARM**: the packages for neoVI (`neovi`), and the libusb that `gs_usb` and
  `canalystii` use, are not published for it.

## Without an adapter

`virtual` buses join pycangui to itself, and `udp_multicast` joins it to other programs, on
this computer or the network. Both work on every system: see
[Virtual buses, simulated nodes and gateways](virtual.md) and [UDP multicast](udp-multicast.md).
On Linux, `socketcan_vcan` is a SocketCAN `vcan` that keeps the times frames were sent with,
which comes with the CANsub's interface (see [CAN adapters and channels](channels.md)).
