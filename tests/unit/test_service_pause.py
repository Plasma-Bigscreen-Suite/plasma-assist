"""The service pauses the media players while a turn listens and answers, speaks the answer while
they are paused, and plays them again only after the answer was spoken and the volumes are back."""

import asyncio

import pytest

from plasma_assist.core.session import ERROR_HOLD, reading_time
from plasma_assist.core.settings import Settings
from plasma_assist.service import LIST_RETRY, SOUND_WAIT
from tests.fakes import World, settle

STARTED = {"conversation_id": "c1", "runner_data": {"stt_binary_handler_id": 1}}
INTENT = {
    "intent_output": {
        "response": {"speech": {"plain": {"speech": "It is 21 degrees"}}, "response_type": "action_done"},
        "conversation_id": "c1",
        "continue_conversation": False,
    }
}


async def world(settings: Settings | None = None) -> World:
    w = World(settings)
    await w.start()
    return w


async def answered(w: World) -> None:
    """Start a turn and let Home Assistant answer it with speech."""
    await w.execute("activate", source="remote")
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "how warm is it"}})
    run.emit("intent-end", INTENT)
    run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/answer.mp3"}})
    run.emit("run-end")
    await settle()


async def test_the_answer_is_spoken_while_paused_and_the_players_resume_after_it():
    w = await world()
    assert w.order == ["recover volumes", "recover players"]
    await answered(w)
    # The mp3 answer was fetched and handed to the player while the players are paused.
    assert w.ha.fetched == ["/api/tts_proxy/answer.mp3"]
    assert w.player.played == [b"ID3 answer"]
    assert w.order[2:] == ["pause", "duck", "speech"]
    await w.clock.advance(60)  # however long the answer takes, nothing plays again meanwhile
    assert "resume" not in w.order
    w.player.finish()
    await w.clock.advance(1)
    assert "resume" not in w.order  # the answer stays on the screen for a moment
    await w.clock.advance(10)
    assert w.state == "idle"
    assert w.order[2:] == ["pause", "duck", "speech", "speech done", "unduck", "resume"]


async def test_a_turn_that_ends_while_players_are_still_being_paused_resumes_them_after():
    w = await world()
    w.media.gate = asyncio.Event()
    await w.execute("activate")
    assert (await w.execute("cancel"))["ok"]
    assert w.order[2:] == []  # the pause has not come back yet, so nothing else happened
    w.media.gate.set()
    await settle()
    assert w.order[2:] == ["pause", "duck", "unduck", "resume"]


async def test_the_setting_off_leaves_the_players_alone():
    w = await world(Settings(pause_playback=False))
    await answered(w)
    w.player.finish()
    await w.clock.advance(20)
    assert w.state == "idle"
    assert w.media.log == ["recover"]
    assert w.ducker.log == ["recover", ("duck", 0.3), "restore"]


async def test_a_change_of_the_setting_applies_to_the_next_turn():
    w = await world()
    assert (await w.service.configure({"pause_playback": False}))["pause_playback"] is False
    await w.execute("activate")
    await w.execute("cancel")
    assert w.media.log == ["recover"]


async def test_stopping_mid_turn_resumes_after_the_volumes_are_back():
    w = await world()
    await answered(w)
    await w.service.stop()
    assert w.order[-2:] == ["unduck", "resume"]
    assert w.player.stops >= 1


# With the bridge: the sound output is held for the whole exchange.


async def with_bridge(settings: Settings | None = None) -> World:
    w = World(settings, sound=True)
    await w.start()
    return w


async def sound(w: World) -> str | None:
    return (await w.execute("get_state"))["result"]["sound"]


async def test_bridge_hold_is_taken_before_the_mpris_pause():
    w = await with_bridge()
    assert await sound(w) is None
    await answered(w)
    assert w.order[2:] == ["take", "pause", "duck", "speech"]
    assert w.sound.reasons == ["assist_speech"]
    assert await sound(w) == "free"
    changes = w.publisher.changes
    w.player.finish()
    await w.clock.advance(20)
    assert w.order[6:] == ["speech done", "unduck", "resume", "release"]
    assert await sound(w) is None
    assert w.publisher.changes > changes


async def test_an_interruption_an_earlier_run_left_is_ended_at_the_start():
    w = await with_bridge()
    assert w.sound.reconciled == [set()]


async def test_speech_waits_for_the_hold():
    w = await with_bridge()
    w.sound.gate = asyncio.Event()
    await answered(w)
    assert w.capture.starts == 1  # the microphone did not wait
    assert w.ha.fetched == ["/api/tts_proxy/answer.mp3"]
    await w.clock.advance(SOUND_WAIT - 0.1)
    assert w.player.played == []
    w.sound.gate.set()
    await settle()
    assert w.order[2:] == ["take", "pause", "duck", "speech"]


