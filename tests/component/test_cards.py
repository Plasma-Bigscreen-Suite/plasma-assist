"""The data of the cards, fetched from the fake Home Assistant on the client's own connection."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone

import pytest

from plasma_assist.adapters import cards as adapter
from plasma_assist.adapters.cards import HomeAssistantCards
from plasma_assist.core import events
from plasma_assist.core.cards import Card
from tests.component.test_homeassistant import TOKEN, client_for
from tests.fake_ha import Behaviour, FakeHomeAssistant
from tests.helpers import until

NOW = datetime(2026, 12, 9, 14, 25, tzinfo=UTC)
STATE = {
    "entity_id": "weather.home",
    "state": "cloudy",
    "attributes": {"temperature": 4, "temperature_unit": "°C", "friendly_name": "Home"},
}
HOURLY = [
    {"datetime": f"2026-12-09T{hour}:00:00+00:00", "condition": "rainy", "temperature": 3}
    for hour in range(14, 18)
]


def answer(*targets: str) -> events.IntentDone:
    return events.IntentDone("It is 4 °C and cloudy.", False, "c1", False, targets)


@pytest.fixture
async def fake():
    server = FakeHomeAssistant(
        Behaviour(
            token=TOKEN, states=[{"entity_id": "light.x"}, "odd", STATE], forecasts={"weather.home": HOURLY}
        )
    )
    await server.start()
    yield server
    await server.stop()


@pytest.fixture
async def connected(fake):
    client = client_for(fake.url)
    task = asyncio.create_task(client.serve())
    await until(lambda: client.connected)
    yield client
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_a_weather_answer_gets_its_forecast(fake, connected):
    source = HomeAssistantCards(connected, now=lambda: NOW, zone=lambda: timezone(timedelta(hours=1)))
    card = await source.card_for(answer("light.kitchen", "weather.home"))
    assert card == Card(
        "weather",
        {
            "current": {"condition": "cloudy", "temperature": 4.0, "unit": "°C"},
            "hours": [
                {"time": f"{hour}:00", "condition": "rainy", "temperature": 3.0} for hour in range(15, 19)
            ],
            "title": "Home",
        },
    )
    get_states, forecast = fake.received.commands
    assert get_states == {"type": "get_states"}
    assert forecast == {
        "type": "call_service",
        "domain": "weather",
        "service": "get_forecasts",
        "service_data": {"type": "hourly"},
        "target": {"entity_id": "weather.home"},
        "return_response": True,
    }


async def test_without_an_hourly_forecast_the_current_conditions_alone(fake, connected):
    fake.behaviour.forecasts = {}
    card = await HomeAssistantCards(connected).card_for(answer("weather.home"))
    assert card.params["hours"] == [] and card.params["current"]["condition"] == "cloudy"


async def test_no_card_for_other_answers_or_without_data(fake, connected):
    source = HomeAssistantCards(connected)
    assert await source.card_for(answer()) is None
    assert await source.card_for(answer("light.kitchen")) is None
    assert fake.received.commands == []
    # An entity Home Assistant does not list, or a list that is not one.
    assert await source.card_for(answer("weather.away")) is None
    fake.behaviour.states = {"weather.home": STATE}
    assert await source.card_for(answer("weather.home")) is None


async def test_no_card_without_a_connection():
    source = HomeAssistantCards(client_for("http://127.0.0.1:9"))
    assert await source.card_for(answer("weather.home")) is None


def test_the_time_of_day_is_the_televisions():
    assert adapter._local_zone().utcoffset(datetime.now()) == datetime.now().astimezone().utcoffset()
