"""The parameters of the cards opened on Glance, built from Home Assistant's data."""

from datetime import UTC, datetime, timedelta, timezone

from plasma_assist.core import cards
from plasma_assist.core.cards import Card

NOW = datetime(2026, 12, 9, 14, 25, tzinfo=UTC)
BERLIN = timezone(timedelta(hours=1))
STATE = {
    "entity_id": "weather.home",
    "state": "cloudy",
    "attributes": {"temperature": 4.26, "temperature_unit": "°C", "friendly_name": "Home"},
}


def hourly(start: int, count: int) -> list[dict]:
    return [
        {"datetime": f"2026-12-09T{hour:02d}:00:00+00:00", "condition": "rainy", "temperature": hour - 10}
        for hour in range(start, start + count)
    ]


def test_a_forecast_card_shows_the_current_conditions_and_the_next_hours():
    card = cards.weather(STATE, hourly(12, 10), NOW, BERLIN)
    assert (card.experience, card.presentation) == ("weather", "interactive")
    assert card.params["title"] == "Home"
    assert card.params["current"] == {"condition": "cloudy", "temperature": 4.3, "unit": "°C"}
    # From the current hour on (14:00 UTC), six of them, at the television's time of day.
    assert [hour["time"] for hour in card.params["hours"]] == [
        "15:00",
        "16:00",
        "17:00",
        "18:00",
        "19:00",
        "20:00",
    ]
    assert card.params["hours"][0] == {"time": "15:00", "condition": "rainy", "temperature": 4.0}


def test_a_forecast_card_skips_what_it_cannot_read():
    broken = [
        "14:00",
        {"datetime": "today", "condition": "sunny", "temperature": 3},
        {"datetime": "2026-12-09T15:00:00", "condition": "sunny", "temperature": 3},  # no zone
        {"datetime": 5, "condition": "sunny", "temperature": 3},
        {"datetime": "2026-12-09T15:00:00+00:00", "condition": " ", "temperature": 3},
        {"datetime": "2026-12-09T15:00:00+00:00", "condition": "sunny", "temperature": True},
        {"datetime": "2026-12-09T15:00:00+00:00", "condition": "sunny", "temperature": float("nan")},
        {"datetime": "2026-12-09T16:00:00+00:00", "condition": "sunny", "temperature": 2},
    ]
    card = cards.weather(STATE, broken, NOW, UTC)
    assert card.params["hours"] == [{"time": "16:00", "condition": "sunny", "temperature": 2.0}]
    assert cards.weather(STATE, None, NOW, UTC).params["hours"] == []
    untitled = {**STATE, "attributes": {"temperature": 4, "temperature_unit": "°F"}}
    assert "title" not in cards.weather(untitled, [], NOW, UTC).params


def test_no_forecast_card_without_the_current_conditions():
    assert cards.weather(None, [], NOW, UTC) is None
    assert cards.weather({"state": "cloudy"}, [], NOW, UTC) is None
    assert cards.weather({**STATE, "state": "unavailable"}, [], NOW, UTC) is None
    assert cards.weather({**STATE, "attributes": []}, [], NOW, UTC) is None
    no_unit = {**STATE, "attributes": {"temperature": 4}}
    assert cards.weather(no_unit, [], NOW, UTC) is None


def test_a_timer_card_counts_down_to_its_end():
    assert cards.timer(1_765_290_000.0, 300) == Card("timer", {"ends_at": 1_765_290_000, "duration": 300})
    # Over the application, never fullscreen.
    assert cards.timer(1_765_290_000.0, 300).presentation == "interactive"
    labelled = cards.timer(1_765_290_000, 300, "  pasta ")
    assert labelled.params["label"] == "pasta"
    assert "label" not in cards.timer(1_765_290_000, 300, "").params
    for duration in (0, 86401, 5.0, True, "300"):
        assert cards.timer(1_765_290_000, duration) is None
    assert cards.timer(float("inf"), 300) is None
