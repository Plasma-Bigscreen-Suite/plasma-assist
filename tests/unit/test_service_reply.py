"""The service with fakes: the microphone open only while a turn takes audio, a press of the button
by state, and a question asked back answered with a press."""

import asyncio

from plasma_assist.core.settings import Settings
from tests.fakes import World, settle

STARTED = {"conversation_id": "c1", "runner_data": {"stt_binary_handler_id": 1}}
FIRST, SECOND = b"\x01\x00" * 8, b"\x02\x00" * 8


def intent(text: str, question: bool) -> dict:
    return {
        "intent_output": {
            "response": {"speech": {"plain": {"speech": text}}, "response_type": "action_done"},
            "conversation_id": "c1",
            "continue_conversation": question,
        }
    }


async def world(settings: Settings | None = None) -> World:
    w = World(settings, detector=False)
    await w.start()
    return w


async def listening(w: World, source: str = "remote"):
    reply = await w.execute("toggle", source=source)
    assert reply["result"] == {"action": "activate"}
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    await settle()
    assert w.state == "listening"
    return run


async def answered(w: World, question: bool = True):
    """A turn answered with speech; the answer is being spoken."""
    run = await listening(w)
    run.emit("stt-vad-end", {"timestamp": 1})
    await settle()
    run.emit("stt-end", {"stt_output": {"text": "turn on the light"}})
    run.emit("intent-end", intent("Which room?" if question else "Done", question))
    run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/q.mp3"}})
    await settle()
    return run


async def test_the_microphone_is_closed_while_thinking_and_answering():
    w = await world()
    assert not w.capture.running
    run = await listening(w)
    assert w.capture.running and w.capture.starts == 1
    run.emit("stt-vad-end", {"timestamp": 1})
    await settle()
    assert w.state == "processing"
    assert not w.capture.running
    run.emit("intent-end", intent("Done", False))
    run.emit("tts-end", {"tts_output": {"url": "/x"}})
    run.emit("run-end")
    await settle()
    assert w.state == "executing"
    assert not w.capture.running
    w.player.finish()
    await w.clock.advance(10)
    assert w.state == "idle"
    assert w.capture.starts == 1


async def test_a_press_while_listening_sends_what_was_heard():
    w = await world()
    run = await listening(w)
    await w.audio(FIRST)
    reply = await w.execute("toggle", source="remote")
    assert reply["result"] == {"action": "send"}
    assert run.ended == 1
    assert not run.cancelled
    assert w.state == "processing"
    assert b"".join(run.audio) == FIRST


async def test_a_press_before_the_run_started_sends_once_it_does():
    w = await world()
    await w.execute("prepare")
    await w.audio(FIRST)
    assert (await w.execute("toggle"))["result"] == {"action": "activate"}
    await w.audio(SECOND)
    assert (await w.execute("toggle"))["result"] == {"action": "send"}
    assert not w.capture.running
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    assert b"".join(run.audio) == FIRST + SECOND
    assert run.ended == 1
    assert w.state == "processing"


async def test_a_press_while_thinking_starts_over_on_that_press():
    w = await world()
    run = await listening(w)
    await w.execute("toggle")
    await settle()
    assert w.state == "processing" and not w.capture.running
    before = list(w.order)
    assert (await w.execute("toggle"))["result"] == {"action": "restart"}
    await settle()
    assert run.cancelled
    assert w.state == "wake"
    assert w.capture.running and w.capture.starts == 2
    assert w.ha.requests[-1]["conversation_id"] is None
    assert w.order == before  # nothing given back and taken again in between


async def test_a_press_while_speaking_silences_it_and_listens_afresh_for_a_new_request():
    w = await world()
    first = await answered(w)
    assert w.player.played == [b"ID3 answer"]
    assert not w.capture.running
    before = list(w.order)
    reply = await w.execute("toggle", source="remote")
    assert reply["result"] == {"action": "restart"}
    await settle()
    assert w.player.stops == 1
    assert first.cancelled
    assert w.state == "wake"
    assert w.capture.running and w.capture.starts == 2  # opened again, not kept open
    assert w.ha.requests[-1]["conversation_id"] is None  # a new request, not a reply
    # What the old turn still sends changes nothing that is seen or heard.
    shown = (list(w.publisher.responses), list(w.publisher.transcripts), list(w.player.played))
    first.emit("stt-end", {"stt_output": {"text": "old words"}})
    first.emit("intent-end", intent("Old answer. Anything else?", True))
    first.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/old.mp3"}})
    first.emit("run-end")
    await settle()
    assert (w.publisher.responses, w.publisher.transcripts, w.player.played) == shown
    assert w.ha.fetched == ["/api/tts_proxy/q.mp3"]
    assert (w.state, len(w.ha.runs)) == ("wake", 2)
    # Stopped speaking only: the players stay paused and the sound ducked.
    assert w.order[len(before) :] == []
    second = w.ha.runs[-1]
    second.emit("run-start", STARTED)
    await settle()
    await w.audio(FIRST)
    assert second.audio == [FIRST]
    second.emit("intent-end", intent("Done", False))
    second.emit("run-end")
    await settle()
    await w.clock.advance(20)
    assert w.state == "idle"
    assert w.order[-2:] == ["unduck", "resume"]
    assert w.order.count("pause") == 1


