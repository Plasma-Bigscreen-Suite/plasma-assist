"""The service with fakes: Back takes away one thing per press, and an answer's card opens on Glance
and closes again to the same compact answer."""

import asyncio

from plasma_assist.core.cards import Card
from plasma_assist.core.session import reading_time
from plasma_assist.core.settings import Settings
from tests.fakes import World, settle

STARTED = {"conversation_id": "c1", "runner_data": {"stt_binary_handler_id": 1}}
WEATHER = Card("weather", {"current": {"condition": "cloudy", "temperature": 4.0, "unit": "°C"}, "hours": []})
TIMER = Card("timer", {"ends_at": 1_765_290_300, "duration": 300})
FORECAST = "It is 4 °C and cloudy."


def intent(text: str, question: bool = False, targets: tuple[str, ...] = ()) -> dict:
    success = [{"type": "entity", "name": name, "id": name} for name in targets]
    return {
        "intent_output": {
            "response": {
                "speech": {"plain": {"speech": text}},
                "response_type": "query_answer",
                "data": {"success": success, "failed": []},
            },
            "conversation_id": "c1",
            "continue_conversation": question,
        }
    }


async def world(settings: Settings | None = None) -> World:
    w = World(settings or Settings(follow_up="auto"), detector=False)
    w.cards.cards = {FORECAST: WEATHER, "Timer set for five minutes.": TIMER}
    await w.start()
    return w


async def turn(w: World, heard: str, answer: str, *, question: bool = False, spoken: bool = True, press=True):
    """A turn (started with a press, or by a question asked back) heard and answered; with
    `spoken`, its answer is being spoken."""
    if press:
        assert (await w.execute("toggle", source="remote"))["ok"]
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    await settle()
    run.emit("stt-vad-start", {"timestamp": 0})
    run.emit("stt-vad-end", {"timestamp": 1})
    run.emit("stt-end", {"stt_output": {"text": heard}})
    run.emit("intent-end", intent(answer, question, ("weather.home",) if "°C" in answer else ()))
    if spoken:
        run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/a.mp3"}})
    run.emit("run-end")
    await settle()
    return run


async def test_back_with_nothing_on_screen_does_nothing():
    w = await world()
    assert (await w.execute("back"))["result"] == {"action": "none"}
    assert w.service.get_state()["presented"] is False
    assert w.publisher.presents == []


async def test_back_while_listening_ends_everything():
    w = await world()
    await w.execute("toggle", source="remote")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    assert w.capture.running and w.publisher.presents == [True]
    assert (await w.execute("back"))["result"] == {"action": "dismissed"}
    assert run.cancelled and w.state == "idle"
    assert not w.capture.running
    assert w.service.get_state()["presented"] is False
    assert w.publisher.presents == [True, False]
    assert w.service.get_state()["last_outcome"] == "cancelled"
    # A transcript that arrives late belongs to no turn.
    run.emit("stt-end", {"stt_output": {"text": "too late"}})
    await settle()
    assert w.publisher.transcripts == []
    assert (await w.execute("back"))["result"] == {"action": "none"}


async def test_back_while_the_answer_is_spoken_silences_it_and_ends_the_conversation():
    w = await world()
    await turn(w, "what is on", "The news.", question=True)
    assert w.player.played and w.state == "responding"
    assert w.service.session.conversation_id == "c1"
    assert (await w.execute("back"))["result"] == {"action": "dismissed"}
    assert w.player.stops == 1
    assert w.service.session.conversation_id is None
    # No follow-up opens for the question that was dismissed.
    w.player.finish()
    await w.clock.advance(30)
    assert len(w.ha.runs) == 1 and w.state == "idle"
    assert not w.capture.running


async def test_back_dismisses_a_question_waiting_for_a_press():
    w = await world(Settings(follow_up="press"))
    await turn(w, "turn on the light", "Which room?", question=True, spoken=False)
    await w.clock.advance(10)
    assert w.service.session.awaiting_reply and w.service.get_state()["presented"]
    assert (await w.execute("back"))["result"] == {"action": "dismissed"}
    assert not w.service.session.awaiting_reply
    assert w.publisher.presents[-1] is False
    # Cancel still dismisses one too.
    await turn(w, "turn on the light", "Which room?", question=True, spoken=False)
    await w.clock.advance(10)
    assert (await w.execute("cancel"))["result"] == {"action": "dismissed"}


