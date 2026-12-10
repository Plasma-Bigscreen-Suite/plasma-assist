"""The data of the cards, from Home Assistant, on the connection the assistant already has.

`intent-end` names the entities an answer is about and nothing more (Home Assistant's
`IntentResponse.as_dict`: `data.success` is a list of targets, `speech_slots` only for the
intents that set them). So for a weather answer the forecast is asked for separately: the entity's
current conditions with `get_states`, and the next hours with the service `weather.get_forecasts`
(`type: hourly`, `return_response: true`) through `call_service`. An entity without an hourly
forecast still gets a card with its current conditions.

Timers have no source here yet: Home Assistant starts a timer only for a device that registered a
timer handler or has a `timer_list` entity, and the television is neither (see the README,
"Cards"). Videos have none either: no Home Assistant answer carries one.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, tzinfo
from typing import Any

from ..core import cards, events
from ..core.cards import Card
from .homeassistant import Client, HomeAssistantError

log = logging.getLogger(__name__)


def _local_zone() -> tzinfo:
    zone = datetime.now().astimezone().tzinfo
    assert zone is not None  # astimezone() always gives an aware time
    return zone


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


class HomeAssistantCards:
    def __init__(
        self,
        ha: Client,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        zone: Callable[[], tzinfo] = _local_zone,
    ) -> None:
        self.ha = ha
        self._now = now
        self._zone = zone

    async def card_for(self, answer: events.IntentDone) -> Card | None:
        weather = next((target for target in answer.targets if target.startswith("weather.")), None)
        if weather is None:
            return None
        try:
            states = await self.ha.command({"type": "get_states"})
        except HomeAssistantError as error:
            log.info("the weather card has no data: %s", error.code)
            return None
        found = (
            [item for item in states if _dict(item).get("entity_id") == weather]
            if isinstance(states, list)
            else []
        )
        if not found:
            return None
        try:
            result = await self.ha.command(
                {
                    "type": "call_service",
                    "domain": "weather",
                    "service": "get_forecasts",
                    "service_data": {"type": "hourly"},
                    "target": {"entity_id": weather},
                    "return_response": True,
                }
            )
        except HomeAssistantError as error:
            # No hourly forecast (or none at all): the current conditions alone.
            log.info("no hourly forecast for the weather card: %s", error.code)
            result = None
        forecast = _dict(_dict(_dict(result).get("response")).get(weather)).get("forecast")
        return cards.weather(found[0], forecast, self._now(), self._zone())
