"""Voice timers of the television, as Home Assistant's Bigscreen integration reports them.

Home Assistant starts a timer by voice only for a device that registered a timer handler; the
integration registers one for the television's device and offers the websocket command
`bigscreen_bridge/timers/subscribe` (ha-bigscreen-bridge, `timers.py`). Its events:

- `{"type": "timers", "device_id", "timers": [Timer, ...]}`: every timer of the device, sent first
  and again after the integration reloads;
- `{"type": "started" | "updated" | "cancelled" | "finished", "device_id", "timer": Timer}`.

`Timer` is `{"id", "name" (or null), "seconds_left", "total_seconds", "active", "ends_at" (UTC
seconds, null while paused), "language"}`. Here they are read and kept; nothing here does I/O.
"""

import math
import re
from dataclasses import dataclass

from . import cards
from .cards import Card

SNAPSHOT, STARTED, UPDATED, CANCELLED, FINISHED = "timers", "started", "updated", "cancelled", "finished"
CHANGES = (STARTED, UPDATED, CANCELLED, FINISHED)
# Home Assistant's device ids are 32 hex digits; anything this shape is taken, nothing else.
DEVICE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
MAX_ID = 128
MAX_TIMERS = 64


@dataclass(frozen=True)
class Timer:
    id: str
    name: str | None
    total_seconds: int
    # UTC seconds; None while paused or over.
    ends_at: float | None
    active: bool

    @property
    def running(self) -> bool:
        return self.active and self.ends_at is not None


@dataclass(frozen=True)
class TimerEvent:
    kind: str
    device_id: str | None
    timers: tuple[Timer, ...]


def _timer(value: object) -> Timer | None:
    if not isinstance(value, dict):
        return None
    timer_id, name, total = value.get("id"), value.get("name"), value.get("total_seconds")
    ends_at, active = value.get("ends_at"), value.get("active")
    if not isinstance(timer_id, str) or not 1 <= len(timer_id) <= MAX_ID:
        return None
    if type(total) is not int or total < 0 or type(active) is not bool:
        return None
    if ends_at is not None and (type(ends_at) not in (int, float) or not math.isfinite(ends_at)):
        return None
    return Timer(
        timer_id,
        name if isinstance(name, str) else None,
        total,
        float(ends_at) if ends_at is not None and active else None,
        active,
    )


def interpret(event: object) -> TimerEvent | None:
    """An event of the subscription, or None for one that is not understood."""
    if not isinstance(event, dict):
        return None
    kind = event.get("type")
    device_id = event.get("device_id")
    device_id = device_id if isinstance(device_id, str) and DEVICE_ID.match(device_id) else None
    if kind == SNAPSHOT:
        listed = event.get("timers")
        if not isinstance(listed, list):
            return None
        found = tuple(timer for timer in map(_timer, listed[:MAX_TIMERS]) if timer is not None)
        return TimerEvent(SNAPSHOT, device_id, found)
    if kind in CHANGES:
        timer = _timer(event.get("timer"))
        return TimerEvent(kind, device_id, (timer,)) if timer is not None else None
    return None


class Timers:
    """The television's timers, by id, as the last events left them."""

    def __init__(self) -> None:
        self._timers: dict[str, Timer] = {}

    def apply(self, event: TimerEvent) -> None:
        if event.kind == SNAPSHOT:
            self._timers = {timer.id: timer for timer in event.timers}
            return
        timer = event.timers[0]
        if event.kind in (CANCELLED, FINISHED):
            self._timers.pop(timer.id, None)
        elif timer.id in self._timers or len(self._timers) < MAX_TIMERS:
            self._timers[timer.id] = timer

    def running(self, timer_id: str) -> Timer | None:
        """The timer, if it is counting down."""
        timer = self._timers.get(timer_id)
        return timer if timer is not None and timer.running else None

    def __len__(self) -> int:
        return len(self._timers)


def card(timer: Timer | None) -> Card | None:
    """Glance's countdown of a running timer: `ends_at`, the duration it was set for (Glance takes
    at most a day) and its name."""
    if timer is None or timer.ends_at is None:
        return None
    return cards.timer(timer.ends_at, min(max(timer.total_seconds, 1), cards.MAX_DURATION), timer.name)
