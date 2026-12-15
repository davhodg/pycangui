# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A PCAN that has nothing to read is waited for, whatever state its bus is in.

PCAN's read answers with a status: a frame, an empty queue, or the state of a
bus in trouble, alone or along with the empty queue. python-can waits for the
next frame only on exactly "empty". On any other it returns or raises at once
and is called again, and while the bus stays as it is -- one node left alone
and sending, which nobody acknowledges -- that is tens of thousands of reads a
second, and a whole processor core. So it is with an adapter that has been
unplugged, where every read fails.

Nothing is lost by leaving the bus's state out of it: that is read from the
adapter on its own (``core.bus_health``).

For the same reason the adapter's status messages are passed over. PCAN puts
one in the queue when the bus's state changes, with identifier 1 and the status
in the first four bytes, and python-can, which does not look for them, would
hand it on as a frame from a node with identifier 0x001 that is not there.
"""

from __future__ import annotations

import time

from pycangui.core import bus_health

QUEUE_EMPTY = 0x00020  # PCAN_ERROR_QRCVEMPTY
ILLDATA = 0x20000  # a frame that was no good: the next is there to be read
STATUS_MESSAGE = 0x80  # PCAN_MESSAGE_STATUS, in a message's MSGTYPE
#: The pause before a read that follows two failures in a row, in seconds.
FAILING_WAIT_S = 0.01
BUS_STATE = (
    bus_health.PCAN_ERROR_BUSLIGHT
    | bus_health.PCAN_ERROR_BUSHEAVY
    | bus_health.PCAN_ERROR_BUSOFF
    | bus_health.PCAN_ERROR_BUSPASSIVE
)


def wait_when_empty(bus) -> None:
    """Have ``bus``, a python-can PcanBus just opened, wait for its next frame
    where its driver says there is none and how the bus is."""
    api = getattr(bus, "m_objPCANBasic", None)  # None: not the PCAN python-can has now
    for name in ("Read", "ReadFD"):
        if (real := getattr(api, name, None)) is not None:
            setattr(api, name, _told_empty(real))


def _only_state(code: int) -> bool:
    return bool(code & BUS_STATE) and not code & ~(BUS_STATE | QUEUE_EMPTY)


def _is_status(answer) -> bool:
    return len(answer) > 1 and bool(getattr(answer[1], "MSGTYPE", 0) & STATUS_MESSAGE)


def _told_empty(real):
    failures = 0

    def read(channel):
        nonlocal failures
        if failures > 1:
            time.sleep(FAILING_WAIT_S)
        answer = real(channel)
        while answer[0] == 0 and _is_status(answer):
            answer = real(channel)  # the adapter's, not the bus's: the next, if any
        if _only_state(answer[0]) and not answer[0] & QUEUE_EMPTY:
            answer = real(channel)  # the state on its own: a frame may be behind it
        if _only_state(answer[0]):
            answer = (QUEUE_EMPTY, *answer[1:])
        failures = 0 if answer[0] in (0, QUEUE_EMPTY, ILLDATA) else failures + 1
        return answer

    return read
