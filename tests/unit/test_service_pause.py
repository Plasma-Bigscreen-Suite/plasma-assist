"""The service pauses the media players while a turn listens and answers, speaks the answer while
they are paused, and plays them again only after the answer was spoken and the volumes are back."""

import asyncio

import pytest

from plasma_assist.core.session import ERROR_HOLD, reading_time
from plasma_assist.core.settings import Settings
from plasma_assist.service import SOUND_WAIT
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
    """No port, or a port that finds no bridge: a slow player does not delay the answer."""
    w = await with_bridge() if bridge else await world()
    w.sound.output = None
    w.media.gate = asyncio.Event()
    await answered(w)
    assert w.player.played == [b"ID3 answer"]
    w.media.gate.set()
    w.player.finish()
    await w.clock.advance(20)
    assert [step for step in w.order[2:] if step != "take"] == [
        "speech",
        "speech done",
        "pause",
        "duck",
        "unduck",
        "resume",
    ]
    assert w.sound.released == []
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
    assert len(w.ha.runs) == 2 and w.sound.released == []
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "the kitchen"}})
    run.emit("intent-end", INTENT)
    run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/answer.mp3"}})
    run.emit("run-end")
    await settle()
    assert len(w.player.played) == 2 and w.sound.released == []
    w.player.finish()
    await w.clock.advance(20)
    assert w.state == "idle"
    assert w.sound.reasons == ["assist_speech"]
    assert w.sound.released == ["i1"]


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
    assert w.sound.released == []  # held while the question waits for a press
    assert (await w.execute("cancel"))["result"] == {"action": "dismissed"}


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
        (stopped, True),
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
    assert w.sound.released == ["i1"]
    assert w.order.index("resume") < w.order.index("release")
    if silenced:
        assert w.order.index("silence") < w.order.index("release")
    if end is not stopped:
        await w.service.stop()
        assert w.sound.released == ["i1"]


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
    assert w.sound.released == ["i1"]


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
    assert w.sound.released == [] and "unduck" not in w.order
    gate.set()
    await ending
    await settle()
    assert w.order[-3:] == ["unduck", "resume", "release"]
    assert w.sound.released == ["i1"]