async def test_a_press_while_speaking_when_no_turn_could_start_stops_it():
    w = await world()
    await answered(w)
    w.ha.connected = False
    assert (await w.execute("toggle"))["result"] == {"action": "cancel"}
    assert w.state == "idle"
    assert len(w.ha.runs) == 1


async def test_a_question_asked_back_waits_for_a_press_then_continues_the_conversation():
    w = await world(Settings(follow_up="press", reply_window=20))
    run = await answered(w)
    run.emit("run-end")
    await settle()
    w.player.finish()
    await w.clock.advance(10)
    assert w.state == "idle"
    assert w.publisher.awaiting == [True]
    state = w.service.get_state()
    assert (state["awaiting_reply"], state["conversation"]) == (True, True)
    # One exchange: the players stay paused and other sound ducked while the question waits.
    assert w.order[2:] == ["pause", "duck", "speech", "speech done"]
    assert not w.capture.running
    # The press answers: prepare and toggle, as the remote sends them.
    await w.execute("prepare")
    assert (await w.execute("toggle", source="remote"))["result"] == {"action": "activate"}
    assert w.ha.requests[-1]["conversation_id"] == "c1"
    await settle()
    assert w.order[2:] == ["pause", "duck", "speech", "speech done"]  # not paused a second time
    second = w.ha.runs[-1]
    second.emit("run-start", STARTED)
    second.emit("stt-vad-end", {"timestamp": 1})
    second.emit("intent-end", intent("Done", False))
    second.emit("run-end")
    await settle()
    await w.clock.advance(20)
    assert w.state == "idle"
    assert w.order[2:] == ["pause", "duck", "speech", "speech done", "unduck", "resume"]
    assert w.publisher.awaiting == [True, False]
    assert w.service.get_state()["awaiting_reply"] is False


async def test_the_wait_for_a_press_ends_after_the_reply_window():
    w = await world(Settings(follow_up="press", reply_window=20))
    run = await answered(w)
    run.emit("run-end")
    await settle()
    w.player.finish()
    await w.clock.advance(10)
    assert w.publisher.awaiting == [True]
    assert "resume" not in w.order
    await w.clock.advance(20)
    assert w.publisher.awaiting == [True, False]
    assert w.service.get_state()["awaiting_reply"] is False
    assert w.service.get_state()["conversation"] is True
    assert w.order[-2:] == ["unduck", "resume"]
    assert w.order.count("resume") == 1


async def test_automatic_follow_up_listens_again_with_a_fresh_microphone():
    w = await world(Settings(follow_up="auto"))
    run = await answered(w)
    run.emit("run-end")
    await settle()
    # Closed while the question is spoken; opened afresh the moment it ends.
    assert not w.capture.running and w.capture.starts == 1
    w.player.finish()
    await settle()
    assert w.state == "wake"
    assert w.capture.running and w.capture.starts == 2
    assert w.ha.requests[-1]["conversation_id"] == "c1"
    assert w.publisher.awaiting == []
    assert "resume" not in w.order  # one exchange


async def test_a_follow_up_nobody_answers_closes_the_microphone_and_ends():
    w = await world()
    run = await answered(w)
    run.emit("run-end")
    await settle()
    w.player.finish()
    await settle()
    second = w.ha.runs[-1]
    second.emit("run-start", STARTED)
    await settle()
    assert w.state == "listening" and w.capture.running
    await w.clock.advance(14)
    assert w.state == "listening"
    await w.clock.advance(1.5)
    assert w.state == "idle"
    assert second.cancelled and second.ended == 0  # nothing was sent as a command
    assert not w.capture.running
    assert w.order[-2:] == ["unduck", "resume"]
    assert w.service.get_state()["last_outcome"] == "done"
    await w.clock.advance(120)
    assert len(w.ha.runs) == 2 and not w.capture.running


