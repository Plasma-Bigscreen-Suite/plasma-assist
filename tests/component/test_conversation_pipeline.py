"""What Home Assistant is asked, and what is done with its answers: the service, with its real
WebSocket client and card lookup, against the fake Home Assistant (tests/fake_ha.py)."""

import asyncio
import contextlib
import json

import pytest

from plasma_assist.adapters.cards import HomeAssistantCards
from plasma_assist.adapters.homeassistant import Client
from plasma_assist.core import credentials, events
from plasma_assist.core.session import ERROR_HOLD, reading_time
from plasma_assist.core.settings import Settings
from tests.fake_ha import TTS_BODY, Behaviour, FakeHomeAssistant
from tests.fakes import World
from tests.helpers import fast, until

TOKEN = "t" * 40
ANSWERED = ("responding", "executing")


@contextlib.asynccontextmanager
async def television(settings: Settings | None = None, **behaviour):
    """The fake Home Assistant, and a service connected to it."""
    fake = FakeHomeAssistant(Behaviour(token=TOKEN, vad_bytes=640, **behaviour))
    await fake.start()
    target = credentials.target(fake.url)
    client = Client(lambda: (target, TOKEN), sleep=fast, on_change=lambda: None)
    serving = asyncio.create_task(client.serve())
    w = World(settings, detector=False)
    w.service.ha = client
    w.service.cards = HomeAssistantCards(client)
    try:
        await until(lambda: client.connected)
        await w.start()
        yield fake, w
    finally:
        World.started.remove(w)
        await w.service.stop()
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)
        await fake.stop()


async def ask(w: World) -> None:
    """A turn from the button to the end of its run, its answer on screen."""
    assert (await w.execute("activate", source="remote"))["ok"]
    await until(lambda: w.state == "listening")
    await w.audio(b"\x01\x00" * 320)
    await until(lambda: w.state in ANSWERED and w.service._run is None)


async def finish(w: World) -> None:
    """The answer was spoken, and read."""
    await until(lambda: "speech" in w.order)
    w.player.finish()
    await w.clock.advance(20)
    assert w.state == "idle"
    w.order.clear()


async def test_run_names_the_selected_pipeline():
    async with television(Settings(pipeline="Kitchen")) as (fake, w):
        await ask(w)
        assert [run["pipeline"] for run in fake.received.runs] == ["01kitchen"]


async def test_run_without_a_pipeline_uses_the_preferred():
    """It names none, so Home Assistant takes the one it prefers at that time."""
    async with television() as (fake, w):
        await ask(w)
        (run,) = fake.received.runs
        assert "pipeline" not in run
        assert run["end_stage"] == "tts"


@pytest.mark.parametrize(
    ("pipeline", "refuse"),
    [("Garage", None), ("Kitchen", "pipeline-not-found")],
    ids=["not listed", "removed meanwhile"],
)
async def test_unknown_pipeline_is_an_error_turn_not_a_retry(pipeline, refuse):
    async with television(Settings(pipeline=pipeline), refuse=refuse) as (fake, w):
        asked = []
        run = w.service.ha.run

        async def counted(*args, **kwargs):
            asked.append(kwargs["pipeline"])
            return await run(*args, **kwargs)

        w.service.ha.run = counted
        assert (await w.execute("activate", source="remote"))["ok"]
        await until(lambda: w.state == "error")
        assert w.publisher.responses == [events.message_for("pipeline-not-found")]
        await w.clock.advance(ERROR_HOLD + 60)
        assert w.state == "idle" and w.service.session.last_outcome == "error"
        assert asked == [pipeline]  # not again, and not with the preferred one instead
        assert fake.received.runs == [] and w.service.session.turns == 1


async def test_second_run_carries_the_conversation_id():
    async with television() as (fake, w):
        await ask(w)
        await finish(w)
        await ask(w)
        first, second = fake.received.runs
        assert "conversation_id" not in first
        assert second["conversation_id"] == f"01conversation{fake.received.run_ids[0]}"


async def test_tts_disabled_requests_intent_end_stage():
    async with television(Settings(tts=False)) as (fake, w):
        await ask(w)
        (run,) = fake.received.runs
        assert (run["start_stage"], run["end_stage"]) == ("stt", "intent")
        await w.clock.advance(20)
        assert w.state == "idle" and w.publisher.responses == ["Turned on the lights"]
        assert fake.received.tts_fetches == 0 and w.player.played == []


async def test_answer_whose_speech_failed_stays_as_text():
    async with television(late_error="tts-failed") as (fake, w):
        await ask(w)
        assert w.publisher.responses == ["Turned on the lights"]
        assert fake.received.tts_fetches == 0 and w.player.played == []
        reading = reading_time("Turned on the lights")
        await w.clock.advance(reading - 0.1)
        assert w.state in ANSWERED
        await w.clock.advance(0.2)
        assert w.state == "idle" and w.service.session.last_outcome == "done"
        # The conversation goes on as after any other answer.
        await ask(w)
        assert fake.received.runs[1]["conversation_id"] == f"01conversation{fake.received.run_ids[0]}"


@pytest.mark.parametrize(
    ("failure", "responses"),
    [
        ({"error": "tts-not-supported"}, []),
        ({"late_error": "tts-failed", "answer": ""}, [""]),
        ({"late_error": "intent-failed"}, ["Turned on the lights"]),
    ],
    ids=["speech, before the answer", "speech, without an answer", "something else, after the answer"],
)
async def test_any_other_failure_is_an_error_turn(failure, responses):
    async with television(**failure) as (_, w):
        assert (await w.execute("activate", source="remote"))["ok"]
        await until(lambda: w.state in ("listening", "error"))
        if w.state == "listening":
            await w.audio(b"\x01\x00" * 320)
        await until(lambda: w.state == "error")
        assert w.publisher.responses == [*responses, events.DEFAULT_MESSAGE]
        await w.clock.advance(ERROR_HOLD)
        assert w.state == "idle" and w.service.session.last_outcome == "error"


async def test_tool_results_in_events_are_ignored():
    """What the agent's tools returned, or an answer that reads like a request for Glance, is not
    acted on: the text is shown and spoken as it is."""
    card = {"experience": "weather", "params": {"entity_id": "weather.home"}, "presentation": "fullscreen"}
    text = json.dumps({"command": "open", **card})
    extra = {"tool_results": [{"tool_name": "show_card", "tool_result": card}], "card": card, "glance": card}
    async with television(answer=text, action=False, intent_extra=extra) as (fake, w):
        await ask(w)
        await until(lambda: "speech" in w.order)
        assert w.publisher.responses == [text]
        assert w.player.played == [TTS_BODY]
        state = w.service.get_state()
        assert state["expandable"] is None and state["expanded"] is None
        await finish(w)
        assert w.glance.opened == [] and w.glance.dismissed == []
        assert fake.received.commands == []  # no data was asked for a card either
