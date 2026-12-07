"""The service pauses the media players while a turn listens and answers, speaks the answer while
they are paused, and plays them again only after the answer was spoken and the volumes are back."""

import asyncio

from plasma_assist.core.settings import Settings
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