async def test_a_weather_answer_opens_as_a_card_and_back_brings_the_answer_back():
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    assert w.cards.asked[-1].targets == ("weather.home",)
    state = w.service.get_state()
    assert state["expandable"] == "weather" and state["expanded"] is None
    assert w.publisher.expandables == [True]
    assert (await w.execute("expand"))["result"] == {"experience": "weather"}
    assert w.glance.opened == [("weather", WEATHER.params, "interactive")]
    assert w.publisher.expansions == ["weather"]
    assert w.service.get_state()["expandable"] is None
    # The answer ends while the card is open: the card keeps the assistant on screen.
    w.player.finish()
    await w.clock.advance(60)
    assert w.state == "idle" and w.service.get_state()["presented"] is True
    runs, plays, responses = len(w.ha.runs), len(w.player.played), len(w.publisher.responses)
    assert (await w.execute("back"))["result"] == {"action": "collapsed"}
    assert w.glance.dismissed == ["o1"]
    assert w.publisher.expansions == ["weather", ""]
    # The same question and answer, nothing asked again, nothing spoken.
    assert w.publisher.transcripts[-1] == ("what is the weather", True)
    assert w.publisher.responses[-1] == FORECAST
    assert len(w.publisher.responses) == responses + 1
    assert (len(w.ha.runs), len(w.player.played)) == (runs, plays)
    state = w.service.get_state()
    assert (state["presented"], state["expanded"], state["expandable"]) == (True, None, "weather")
    # Open again, close again, and the compact answer stays for its reading time.
    assert (await w.execute("expand"))["ok"]
    assert (await w.execute("back"))["result"] == {"action": "collapsed"}
    await w.clock.advance(reading_time(FORECAST) - 0.5)
    assert w.service.get_state()["presented"] is True
    await w.clock.advance(1)
    assert w.service.get_state()["presented"] is False
    assert w.publisher.presents[-1] is False
    assert (await w.execute("back"))["result"] == {"action": "none"}


async def test_closing_the_card_on_glance_brings_the_answer_back_too():
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    await w.execute("expand")
    # Something else changes on Glance: the card is still there.
    w.glance.changed()
    await settle()
    assert w.service.get_state()["expanded"] == "weather"
    w.glance.back()
    await settle()
    assert w.publisher.expansions == ["weather", ""]
    assert w.publisher.responses[-1] == FORECAST
    assert w.service.get_state()["presented"] is True
    assert w.glance.dismissed == []
    # Glance going away does the same.
    await w.execute("expand")
    w.glance.present = False
    w.glance.changed()
    await settle()
    assert w.service.get_state()["expanded"] is None
    # Back then dismisses the compact view.
    assert (await w.execute("back"))["result"] == {"action": "dismissed"}
    assert w.service.get_state()["presented"] is False


async def test_back_dismisses_the_compact_view_brought_back():
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    await w.execute("expand")
    w.player.finish()
    await w.clock.advance(60)
    await w.execute("back")
    assert (await w.execute("back"))["result"] == {"action": "dismissed"}
    assert w.service.get_state()["presented"] is False
    assert w.service.get_state()["expandable"] is None
    assert (await w.execute("expand"))["error"]["code"] == "not_found"


async def test_nothing_to_expand():
    w = await world()
    assert (await w.execute("expand"))["error"]["code"] == "not_found"
    await turn(w, "turn on the light", "Done.")
    assert w.service.get_state()["expandable"] is None
    assert (await w.execute("expand"))["error"]["code"] == "not_found"


