# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""What kind of error an error frame reports.

python-can marks a message as an error frame and leaves its identifier and
data as the adapter gave them, so each adapter is read its own way:

* **socketcan**, and **gs_usb**, whose firmware sends the same: flags in the
  identifier, with the detail in the data (linux/can/error.h).
* **PCAN**: the error code capture register of an SJA1000, its type in the
  identifier and where in the frame it was in the second data byte (PCAN-Basic,
  *Error Frames*).
* **IXXAT**: a code in the first data byte. Only its FD adapters, as python-can
  logs the others' errors rather than passing them on.
* **CANsub**: a code in the identifier.

Kvaser, Vector and the rest say that there was an error and not which.

Pure functions, so every mapping can be tested without an adapter.
"""

from __future__ import annotations

NO_ACK = "no acknowledge"
BIT = "bit"
FORM = "form"
STUFF = "stuff"
CRC = "CRC"
OTHER = "other"
#: PCAN's frame that only carries the error counters, which is not an error.
COUNTERS = "counters only"

# Where in a frame, as the SJA1000 numbers it and Linux after it.
AT_CRC = (0x08, 0x18)  # the CRC sequence and its delimiter
AT_ACK = 0x19  # the acknowledge slot

# linux/can/error.h: the identifier's flags
TX_TIMEOUT = 0x001
LOST_ARBITRATION = 0x002
CONTROLLER = 0x004  # detail in data[1]
PROTOCOL = 0x008  # detail in data[2], where in data[3]
TRANSCEIVER = 0x010
ACK = 0x020
BUS_OFF = 0x040
RESTARTED = 0x100

#: data[1], worst first: a frame may carry the warning and the passive flag.
CONTROLLER_DETAIL = (
    (0x30, "error passive"),
    (0x0C, "error warning"),
    (0x03, "buffer overflow"),
    (0x40, "error active"),
)
PROTOCOL_DETAIL = ((0x04, STUFF), (0x02, FORM), (0x19, BIT), (0x20, "overload"))

PCAN_TYPES = {0: COUNTERS, 1: BIT, 2: FORM, 4: STUFF}
IXXAT_TYPES = {1: STUFF, 2: FORM, 3: NO_ACK, 4: BIT, 6: CRC, 7: OTHER}
CANSUB_TYPES = {0: BIT, 1: NO_ACK, 2: FORM, 3: STUFF, 4: CRC, 0xFF: OTHER}


def _byte(data: bytes, at: int) -> int:
    return data[at] if len(data) > at else 0


def _socketcan(can_id: int, data: bytes) -> str:
    where = _byte(data, 3)
    found = []
    if can_id & BUS_OFF:
        found.append("bus off")
    if can_id & ACK or (can_id & PROTOCOL and where == AT_ACK):
        found.append(NO_ACK)
    if can_id & PROTOCOL:
        detail = _byte(data, 2)
        kinds = [name for flag, name in PROTOCOL_DETAIL if detail & flag]
        if not kinds and where in AT_CRC:
            kinds = [CRC]
        found += kinds
    if can_id & CONTROLLER:
        detail = _byte(data, 1)
        found += [name for flag, name in CONTROLLER_DETAIL if detail & flag][:1]
    if can_id & LOST_ARBITRATION:
        found.append("arbitration lost")
    if can_id & TRANSCEIVER:
        found.append("transceiver")
    if can_id & TX_TIMEOUT:
        found.append("transmit timeout")
    if can_id & RESTARTED:
        found.append("controller restarted")
    return ", ".join(found)


def _pcan(can_id: int, data: bytes) -> str:
    if (known := PCAN_TYPES.get(can_id)) is not None:
        return known
    if can_id != 8:
        return ""
    where = _byte(data, 1)
    if where == AT_ACK:
        return NO_ACK
    return CRC if where in AT_CRC else OTHER


def error_type(interface: str, can_id: int, data: bytes) -> str:
    """The kind of error, or "" where the adapter does not say."""
    if interface in ("socketcan", "gs_usb"):
        return _socketcan(can_id, data)
    if interface == "pcan":
        return _pcan(can_id, data)
    if interface == "ixxat":
        return IXXAT_TYPES.get(data[0], "") if data else ""
    if interface == "cansub":
        return CANSUB_TYPES.get(can_id, "")
    return ""