async def test_speech_starts_anyway_when_the_bridge_does_not_answer():
    assert SOUND_WAIT == 4.5
    w = await with_bridge()
    w.sound.gate = asyncio.Event()
    await answered(w)
    await w.clock.advance(SOUND_WAIT)
    assert w.order[2:] == ["take", "speech"]


async def test_speech_starts_once_the_bridge_gives_no_hold():
    w = await with_bridge()
    w.sound.gate, w.sound.output = asyncio.Event(), None
    w.media.gate = asyncio.Event()
    await answered(w)
    assert w.player.played == []
    w.sound.gate.set()
    await settle()
    assert w.order[2:] == ["take", "speech"]  # nothing held: a slow player is not waited for
    w.media.gate.set()


async def test_speech_waits_for_the_players_the_bridge_does_not_know_too():
    w = await with_bridge()
    w.media.gate = asyncio.Event()
    await answered(w)
    assert w.player.played == []
    w.media.gate.set()
    await settle()
    assert w.order[2:] == ["take", "pause", "duck", "speech"]


async def test_an_answer_cancelled_while_it_waits_for_the_hold_is_never_heard():
    w = await with_bridge()
    w.sound.gate = asyncio.Event()
    await answered(w)
    await w.execute("cancel")
    w.sound.gate.set()
    await w.clock.advance(20)
    assert w.player.played == []
    assert w.order[2:] == ["take", "pause", "duck", "unduck", "resume", "release"]


@pytest.mark.parametrize("bridge", [False, True])
async def test_without_the_bridge_behaviour_is_unchanged(bridge):
    """No port, or one that says there is no bridge: a slow player does not delay the answer."""
    w = await with_bridge() if bridge else await world()
    w.sound.present = False
    w.media.gate = asyncio.Event()
    await answered(w)
    assert w.player.played == [b"ID3 answer"]
    w.media.gate.set()
    w.player.finish()
    await w.clock.advance(20)
    assert w.order[2:] == [
        "speech",
        "speech done",
        "pause",
        "duck",
        "unduck",
        "resume",
    ]
    assert w.sound.ended() == []
    assert await sound(w) is None


async def test_the_setting_off_does_not_ask_the_bridge():
    w = await with_bridge(Settings(pause_playback=False))
    await answered(w)
    assert w.player.played and w.sound.reasons == []


ASKED = {
    "intent_output": {
        "response": {"speech": {"plain": {"speech": "Which room?"}}, "response_type": "action_done"},
        "conversation_id": "c1",
        "continue_conversation": True,
    }
}


async def asked(w: World) -> None:
    await w.execute("activate", source="remote")
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "turn on the light"}})
    run.emit("intent-end", ASKED)
    run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/question.mp3"}})
    run.emit("run-end")
    await settle()
    w.player.finish()
    await w.clock.advance(1)


async def test_one_hold_spans_follow_ups():
    w = await with_bridge(Settings(follow_up="auto"))
    await asked(w)
    assert len(w.ha.runs) == 2 and w.sound.ended() == []
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "the kitchen"}})
    run.emit("intent-end", INTENT)
    run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/answer.mp3"}})
    run.emit("run-end")
    await settle()
    assert len(w.player.played) == 2 and w.sound.ended() == []
    w.player.finish()
    await w.clock.advance(20)
    assert w.state == "idle"
    assert w.sound.reasons == ["assist_speech"]
    assert w.sound.ended() == ["i1"]


async def cancelled(w: World) -> None:
    await answered(w)
    await w.execute("cancel")


async def speech_failed(w: World) -> None:
    w.player.failure = OSError("pw-play")
    await answered(w)
    await w.clock.advance(20)


async def response_timeout(w: World) -> None:
    await w.execute("activate", source="remote")
    w.ha.runs[-1].emit("run-start", STARTED)
    w.ha.runs[-1].emit("stt-end", {"stt_output": {"text": "how warm is it"}})
    await settle()
    await w.clock.advance(Settings().response_timeout)
    await w.clock.advance(ERROR_HOLD)


async def connection_lost(w: World) -> None:
    """While the answer is being spoken, before the run has ended."""
    await w.execute("activate", source="remote")
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "how warm is it"}})
    run.emit("intent-end", INTENT)
    run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/answer.mp3"}})
    run.emit("error", {"code": "connection-lost", "message": ""})
    await settle()
    await w.clock.advance(ERROR_HOLD)