async def test_a_press_during_a_follow_up_closes_the_microphone_before_the_new_turn_uses_it():
    w = await world()
    run = await answered(w)
    run.emit("run-end")
    await settle()
    w.player.finish()
    await settle()
    second = w.ha.runs[-1]
    second.emit("run-start", STARTED)
    await settle()
    assert w.capture.running and w.capture.starts == 2
    w.capture.emit(FIRST)  # heard by the old stream, not yet handed on
    assert (await w.execute("toggle"))["result"] == {"action": "restart"}
    await settle()
    assert second.cancelled
    # A new stream, and nothing the old one heard in the new turn.
    assert w.capture.running and w.capture.starts == 3
    third = w.ha.runs[-1]
    assert w.ha.requests[-1]["conversation_id"] is None
    third.emit("run-start", STARTED)
    await settle()
    await w.audio(SECOND)
    assert third.audio == [SECOND]


async def test_muting_during_the_question_means_no_follow_up():
    w = await world()
    run = await answered(w)
    run.emit("run-end")
    await settle()
    assert (await w.execute("set_muted", muted=True))["ok"]
    await settle()
    w.player.finish()
    await w.clock.advance(60)
    assert w.state == "idle"
    assert len(w.ha.runs) == 1 and w.capture.starts == 1


async def test_a_dismissed_turn_opens_nothing_when_its_speech_and_run_end():
    w = await world()
    run = await answered(w)
    assert (await w.execute("cancel"))["ok"]
    await settle()
    assert w.state == "idle" and w.player.stops == 1
    run.emit("run-end")
    w.player.finish()
    await w.clock.advance(60)
    assert len(w.ha.runs) == 1 and w.capture.starts == 1 and not w.capture.running


async def test_cancel_dismisses_a_question_asked_back_and_ends_the_conversation():
    w = await world(Settings(follow_up="press"))
    run = await answered(w)
    run.emit("run-end")
    await settle()
    w.player.finish()
    await w.clock.advance(10)
    assert w.service.get_state()["awaiting_reply"] is True
    order, changes = list(w.order), w.publisher.changes
    assert "resume" not in order
    reply = await w.execute("cancel")
    assert reply["result"] == {"action": "dismissed"}
    await settle()
    assert w.order == [*order, "unduck", "resume"]  # the exchange is over
    assert w.publisher.awaiting == [True, False]
    assert w.publisher.changes > changes
    state = w.service.get_state()
    assert (state["awaiting_reply"], state["conversation"], state["state"]) == (False, False, "idle")
    order = list(w.order)
    # Nothing left to dismiss: a no-op, as before.
    assert (await w.execute("cancel"))["result"] == {}
    assert w.publisher.awaiting == [True, False]
    assert w.order == order  # nothing given back a second time
    # The next tap starts a new conversation.
    assert (await w.execute("toggle"))["result"] == {"action": "activate"}
    assert w.ha.requests[-1]["conversation_id"] is None


async def test_cancel_during_a_turn_still_cancels_it():
    w = await world()
    await listening(w)
    assert (await w.execute("cancel"))["result"] == {}
    assert w.state == "idle"
    assert w.service.session.last_outcome == "cancelled"


async def test_stopping_while_a_question_waits_gives_way_back():
    w = await world(Settings(follow_up="press"))
    run = await answered(w)
    run.emit("run-end")
    await settle()
    w.player.finish()
    await w.clock.advance(10)
    assert w.service.session.awaiting_reply
    assert "resume" not in w.order
    await w.service.stop()
    assert w.order[-2:] == ["unduck", "resume"]


async def test_an_answer_still_downloading_when_interrupted_is_never_played():
    w = await world()
    w.ha.fetch_gate = asyncio.Event()
    await answered(w, question=False)
    assert w.ha.fetched and not w.player.played
    reply = await w.execute("toggle")
    assert reply["ok"]
    await settle()
    w.ha.fetch_gate.set()
    await settle()
    assert w.player.played == []


async def test_a_question_that_could_not_be_spoken_never_opens_the_microphone():
    w = await world(Settings(follow_up="auto"))
    w.player.failure = RuntimeError("pw-play stopped (exit code 1)")
    run = await answered(w)
    run.emit("run-end")
    await settle()
    assert w.publisher.playbacks == ["failed"]
    assert w.publisher.responses[-1] == "Which room?"  # still there to be read
    await w.clock.advance(30)
    assert w.state == "idle"
    assert w.capture.starts == 1 and not w.capture.running
    assert len(w.ha.runs) == 1
    assert w.service.get_state()["awaiting_reply"] is False
