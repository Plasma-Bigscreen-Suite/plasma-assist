"""Cards: an answer shown in full on Glance, when the content gains from it.

The compact panel of the overlay holds the question and a short answer. Some answers say more as
a card: a forecast, a timer counting down, a video. Those are Glance experiences that the
assistant opens with Glance's `open` (contracts.md, section 2); it never draws them itself. A card
opens `interactive`: centred over what plays, which stays visible around it, and with the
keyboard, so Back closes it on Glance. Here the parameters of each are built and checked, from
data the adapters fetched; nothing here does I/O.

Experiences and their parameters, as Glance defines them:

- `weather`: `title` optional; `current` `{"condition", "temperature", "unit"}`; `hours`, 0 to 8 of
  `{"time": "HH:MM", "condition", "temperature"}`.
- `timer`: `ends_at` (UTC seconds), `duration` (whole seconds, 1..86400), `label` optional.
- `video`: `url` (on Glance's trusted list), `title` optional.
"""

import math
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import Any

WEATHER, TIMER, VIDEO = "weather", "timer", "video"
# How Glance presents a card: over the application, never fullscreen (all three take it).
INTERACTIVE = "interactive"
# How many hours of the forecast a card shows (Glance takes up to 8).
HOURS = 6
MAX_DURATION = 86400
MAX_TITLE = 200
MAX_CONDITION = 64
MAX_UNIT = 16


@dataclass(frozen=True)
class Card:
    """A Glance experience, its parameters and how Glance presents it."""

    experience: str
    params: dict[str, Any] = field(default_factory=dict)
    presentation: str = INTERACTIVE


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:limit] if value else None


def _number(value: object) -> float | None:
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return round(float(value), 1)


def _when(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


def weather(state: object, forecast: object, now: datetime, zone: tzinfo) -> Card | None:
    """The forecast card from a weather entity's state (`{"state": condition, "attributes":
    {"temperature", "temperature_unit", "friendly_name"}}`, as Home Assistant reports a state) and
    its hourly forecast (`weather.get_forecasts`: a list of `{"datetime", "condition",
    "temperature"}`). The hours shown are the next HOURS from the current hour on, at the time of
    day in `zone`. None when the current conditions are not known."""
    if not isinstance(state, dict):
        return None
    attributes = state.get("attributes") if isinstance(state.get("attributes"), dict) else {}
    condition = _text(state.get("state"), MAX_CONDITION)
    temperature = _number(attributes.get("temperature"))
    unit = _text(attributes.get("temperature_unit"), MAX_UNIT)
    if condition is None or condition in ("unavailable", "unknown") or temperature is None or unit is None:
        return None
    hours: list[dict[str, Any]] = []
    hour = now.replace(minute=0, second=0, microsecond=0)
    for item in forecast if isinstance(forecast, list) else []:
        item = item if isinstance(item, dict) else {}
        when = _when(item.get("datetime"))
        item_condition = _text(item.get("condition"), MAX_CONDITION)
        item_temperature = _number(item.get("temperature"))
        if when is None or when < hour or item_condition is None or item_temperature is None:
            continue
        local = when.astimezone(zone)
        hours.append({"time": f"{local:%H:%M}", "condition": item_condition, "temperature": item_temperature})
        if len(hours) == HOURS:
            break
    params: dict[str, Any] = {
        "current": {"condition": condition, "temperature": temperature, "unit": unit},
        "hours": hours,
    }
    title = _text(attributes.get("friendly_name"), MAX_TITLE)
    if title is not None:
        params["title"] = title
    return Card(WEATHER, params)


def timer(ends_at: float, duration: object, label: object = None) -> Card | None:
    """The countdown card of a timer that ends at `ends_at` (UTC seconds) and was set for
    `duration` seconds. None for a duration Glance does not take."""
    if type(duration) is not int or not 1 <= duration <= MAX_DURATION or not math.isfinite(ends_at):
        return None
    params: dict[str, Any] = {"ends_at": int(ends_at), "duration": duration}
    name = _text(label, MAX_TITLE)
    if name is not None:
        params["label"] = name
    return Card(TIMER, params)