async def dismissed(w: World) -> None:
    await asked(w)
    await w.clock.advance(20)
    assert w.sound.ended() == []  # held while the question waits for a press
    assert (await w.execute("cancel"))["result"] == {"action": "dismissed"}


async def fetch_failed(w: World) -> None:
    async def fetch(path: str) -> bytes:
        raise OSError("no answer to fetch")

    w.ha.fetch = fetch  # type: ignore[method-assign]
    await answered(w)
    assert w.player.played == [] and w.publisher.playbacks == ["failed"]
    await w.clock.advance(20)


async def restarted(w: World) -> None:
    """A press while the answer is spoken starts over: the same exchange, and the same hold."""
    await answered(w)
    assert (await w.execute("toggle"))["result"] == {"action": "restart"}
    await settle(60)
    assert w.service.session.turn == 2 and w.sound.ended() == []
    await w.execute("cancel")


async def stopped_while_it_begins(w: World) -> None:
    w.sound.gate = asyncio.Event()
    await answered(w)
    assert w.sound.active == ["i1"]
    await asyncio.wait_for(w.service.stop(), 1)


async def stopped_while_it_ends(w: World) -> None:
    w.sound.end_gate = asyncio.Event()
    await answered(w)
    await w.execute("cancel")
    await settle(60)
    assert w.sound.ended() == ["i1"]
    await asyncio.wait_for(w.service.stop(), 1)
    # Interrupted by the stop, so done again there: the port ends nothing twice.
    assert w.sound.ended("i1") == ["i1"]


async def stopped(w: World) -> None:
    await answered(w)
    await w.service.stop()


@pytest.mark.parametrize(
    ("end", "silenced"),
    [
        (cancelled, True),
        (speech_failed, False),
        (response_timeout, False),
        (connection_lost, True),
        (dismissed, False),
        (fetch_failed, False),
        (restarted, True),
        (stopped, True),
        (stopped_while_it_begins, False),
        (stopped_while_it_ends, True),
    ],
)
async def test_every_end_releases_once(end, silenced):
    w = await with_bridge(Settings(follow_up="press"))
    stop = w.player.stop

    async def slow_stop() -> None:
        await settle(10)  # pw-play takes a moment to go
        await stop()
        w.order.append("silence")

    w.player.stop = slow_stop  # type: ignore[method-assign]
    await end(w)
    await settle(60)
    assert w.sound.reasons == ["assist_speech"]
    again = ["i1"] if end is stopped_while_it_ends else []
    assert w.sound.ended(*again) == ["i1"]
    assert w.sound.active == []
    if end is not stopped_while_it_begins:  # else it is ended by asking what the bridge holds
        assert w.order.index("resume") < w.order.index("release")
    if silenced:
        assert w.order.index("silence") < w.order.index("release")
    if "stopped" not in end.__name__:
        await w.service.stop()
        assert w.sound.ended() == ["i1"]


async def test_unconfirmed_release_keeps_text_and_reports_it():
    w = await with_bridge()
    w.sound.output = "busy"
    await answered(w)
    assert w.player.played == [b"ID3 answer"]  # tried all the same
    assert await sound(w) == "busy"
    w.player.finish()
    await w.clock.advance(reading_time("It is 21 degrees") - 0.1)
    assert w.state == "executing"
    assert w.publisher.responses[-1] == "It is 21 degrees"
    assert await sound(w) == "busy"
    await w.clock.advance(0.2)
    assert w.state == "idle"
    assert await sound(w) is None


async def test_players_that_cannot_be_played_again_do_not_keep_the_hold():
    w = await with_bridge()

    async def broken() -> None:
        raise RuntimeError("a bug")

    await w.execute("activate")
    working, w.media.resume = w.media.resume, broken  # type: ignore[method-assign]
    await w.execute("cancel")
    w.media.resume = working  # type: ignore[method-assign]
    assert w.sound.ended() == ["i1"]


@pytest.mark.parametrize("stop", [False, True])
async def test_volume_is_restored_before_the_hold_ends(stop):
    w = await with_bridge()
    await w.execute("activate")
    restore = w.ducker.restore
    gate = asyncio.Event()

    async def slow_restore() -> None:
        await gate.wait()
        await restore()

    w.ducker.restore = slow_restore  # type: ignore[method-assign]
    ending = asyncio.create_task(w.service.stop() if stop else w.execute("cancel"))
    await settle(60)
    assert w.sound.ended() == [] and "unduck" not in w.order
    gate.set()
    await ending
    await settle()
    assert w.order[-3:] == ["unduck", "resume", "release"]
    assert w.sound.ended() == ["i1"]


