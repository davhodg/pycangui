# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Which kind of error an error frame reports, as each adapter says it."""

import can
import pytest

from pycangui.core import bus_error as kinds
from pycangui.core.bus import _Collector
from pycangui.core.bus_error import error_type


@pytest.mark.parametrize(
    ("interface", "can_id", "data", "expected"),
    [
        # PCAN: type in the id, direction, where, and the two counters.
        ("pcan", 1, "00 0A 00 08", kinds.BIT),
        ("pcan", 2, "01 1A 08 00", kinds.FORM),
        ("pcan", 4, "01 0A 08 00", kinds.STUFF),
        ("pcan", 8, "00 19 00 80", kinds.NO_ACK),
        ("pcan", 8, "01 08 08 00", kinds.CRC),
        ("pcan", 8, "01 11 08 00", kinds.OTHER),
        ("pcan", 0, "00 00 00 00", kinds.COUNTERS),
        # Linux, and candleLight's firmware: flags, detail in the data.
        ("socketcan", 0x020, "00 00 00 00 00 00 00 00", kinds.NO_ACK),
        ("socketcan", 0x088, "00 00 00 19 00 00 00 00", kinds.NO_ACK),
        ("gs_usb", 0x088, "00 00 04 00 00 00 00 00", kinds.STUFF),
        ("socketcan", 0x088, "00 00 02 00 00 00 00 00", kinds.FORM),
        ("socketcan", 0x088, "00 00 10 00 00 00 00 00", kinds.BIT),
        ("socketcan", 0x088, "00 00 00 08 00 00 00 00", kinds.CRC),
        ("ixxat", 0, "03", kinds.NO_ACK),
        ("ixxat", 0, "06", kinds.CRC),
        ("cansub", 1, "", kinds.NO_ACK),
        # Not said, or not enough of it: no guess.
        ("ixxat", 0, "", ""),
        ("pcan", 8, "", kinds.OTHER),
        ("socketcan", 0x008, "", ""),
        ("kvaser", 1, "00 00 00 00", ""),
        ("virtual", 0x20, "", ""),
    ],
)
def test_each_adapter_is_read_its_own_way(interface, can_id, data, expected):
    assert error_type(interface, can_id, bytes.fromhex(data)) == expected


def test_a_channel_s_frames_carry_it_and_its_errors_are_taken_with_their_kinds():
    collector = _Collector("CAN 1", 0.0, "pcan")
    lone = can.Message(is_error_frame=True, arbitration_id=8, data=bytes([0, 0x19, 0, 128]))
    ordinary = can.Message(arbitration_id=8, data=bytes([0, 0x19, 0, 128]))
    for message in (lone, ordinary, lone):
        collector.on_message_received(message)

    assert [f.error_type for f in collector.drain()] == [kinds.NO_ACK, "", kinds.NO_ACK]
    assert collector.take_errors() == (2, [kinds.NO_ACK])
    assert collector.take_errors() == (0, []), "taken once"
