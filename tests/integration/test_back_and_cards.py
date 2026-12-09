"""Back and cards with the real service program, the fake Home Assistant program (a scripted
evening of questions), and a fake Glance on the private session bus, driven as the remote drives
it: Execute requests over the bus."""

import asyncio

from tests.fake_glance import FakeGlance
from tests.integration.conftest import AUDIO, alive
from tests.integration.test_push_to_talk import Remote

WEATHER = "It is 4 °C and cloudy."
STATES = [
    {
        "entity_id": "weather.home",
        "state": "cloudy",
        "attributes": {"temperature": 4, "temperature_unit": "°C", "friendly_name": "Home"},
    }
]
FORECAST = {
    "weather.home": [
        {"datetime": f"2099-01-01T{hour:02d}:00:00+00:00", "condition": "rainy", "temperature": 3}
        for hour in range(10)
    ]
}
SCRIPT = [
    {"transcript": "what is the weather", "answer": WEATHER, "action": False, "targets": ["weather.home"]},
    {"transcript": "set a timer", "answer": "How long?", "action": False, "continue_conversation": True},
    {"transcript": "five minutes", "answer": "Timer set for five minutes.", "action": True},
]


async def test_an_evening_of_questions_back_and_cards(harness):
    url = await harness.home_assistant(vad_bytes=16000, script=SCRIPT, states=STATES, forecasts=FORECAST)
    harness.credentials(url)
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    harness.env["STUB_PLAY_SECONDS"] = "6"  # long enough to interrupt
    glance = await FakeGlance().start()
    await harness.start()
    remote = await Remote.connect()
    try:
        assert (await remote.execute("back"))["result"] == {"action": "none"}
        # The weather: answered, spoken, and its forecast can be opened on Glance.
        assert (await remote.execute("toggle", source="remote"))["result"] == {"action": "activate"}
        state = await harness.until(lambda state: state["expandable"] == "weather", what="the forecast card")
        assert state["presented"] is True
        await harness.until(lambda state: len(harness.stubs("pw-play")) == 1, what="the spoken answer")
        # A Glance from before `presentation` refuses the card: the refusal is passed on and the
        # answer stays readable.
        glance.legacy = True
        assert (await remote.execute("expand"))["error"]["code"] == "invalid_request"
        state = await harness.state()
        assert (state["presented"], state["expanded"], state["expandable"]) == (True, None, "weather")
        glance.legacy = False
        assert (await remote.execute("expand"))["result"] == {"experience": "weather"}
        opened = glance.requests[-2]  # open, then get_state to see that it shows
        assert (opened["command"], opened["experience"], opened["presentation"]) == (
            "open",
            "weather",
            "interactive",
        )
        assert opened["params"]["current"] == {"condition": "cloudy", "temperature": 4.0, "unit": "°C"}
        assert len(opened["params"]["hours"]) == 6 and opened["params"]["title"] == "Home"
        state = await harness.state()
        assert (state["expanded"], state["expandable"]) == ("weather", None)
        # Glance's own Back (it has the keyboard) closes the card: the compact answer comes back.
        glance.back()
        state = await harness.until(lambda state: state["expanded"] is None, what="the compact answer")
        assert (state["presented"], state["expandable"], state["state"]) == (True, "weather", "responding")
        # Opened again, and Back sent by the remote closes it once more.
        assert (await remote.execute("expand"))["ok"]
        card = glance.active["overlay_id"]
        assert (await remote.execute("back"))["result"] == {"action": "collapsed"}
        assert glance.requests[-1] == {**glance.requests[-1], "command": "dismiss", "overlay_id": card}
        state = await harness.state()
        assert (state["presented"], state["expanded"], state["state"]) == (True, None, "responding")
        # Nothing was asked again.
        assert len(harness.fake()["runs"]) == 1
        # One press interrupts the answer being spoken and listens for a new request.
        assert (await remote.execute("toggle", source="remote"))["result"] == {"action": "restart"}
        # "Set a timer": Home Assistant asks how long; the follow-up turn opens by itself once the
        # question has been spoken, and hears "five minutes".
        await harness.until(
            lambda state: len(harness.fake()["runs"]) == 3, what="the follow-up turn", limit=40
        )
        state = await harness.until(
            lambda state: len(harness.stubs("pw-play")) == 3 and state["state"] == "executing",
            what="the timer, spoken",
        )
        assert state["expandable"] is None
        runs = harness.fake()["runs"]
        assert runs[2]["conversation_id"] == f"01conversation{runs[1]['id']}"
        # Home Assistant gives no data of the timer (see the README, "Cards"): nothing to expand.
        assert (await remote.execute("expand"))["error"]["code"] == "not_found"
        assert (await remote.execute("back"))["result"] == {"action": "dismissed"}
        state = await harness.state()
        assert (state["state"], state["presented"], state["conversation"]) == ("idle", False, False)
        assert (await remote.execute("back"))["result"] == {"action": "none"}
    finally:
        remote.close()
        glance.stop()
    # The microphone is closed, and no cancelled answer comes back.
    for record in harness.stubs("pw-record"):
        assert not alive(record["pid"])
    plays = len(harness.stubs("pw-play"))
    await asyncio.sleep(1.5)
    assert len(harness.stubs("pw-play")) == plays == 3
    assert len(harness.fake()["runs"]) == 3
    # Only the forecast was asked for: nothing touched a timer.
    commands = harness.fake()["commands"]
    assert {command["type"] for command in commands} == {"get_states", "call_service"}
    assert {command.get("service") for command in commands} == {None, "get_forecasts"}
    assert await harness.stop() == 0


async def test_without_glance_the_answer_stays_compact(harness):
    url = await harness.home_assistant(vad_bytes=16000, script=SCRIPT[:1], states=STATES, forecasts=FORECAST)
    harness.credentials(url)
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    await harness.start()
    remote = await Remote.connect()
    try:
        await remote.execute("toggle", source="remote")
        await harness.until(lambda state: state["state"] == "responding", what="the answer")
        await asyncio.sleep(0.5)
        assert (await harness.state())["expandable"] is None
        assert (await remote.execute("expand"))["error"]["code"] == "not_found"
        assert (await remote.execute("back"))["result"] == {"action": "dismissed"}
    finally:
        remote.close()
    assert await harness.stop() == 0