async def test_a_slow_give_back_does_not_delay_the_next_answer_without_a_bridge():
    w = await with_bridge()
    w.sound.present = False
    await w.execute("activate")
    gate = asyncio.Event()
    resume = w.media.resume

    async def slow_resume() -> None:
        await gate.wait()
        await resume()

    w.media.resume = slow_resume  # type: ignore[method-assign]
    await w.execute("cancel")
    await answered(w)
    assert w.player.played == [b"ID3 answer"]
    assert w.sound.reasons == []
    gate.set()


async def test_the_next_exchange_asks_only_once_the_last_hold_is_given_back():
    w = await with_bridge()
    await w.execute("activate")
    w.sound.end_gate = asyncio.Event()
    await w.execute("cancel")
    await w.execute("activate")
    assert w.sound.reasons == ["assist_speech"] and w.sound.ended() == ["i1"]
    w.sound.end_gate.set()
    await settle()
    w.sound.end_gate = None
    assert len(w.sound.reasons) == 2 and w.sound.active == ["i2"]
    assert w.order[2:] == ["take", "pause", "duck", "unduck", "resume", "release", "take", "pause", "duck"]
    assert await sound(w) == "free"
    await w.execute("cancel")
    assert w.sound.ended() == ["i1", "i2"]


async def test_a_late_answer_is_held_by_the_exchange_that_asked():
    w = await with_bridge()
    w.sound.unanswered = True
    w.sound.output = "busy"
    await answered(w)
    assert w.player.played and await sound(w) is None
    changes = w.publisher.changes
    w.sound.answer()
    await settle()
    assert await sound(w) == "busy" and w.publisher.changes > changes
    assert w.sound.ended() == []  # the film stays paused while the assistant speaks
    w.player.finish()
    await w.clock.advance(20)
    assert w.sound.ended() == ["i1"]
    assert w.order[-2:] == ["resume", "release"]


@pytest.mark.parametrize("again", [False, True])
async def test_a_late_answer_after_the_exchange_is_given_back_at_once(again):
    w = await with_bridge()
    w.sound.unanswered = True
    await w.execute("activate")
    w.sound.active.clear()  # the bridge does not list what it is still beginning
    await w.execute("cancel")
    assert w.sound.ended() == []
    w.sound.active.append("i1")
    answer = w.sound.answer
    w.sound.unanswered = False
    if again:
        await w.execute("activate")
    answer()
    await settle()
    assert w.sound.ended() == ["i1"]
    assert await sound(w) == ("free" if again else None)


@pytest.fixture
async def late_while_stopping():
    """Cancelled while the answer is spoken and `Begin` has not been answered; the bridge answers
    while pw-play is still being stopped (until `voice`) and the volumes come back (`volumes`)."""
    w = await with_bridge()
    voice, volumes = asyncio.Event(), asyncio.Event()
    w.sound.unanswered = True
    await answered(w)
    assert w.player.played
    w.sound.active.clear()  # the bridge does not list what it is still beginning
    stop, restore = w.player.stop, w.ducker.restore

    async def slow_stop() -> None:
        await voice.wait()
        await stop()
        w.order.append("silence")

    async def slow_restore() -> None:
        await volumes.wait()
        await restore()

    w.player.stop, w.ducker.restore = slow_stop, slow_restore  # type: ignore[method-assign]
    await w.execute("cancel")
    w.sound.active.append("i1")
    w.sound.answer()
    await settle(60)
    yield w, voice, volumes
    voice.set()
    volumes.set()


@pytest.mark.parametrize("voice_first", [False, True])
async def test_a_late_answer_is_given_back_after_the_voice_stopped_and_the_volumes_are_back(
    late_while_stopping, voice_first
):
    w, voice, volumes = late_while_stopping
    assert "release" not in w.order and w.sound.ended() == []
    first, second = (voice, volumes) if voice_first else (volumes, voice)
    first.set()
    await settle(60)
    assert "release" not in w.order and w.sound.ended() == []
    second.set()
    await settle(60)
    assert w.order.index("silence") < w.order.index("release")
    assert w.order.index("unduck") < w.order.index("release")
    assert w.sound.ended() == ["i1"]


async def test_a_late_answer_that_is_not_given_back_yet_is_at_a_stop(late_while_stopping):
    w, voice, volumes = late_while_stopping
    stopping = asyncio.create_task(w.service.stop())
    await settle(60)
    assert w.sound.ended() == []
    voice.set()
    volumes.set()
    await asyncio.wait_for(stopping, 1)
    assert w.order[-4:] == ["silence", "unduck", "resume", "release"]
    assert w.sound.ended() == ["i1"]