async def test_no_card_without_glance_or_its_experience():
    w = await world()
    w.glance.present = False
    await turn(w, "what is the weather", FORECAST)
    assert w.cards.asked and w.service.get_state()["expandable"] is None
    w.glance.present = True
    w.glance.experiences = ["camera", "video"]
    await turn(w, "what is the weather", FORECAST)
    assert w.service.get_state()["expandable"] is None
    # A Glance that has the forecast only fullscreen: no card either.
    w.glance.experiences = ["camera", "video", "weather"]
    w.glance.presentations = {"camera": [], "video": [], "weather": ["fullscreen"]}
    await turn(w, "what is the weather", FORECAST)
    assert w.service.get_state()["expandable"] is None
    assert w.glance.opened == []


async def test_a_card_for_a_turn_that_is_over_is_never_offered():
    w = await world()
    w.cards.gate = asyncio.Event()
    await turn(w, "what is the weather", FORECAST)
    await w.execute("cancel")
    w.cards.gate.set()
    await settle()
    assert w.service.get_state()["expandable"] is None
    assert w.publisher.expandables == []


async def test_a_card_is_not_offered_when_glance_answers_after_the_turn_moved_on():
    w = await world()

    class Slow:
        def __init__(self, glance):
            self.glance = glance
            self.gate = asyncio.Event()

        async def state(self):
            await self.gate.wait()
            return self.glance.state()

    slow = Slow(w.glance)
    w.service.glance.state = slow.state
    await turn(w, "what is the weather", FORECAST)
    await w.execute("cancel")
    slow.gate.set()
    await settle()
    assert w.service.get_state()["expandable"] is None


async def test_a_card_opened_while_the_exchange_ended_is_closed_at_once():
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    w.glance.gate = asyncio.Event()
    expanding = asyncio.ensure_future(w.execute("expand"))
    await settle()
    # Glance is slow; the session locks meanwhile.
    await w.lock.set(True)
    w.glance.gate.set()
    reply = await expanding
    assert reply["error"]["code"] == "not_found"
    assert w.glance.dismissed == ["o1"]
    assert w.service.get_state()["expanded"] is None


async def test_a_card_glance_queues_is_not_left_behind():
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    w.glance.queue_behind = "camera"
    reply = await w.execute("expand")
    assert reply["error"]["code"] == "busy"
    assert w.glance.dismissed == ["o1"]
    assert w.service.get_state()["expandable"] == "weather"


async def test_glance_refusing_a_card_is_said():
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    w.glance.refuse = "locked"
    assert (await w.execute("expand"))["error"]["code"] == "locked"
    w.glance.refuse = "glance_specific"
    assert (await w.execute("expand"))["error"]["code"] == "unavailable"
    assert w.service.get_state()["expanded"] is None


async def collapsed(by_glance: bool) -> tuple:
    """What is on screen and what was asked after a forecast card closes, by Glance's own Back (it
    has the keyboard while the card is interactive) or by `back`."""
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    assert (await w.execute("expand"))["ok"]
    assert w.glance.active["presentation"] == "interactive"
    if by_glance:
        w.glance.back()
        await settle()
    else:
        assert (await w.execute("back"))["result"] == {"action": "collapsed"}
    p = w.publisher
    return (
        w.service.get_state(),
        p.transcripts[-1],
        p.responses[-1],
        p.expansions,
        p.presents,
        p.expandables,
        len(w.ha.runs),
        len(w.player.played),
        w.glance.active,
    )


async def test_glance_closing_the_card_ends_where_back_does():
    by_glance, by_back = await collapsed(True), await collapsed(False)
    assert by_glance == by_back
    state, transcript, response, expansions, *_ = by_glance
    assert (state["presented"], state["expanded"], state["expandable"]) == (True, None, "weather")
    assert (transcript, response, expansions) == (("what is the weather", True), FORECAST, ["weather", ""])


