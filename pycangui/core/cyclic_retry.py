# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Cyclic messages that go on trying when the bus will not take them.

With no other node to acknowledge it a frame is never sent, and the adapter's
transmit queue fills. Each send then fails, and python-can ends the thread of
a cyclic message on its first failure, for good: the node comes back and the
message does not. Here it keeps trying at its period instead, and what is
failing is noted for the channel to say once.

Only where python-can keeps the time, in a thread. An adapter that keeps it
itself has its own answer.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import can

#: How long a message must have gone without failing to count as being sent
#: again, if its period is shorter.
QUIET_S = 2.0


@dataclass
class Failing:
    """One cyclic message whose sends have failed, until they work again."""

    task: object
    why: str
    last: float
    lost: int = 0

    def over(self, now: float) -> bool:
        """Stopped, or due again often enough since that it must have been sent."""
        period = getattr(self.task, "period", 0.0)
        return self.task.stopped or now - self.last > max(QUIET_S, 3 * period)


class CyclicRetry:
    """Keeps every cyclic message on one bus trying, whoever started it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()  # the sending threads write, the GUI reads
        self._failing: dict[int, Failing] = {}

    def attach(self, bus: can.BusABC) -> None:
        """Have every cyclic message started on ``bus`` keep trying.

        On the bus itself, so that those a protocol library starts (CANopen's
        SYNC) are covered as well as pycangui's own.
        """
        real = bus.send_periodic

        def send_periodic(
            msgs, period, duration=None, store_task=True, autostart=True, modifier_callback=None
        ):
            # Not started until it has its handler: the first send may fail.
            task = real(msgs, period, duration, store_task, False, modifier_callback)
            if isinstance(task, can.broadcastmanager.ThreadBasedCyclicSendTask):
                task.on_error = lambda exc: self._failed(task, exc)
            if autostart:
                try:
                    task.start()
                except Exception:
                    task.stop()  # out of the bus's list: it never ran
                    raise
            return task

        bus.send_periodic = send_periodic

    def _failed(self, task, exc: Exception) -> bool:
        """On the sending thread. True: try again at the next period."""
        with self._lock:
            entry = self._failing.setdefault(id(task), Failing(task, str(exc), 0.0))
            entry.last = time.monotonic()
            entry.lost += 1
        return True

    def check(self, now: float) -> tuple[list[Failing], list[Failing]]:
        """(still failing, no longer failing since the last check)."""
        with self._lock:
            over = {key: each for key, each in self._failing.items() if each.over(now)}
            for key in over:
                del self._failing[key]
            return list(self._failing.values()), list(over.values())