async def over_unanswered(w: World):
    """An exchange that is over and whose `Begin` was never answered: what brings the answer now."""
    w.sound.unanswered = True
    await w.execute("activate")
    w.sound.active.clear()  # the bridge does not list what it is still beginning
    await w.execute("cancel")
    answer = w.sound.answer
    w.sound.unanswered = False

    def late() -> None:
        w.sound.active.append("i1")
        answer()

    return late


async def test_a_slow_end_of_a_late_hold_does_not_delay_the_next_exchange():
    w = await with_bridge()
    late = await over_unanswered(w)
    w.sound.end_gate = asyncio.Event()
    late()
    await settle()
    assert w.sound.ended() == ["i1"]  # asked for, and not answered yet
    await answered(w)
    assert len(w.sound.reasons) == 2 and w.sound.active == ["i2"]
    assert w.order[-4:] == ["take", "pause", "duck", "speech"]
    w.sound.end_gate.set()
    await settle()
    assert w.sound.ended() == ["i1"] and await sound(w) == "free"
    await w.execute("cancel")
    await settle(60)
    assert w.sound.ended() == ["i1", "i2"]


@pytest.mark.parametrize("arrives", ["while it asks", "after it asked"])
@pytest.mark.parametrize("own", ["refused", "unanswered"])
async def test_a_late_hold_is_adopted_by_an_exchange_without_one(own, arrives):
    w = await with_bridge()
    late = await over_unanswered(w)
    if own == "refused":
        w.sound.output = None
    else:
        w.sound.unanswered = True
    w.sound.gate = asyncio.Event()
    await w.execute("activate")
    if arrives == "while it asks":
        late()
        await settle()
    assert w.sound.ended() == [] and await sound(w) is None
    w.sound.gate.set()
    await settle()
    changes = w.publisher.changes
    if arrives == "after it asked":
        late()
        await settle()
        assert w.publisher.changes > changes
    assert w.sound.ended() == [] and await sound(w) is not None
    await w.clock.advance(5)
    assert w.sound.ended() == []  # nothing plays again while the assistant listens
    await w.execute("cancel")
    await settle(60)
    assert w.order[-3:] == ["unduck", "resume", "release"]
    # What the bridge may have begun for the exchange itself is ended as well.
    assert w.sound.ended() == (["i1"] if own == "refused" else ["i1", "i2"])
    assert await sound(w) is None
    await w.service.stop()
    assert w.sound.ended() == (["i1"] if own == "refused" else ["i1", "i2"])


async def test_an_own_late_hold_after_an_adopted_one_is_ended():
    w = await with_bridge()
    late = await over_unanswered(w)
    w.sound.unanswered = True
    await w.execute("activate")
    late()
    await settle()
    assert w.sound.ended() == [] and await sound(w) == "free"
    w.sound.answer()
    await settle()
    assert w.sound.ended() == ["i2"] and await sound(w) == "free"
    await w.execute("cancel")
    await settle(60)
    assert w.sound.ended() == ["i2", "i1"]


async def test_a_late_hold_is_ended_when_the_exchange_has_its_own():
    w = await with_bridge()
    late = await over_unanswered(w)
    w.sound.gate = asyncio.Event()
    await w.execute("activate")
    late()
    await settle()
    assert w.sound.ended() == []  # it is not known yet whether it is needed
    w.sound.gate.set()
    await settle()
    assert w.sound.ended() == ["i1"] and w.sound.active == ["i2"]
    await w.execute("cancel")
    await settle(60)
    assert w.sound.ended() == ["i1", "i2"]


@pytest.mark.parametrize("refused", [False, True])
async def test_a_late_hold_that_waits_for_the_voice_waits_for_the_next_exchange_too(
    late_while_stopping, refused
):
    """The next exchange began before the hold could be given back: what plays stays paused until it
    is known whether the bridge gives that exchange a hold of its own."""
    w, voice, volumes = late_while_stopping
    volumes.set()
    w.sound.unanswered = False
    if refused:
        w.sound.output = None
    await w.execute("activate")
    assert w.sound.ended() == [] and len(w.sound.reasons) == 1
    voice.set()
    await settle(60)
    assert len(w.sound.reasons) == 2
    assert w.sound.ended() == ([] if refused else ["i1"])
    assert await sound(w) == "free"
    await w.execute("cancel")
    await settle(60)
    assert w.sound.ended() == (["i1"] if refused else ["i1", "i2"])
    assert w.order[-3:] == ["unduck", "resume", "release"]