async def test_a_glance_that_refuses_the_presentation_leaves_the_answer_readable():
    # One from before `presentation` on `open`, which does not list presentations and refuses
    # the field as unknown.
    w = await world()
    w.glance.presentations = None
    await turn(w, "what is the weather", FORECAST)
    assert w.service.get_state()["expandable"] == "weather"
    w.glance.refuse = "invalid_request"
    reply = await w.execute("expand")
    assert reply["error"]["code"] == "invalid_request"
    state = w.service.get_state()
    assert (state["presented"], state["expanded"], state["state"]) == (True, None, "responding")
    assert (w.publisher.transcripts[-1], w.publisher.responses[-1]) == (
        ("what is the weather", True),
        FORECAST,
    )
    assert w.glance.active is None and w.publisher.expansions == []
    # One that lists the experience, but not in this presentation, refuses it as Glance does.
    w = await world()
    w.cards.cards[FORECAST] = Card("weather", WEATHER.params, "passive")
    w.glance.presentations = None
    await turn(w, "what is the weather", FORECAST)
    reply = await w.execute("expand")
    assert reply["error"] == {**reply["error"], "code": "invalid_request"}
    assert "presentation" in reply["error"]["message"]
    assert w.service.get_state()["presented"] is True and w.glance.opened == []


async def test_a_new_turn_leaves_the_card_to_glance():
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    await w.execute("expand")
    w.player.finish()
    await w.clock.advance(60)
    assert (await w.execute("toggle", source="remote"))["result"] == {"action": "activate"}
    state = w.service.get_state()
    assert (state["expanded"], state["expandable"]) == (None, None)
    assert w.glance.dismissed == []
    # Glance closing it later changes nothing here.
    w.glance.back()
    await settle()
    assert w.publisher.responses[-1] == FORECAST  # nothing re-sent after the new turn
    assert (await w.execute("back"))["result"] == {"action": "dismissed"}


async def test_cancel_takes_away_the_compact_view_brought_back():
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    await w.execute("expand")
    w.player.finish()
    await w.clock.advance(60)
    await w.execute("back")
    assert w.service.get_state()["presented"]
    await w.execute("cancel")
    assert w.service.get_state()["presented"] is False


async def test_locking_forgets_the_card():
    w = await world()
    await turn(w, "what is the weather", FORECAST)
    await w.execute("expand")
    await w.lock.set(True)
    w.glance.back()
    await settle()
    state = w.service.get_state()
    assert (state["presented"], state["expanded"]) == (False, None)


async def test_the_whole_evening():
    """Weather, interrupted; a timer asked for, its length asked back and answered; the countdown
    opened, closed, and the exchange dismissed."""
    w = await world()
    weather = await turn(w, "what is the weather", FORECAST)
    assert w.player.played
    # One press interrupts the spoken answer and listens for a new request.
    assert (await w.execute("toggle", source="remote"))["result"] == {"action": "restart"}
    assert w.player.stops == 1
    await turn(w, "set a timer", "How long?", question=True, press=False)
    asked = w.ha.runs[-1]
    w.player.finish()
    await settle()
    # The question was spoken: the follow-up turn listens, in the same conversation.
    assert w.state == "wake" and w.ha.requests[-1]["conversation_id"] == "c1"
    assert w.service.get_state()["expandable"] is None
    await turn(w, "five minutes", "Timer set for five minutes.", press=False)
    assert w.service.get_state()["expandable"] == "timer"
    assert (await w.execute("expand"))["result"] == {"experience": "timer"}
    assert w.glance.opened == [("timer", TIMER.params, "interactive")]
    assert (await w.execute("back"))["result"] == {"action": "collapsed"}
    assert w.publisher.transcripts[-1] == ("five minutes", True)
    assert w.publisher.responses[-1] == "Timer set for five minutes."
    assert (await w.execute("back"))["result"] == {"action": "dismissed"}
    # Afterwards: the microphone closed, nothing of a cancelled turn resumes, the timer runs on
    # (closing its card is all that happened to it).
    assert not w.capture.running and w.state == "idle"
    plays, responses = len(w.player.played), len(w.publisher.responses)
    weather.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/late.mp3"}})
    asked.emit("intent-end", intent("late", True))
    await w.clock.advance(60)
    assert (len(w.player.played), len(w.publisher.responses)) == (plays, responses)
    assert w.glance.dismissed == ["o1"]
    assert w.service.get_state()["presented"] is False