async def test_a_late_hold_adopted_is_given_back_at_a_stop():
    w = await with_bridge()
    late = await over_unanswered(w)
    w.sound.output = None
    await w.execute("activate")
    late()
    await settle()
    assert w.sound.ended() == []
    await asyncio.wait_for(w.service.stop(), 1)
    assert w.order[-3:] == ["unduck", "resume", "release"]
    assert w.sound.ended() == ["i1"]


async def test_a_hold_that_comes_while_the_service_stops_is_given_back():
    """The bridge answers just as it is asked what it holds."""
    w = await with_bridge()
    w.sound.unanswered = True
    await w.execute("activate")
    w.sound.active.clear()
    reconcile = w.sound.reconcile

    async def answered_meanwhile(held: set[str]) -> None:
        await reconcile(held)
        w.sound.active.append("i1")
        w.sound.answer()
        await settle()

    w.sound.reconcile = answered_meanwhile  # type: ignore[method-assign]
    await asyncio.wait_for(w.service.stop(), 1)
    assert w.sound.ended() == ["i1"]


async def test_a_bridge_that_refused_is_not_asked_what_it_holds():
    w = await with_bridge()
    w.sound.output = None
    await w.execute("activate")
    await w.execute("cancel")
    assert w.sound.reasons == ["assist_speech"]
    assert w.sound.reconciled == [set()]  # the one at the start


async def test_what_could_not_be_reconciled_is_tried_again_when_the_next_exchange_ends():
    w = await with_bridge()
    w.sound.unanswered_ids.add("left")  # `List` failed at the start
    await w.execute("activate")
    assert len(w.sound.reconciled) == 1
    await w.execute("cancel")
    assert w.sound.ended() == ["i1"] and len(w.sound.reconciled) == 2


async def test_the_bridge_is_told_whether_the_exchange_still_wants_the_sound():
    w = await with_bridge()
    await w.execute("activate")
    first = w.sound.wanted
    assert first()
    await w.execute("cancel")
    assert not first()
    await w.execute("activate")
    assert w.sound.wanted() and not first()


async def test_the_reconcile_at_the_start_leaves_a_turn_without_an_answer_alone():
    """A turn that began before it: what the bridge may have begun for it stays until it is over."""
    w = World(sound=True)
    w.sound.unanswered = True
    watch = w.sound.watch

    async def slow_watch(changed) -> None:
        await watch(changed)
        assert (await w.execute("activate"))["ok"]
        await settle()
        assert w.sound.active == ["i1"]

    w.sound.watch = slow_watch  # type: ignore[method-assign]
    await w.start()
    await settle(60)
    assert w.sound.reconciled == [] and w.sound.ended() == []
    await w.execute("cancel")
    await settle(60)
    assert w.sound.ended() == ["i1"]


@pytest.mark.parametrize("turn", ["refused", "held", "not asked"])
async def test_the_reconcile_at_the_start_waits_for_a_turn_that_began_before_it(turn):
    """However the bridge answered it, or if it was not asked: what an earlier run left may be what
    keeps the film paused under the turn."""
    w = World(Settings(pause_playback=turn != "not asked"), sound=True)
    if turn == "refused":
        w.sound.output = None
    w.sound.active.append("left")
    watch = w.sound.watch

    async def slow_watch(changed) -> None:
        await watch(changed)
        assert (await w.execute("activate"))["ok"]
        await settle()
        assert w.sound.reasons == ([] if turn == "not asked" else ["assist_speech"])

    w.sound.watch = slow_watch  # type: ignore[method-assign]
    await w.start()
    await settle(60)
    assert w.state == "wake"
    assert w.sound.reconciled == [] and w.sound.ended() == []
    await w.execute("cancel")
    await settle(60)
    if turn == "not asked":  # it gives nothing back at its end, so it is looked at again later
        assert w.sound.ended() == []
        await w.clock.advance(LIST_RETRY)
    assert w.sound.ended() == (["i1", "left"] if turn == "held" else ["left"])
    await w.clock.advance(LIST_RETRY * 4)
    assert len(w.sound.reconciled) == 1
    assert w.clock.sleeping == []


async def test_a_hold_is_forgotten_when_the_bridge_changes():
    w = await with_bridge()
    await answered(w)
    assert await sound(w) == "free"
    changes = w.publisher.changes
    w.sound.restart()
    assert w.publisher.changes == changes + 1
    assert await sound(w) is None
    w.player.finish()
    await w.clock.advance(20)
    assert w.state == "idle" and w.order[-2:] == ["unduck", "resume"]
    assert w.sound.releases == []
    await w.execute("activate")
    assert await sound(w) == "free"
    await w.execute("cancel")
    assert w.sound.ended() == ["i2"]


async def test_a_bridge_that_changes_while_nothing_is_held_is_no_change_of_the_state():
    w = await with_bridge()
    changes = w.publisher.changes
    w.sound.restart()
    assert w.publisher.changes == changes


@pytest.mark.parametrize("waits_for", ["voice", "volumes"])
async def test_a_late_hold_of_a_bridge_that_went_is_not_taken_over(late_while_stopping, waits_for):
    w, voice, volumes = late_while_stopping
    if waits_for == "voice":
        volumes.set()
    w.sound.output, w.sound.unanswered = None, False
    await w.execute("activate")
    await settle(60)
    w.sound.restart()
    voice.set()
    volumes.set()
    await settle(60)
    assert w.sound.reasons == ["assist_speech"] * 2
    assert await sound(w) is None
    await w.execute("cancel")
    await settle(60)
    assert w.sound.releases == [] and w.sound.ended() == []


async def unlisted(w: World) -> None:
    """An exchange without a clear answer is over, and `List` failed."""
    w.sound.unanswered = w.sound.list_fails = True
    await w.execute("activate")
    await w.execute("cancel")
    await settle(60)
    assert len(w.sound.reconciled) == 2 and w.sound.ended() == []
    w.sound.unanswered = False


@pytest.mark.parametrize("fails", [False, True])
async def test_a_list_that_failed_is_tried_again_once_after_30_s(fails):
    assert LIST_RETRY == 30
    w = await with_bridge()
    await unlisted(w)
    w.sound.list_fails = fails
    await w.clock.advance(LIST_RETRY - 0.1)
    assert len(w.sound.reconciled) == 2
    await w.clock.advance(0.2)
    assert len(w.sound.reconciled) == 3
    assert w.sound.ended() == ([] if fails else ["i1"])
    await w.clock.advance(LIST_RETRY * 4)
    assert len(w.sound.reconciled) == 3  # once
    assert w.clock.sleeping == []


async def test_a_list_that_failed_at_the_start_is_tried_again_too():
    w = World(sound=True)
    w.sound.active.append("left")
    w.sound.list_fails = True
    await w.start()
    await settle()
    assert w.sound.ended() == []
    w.sound.list_fails = False
    await w.clock.advance(LIST_RETRY)
    assert w.sound.ended() == ["left"]


async def test_a_list_is_not_tried_again_while_an_exchange_is_active():
    """Neither when it takes the sound output nor after 30 s: only when it ends."""
    w = await with_bridge(Settings(listen_timeout=60))
    await unlisted(w)
    w.sound.list_fails = False
    await w.clock.advance(LIST_RETRY - 5)
    await w.execute("activate")
    w.ha.runs[-1].emit("run-start", STARTED)
    await settle()
    await w.clock.advance(10)
    assert w.state == "listening"
    assert len(w.sound.reconciled) == 2 and w.sound.ended() == []
    await w.execute("cancel")
    await settle(60)
    assert len(w.sound.reconciled) == 3 and w.sound.ended() == ["i2", "i1"]
    await w.clock.advance(LIST_RETRY * 4)
    assert len(w.sound.reconciled) == 3


async def test_a_list_waits_for_an_exchange_that_does_not_ask_for_the_sound_output():
    """Nothing is given back at its end, so it is tried again after it."""
    w = await with_bridge(Settings(listen_timeout=60))
    await unlisted(w)
    w.sound.list_fails = False
    await w.service.configure({"pause_playback": False})
    await w.clock.advance(LIST_RETRY - 5)
    await w.execute("activate")
    w.ha.runs[-1].emit("run-start", STARTED)
    await settle()
    await w.clock.advance(10)
    assert w.state == "listening"
    assert len(w.sound.reconciled) == 2
    await w.execute("cancel")
    await w.clock.advance(LIST_RETRY)
    assert len(w.sound.reconciled) == 3 and w.sound.ended() == ["i1"]


async def test_a_list_that_fails_again_after_the_next_exchange_is_tried_again_30_s_after_that():
    w = await with_bridge()
    await unlisted(w)
    await w.clock.advance(20)
    await w.execute("activate")
    await w.execute("cancel")
    await settle(60)
    assert len(w.sound.reconciled) == 3
    w.sound.list_fails = False
    await w.clock.advance(LIST_RETRY - 1)
    assert len(w.sound.reconciled) == 3
    await w.clock.advance(1)
    assert len(w.sound.reconciled) == 4 and w.sound.ended() == ["i2", "i1"]


async def test_nothing_is_tried_again_after_a_stop():
    w = await with_bridge()
    await unlisted(w)
    await w.service.stop()
    await settle()
    asked = len(w.sound.reconciled)
    w.sound.list_fails = False
    await w.clock.advance(LIST_RETRY * 2)
    assert len(w.sound.reconciled) == asked and w.sound.ended() == []


async def test_a_begin_that_is_never_answered_is_reconciled_when_the_exchange_is_over():
    w = await with_bridge()
    w.sound.unanswered = True
    await answered(w)
    assert w.sound.reconciled == [set()] and w.sound.ended() == []
    w.player.finish()
    await w.clock.advance(20)
    assert w.sound.reconciled == [set(), set()]
    assert w.sound.ended() == ["i1"]
    w.sound.unanswered = False
    await w.execute("activate")
    await w.execute("cancel")
    assert len(w.sound.reconciled) == 2  # only after a take that was not answered


async def test_a_port_that_raises_does_not_keep_the_players_from_being_paused(caplog):
    w = await with_bridge()
    w.sound.failure = RuntimeError("a bug")
    await answered(w)
    assert w.order[2:] == ["take", "pause", "duck", "speech"]
    assert "sound output" in caplog.text


async def test_volumes_that_cannot_be_put_back_do_not_keep_the_hold_at_a_stop():
    w = await with_bridge()
    await w.execute("activate")

    async def broken() -> None:
        raise RuntimeError("a bug")

    working, w.ducker.restore = w.ducker.restore, broken  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await w.service.stop()
    w.ducker.restore = working  # type: ignore[method-assign]
    assert w.order[-2:] == ["resume", "release"] and w.sound.ended() == ["i1"]


async def test_a_stop_while_the_players_are_played_again_gives_the_hold_back_after_them():
    w = await with_bridge()
    await w.execute("activate")
    resume = w.media.resume

    async def hanging() -> None:
        w.media.resume = resume  # type: ignore[method-assign]
        await asyncio.Event().wait()

    w.media.resume = hanging  # type: ignore[method-assign]
    await w.execute("cancel")
    assert w.sound.ended() == []
    await w.service.stop()
    assert w.order[-2:] == ["resume", "release"] and w.sound.ended() == ["i1"]


@pytest.mark.parametrize("command", ["cancel", "back", "finish", "toggle"])
async def test_commands_are_carried_out_while_the_bridge_has_not_answered(command):
    w = await with_bridge()
    w.sound.gate = asyncio.Event()
    assert (await asyncio.wait_for(w.execute("activate", source="remote"), 1))["ok"]
    assert w.sound.active == ["i1"]
    assert (await asyncio.wait_for(w.execute(command), 1))["ok"]
    if command in ("cancel", "back"):
        assert w.state == "idle"
    else:
        await w.execute("cancel")
    assert w.sound.ended() == []
    w.sound.gate.set()
    await settle(60)
    assert w.sound.ended() == ["i1"] and w.player.played == []


# While a film has the television to itself.


async def test_a_film_that_has_the_television_keeps_its_picture_for_the_turn():
    w = await with_bridge()
    await answered(w)
    w.player.finish()
    await w.clock.advance(20)
    w.display.sound = "pcm"
    await answered(w)
    assert w.sound.kept_display == [False, True]
    assert len(w.player.played) == 2  # mixed into the film's sound


@pytest.mark.parametrize(
    "film, output, spoken",
    [
        ("passthrough", "free", True),
        ("passthrough", "unknown", True),
        ("passthrough", "busy", False),
        ("passthrough", None, False),
        ("pcm", "busy", True),
        ("pcm", None, True),
        ("", "busy", True),
        (None, "busy", True),
    ],
)
async def test_an_answer_a_film_would_drown_out_is_shown_and_not_spoken(film, output, spoken):
    w = await with_bridge()
    w.display.sound, w.sound.output = film, output
    await answered(w)
    assert w.publisher.responses[-1] == "It is 21 degrees"
    assert w.player.played == ([b"ID3 answer"] if spoken else [])
    assert w.publisher.playbacks == ([] if spoken else ["failed"])
    w.player.finish()
    await w.clock.advance(60)
    assert w.state == "idle"
    assert w.order[-1] == ("release" if output else "resume")


async def test_without_the_bridge_an_answer_over_passthrough_is_shown_only():
    w = await world()
    w.display.sound = "passthrough"
    await answered(w)
    assert w.player.played == [] and w.publisher.playbacks == ["failed"]
