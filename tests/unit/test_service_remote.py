"""The service with fakes for every port: turns from Couchloom Cast, and who gets the turn."""

import json

import pytest

from plasma_assist import remote_input
from plasma_assist.core.session import ERROR_HOLD, MIN_HOLD, START_TIMEOUT
from plasma_assist.core.settings import Settings
from tests.fakes import World, settle
from tests.input_fixtures import load

STARTED = {"conversation_id": "c1", "runner_data": {"stt_binary_handler_id": 1}}
TYPED = {"conversation_id": "c1", "runner_data": {"stt_binary_handler_id": None}}
PCM = b"\x01\x00" * 320
MIC = b"\x07\x00" * 320


class FakeStream:
    """The caller's stream, without a socket."""

    def __init__(self, broken: bool = False) -> None:
        self.events: list[dict] = []
        self.finished = False
        self.stopped = False
        self.broken = broken
        self.on_control = None

    async def start(self, on_audio, on_stop) -> None:
        if self.broken:
            raise OSError("gone")
        self.audio, self.gone = on_audio, on_stop

    async def stop(self) -> None:
        self.stopped = True

    def send(self, event) -> None:
        self.events.append(event)

    def finish(self) -> None:
        self.finished = True

    @property
    def last(self) -> dict:
        assert self.finished
        return self.events[-1]


def done(text="Done", action=True, ask=False, conversation="c9"):
    response = {
        "speech": {"plain": {"speech": text}},
        "response_type": "action_done" if action else "query_answer",
    }
    return {
        "intent_output": {
            "response": response,
            "conversation_id": conversation,
            "continue_conversation": ask,
        }
    }


async def world(settings: Settings | None = None, **kwargs) -> World:
    w = World(settings, **kwargs)
    await w.start()
    return w


async def yes() -> bool:
    return True


async def hand_over(w: World, name="open-audio-hold", stream=None, trusted=yes, **changes):
    stream = stream or FakeStream()
    raw = json.dumps({**load(name), **changes})
    reply = json.loads(await w.service.remote.open(raw, stream, trusted))
    await settle()
    return reply, stream


def published(w: World) -> tuple:
    p = w.publisher
    return tuple(
        map(tuple, (p.states, p.streams, p.levels, p.transcripts, p.responses, p.modes, p.awaiting))
    ) + tuple(map(tuple, (p.playbacks, p.presents, p.expansions, p.expandables, p.origins)))


def busy(w: World) -> bool:
    return w.service.get_state()["remote_input"]["busy"]


async def finish_run(w: World, stream: FakeStream, answer=None, start=STARTED) -> None:
    run = w.ha.runs[-1]
    run.emit("run-start", start)
    await settle()
    if start is STARTED:
        stream.audio(PCM)
        stream.on_control("end")
        await settle()
        run.emit("stt-end", {"stt_output": {"text": "turn it off"}})
    run.emit("intent-end", answer or done())
    run.emit("run-end")
    await settle()


async def test_a_phone_needs_no_microphone_of_the_television_and_no_unmuting():
    w = await world(Settings(muted=True), microphone=False)
    state = w.service.get_state()
    assert "activate" not in state["capabilities"]
    assert (state["remote_input"]["audio"], state["remote_input"]["text"]) == (True, True)
    reply, stream = await hand_over(w)
    assert reply["result"] == {"state": "listening"}
    assert w.state == "wake"
    assert w.publisher.origins == ["Pixel 8"]
    # The phone decided that its button is held: the run is asked for at once.
    assert w.ha.requests[0]["hold"] is True
    stream.audio(PCM)
    await finish_run(w, stream)
    assert w.ha.audio == PCM + PCM
    assert w.ha.runs[0].ended == 1
    assert w.publisher.levels
    assert not w.capture.running
    assert stream.last == {
        "type": "result",
        "transcript": "turn it off",
        "response": "Done",
        "action": True,
        "follow_up": False,
        "conversation_id": "c9",
        "spoken": "tv",
    }
    await w.clock.advance(20)
    assert w.state == "idle"
    assert w.publisher.origins == ["Pixel 8", ""]


async def test_the_answer_is_spoken_and_other_programs_give_way():
    w = await world()
    _, stream = await hand_over(w)
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "turn it off"}})
    run.emit("intent-end", done())
    run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/a.mp3"}})
    run.emit("run-end")
    await settle()
    assert stream.finished
    assert busy(w)  # still speaking
    assert (await hand_over(w))[0]["error"]["code"] == "busy"
    changes = w.publisher.changes
    w.player.finish()
    await settle()
    assert w.publisher.changes == changes + 1  # said as soon as it may
    # What plays goes on, turned down.
    assert w.order == ["recover volumes", "recover players", "duck", "speech", "speech done"]
    # Only shown now: the next request may take its place, and nothing plays in between.
    assert not busy(w)
    reply, _ = await hand_over(w)
    assert reply["ok"]
    assert w.service.session.last_outcome == "done"
    assert w.order[-1] == "speech done"
    await w.execute("cancel")
    await settle()
    assert w.order[-2:] == ["speech done", "unduck"]


async def test_a_silent_turn_changes_nothing_but_busy():
    w = await world()
    before, changes, state = published(w), w.publisher.changes, w.service.get_state()
    _, stream = await hand_over(w, "open-silent", conversation_id="c5")
    assert busy(w)
    assert w.publisher.changes == changes + 1
    during = w.service.get_state()
    during["remote_input"]["busy"] = False
    assert during == state
    assert w.ha.requests[0] == {
        "start": "intent",
        "end": "intent",
        "pipeline": None,
        "conversation_id": "c5",
        "phrase": None,
        "buffer": 0,
        "text": "turn off the hallway light",
    }
    await finish_run(w, stream, start=TYPED)
    assert stream.last["spoken"] == "none"
    assert stream.last["transcript"] == "turn off the hallway light"
    assert w.service.get_state() == state
    assert published(w) == before
    assert w.publisher.changes == changes + 2
    assert w.order == ["recover volumes", "recover players"]
    assert w.cards.asked == []


async def test_a_silent_turn_with_a_microphone_and_captions():
    w = await world(partials=True)
    before = published(w)
    assert w.service.get_state()["remote_input"]["live_transcription"] is True
    _, stream = await hand_over(w, destination="silent")
    await finish_run(w, stream)
    assert w.ha.audio == PCM
    assert w.ha.runs[0].ended == 1
    assert {"type": "transcript", "text": "\x01", "final": False} in stream.events
    assert stream.last["type"] == "result"
    assert published(w) == before


async def test_live_captions_of_a_turn_on_the_television():
    w = await world(partials=True)
    _, stream = await hand_over(w)
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    stream.audio(PCM)
    await settle()
    assert stream.events == [{"type": "transcript", "text": "\x01", "final": False}]
    assert w.publisher.transcripts == [("\x01", False)]


async def test_a_question_asked_back_opens_no_turn_and_the_conversations_stay_apart():
    w = await world(Settings(tts=False))
    await w.execute("activate")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "hello"}})
    run.emit("intent-end", done(conversation="mine"))
    run.emit("run-end")
    await settle()
    await w.clock.advance(20)
    _, stream = await hand_over(w, conversation_id="theirs")
    assert w.ha.requests[1]["conversation_id"] == "theirs"
    await finish_run(w, stream, done("Which one?", action=False, ask=True, conversation="theirs2"))
    assert (stream.last["follow_up"], stream.last["conversation_id"]) == (True, "theirs2")
    await w.clock.advance(20)
    assert w.state == "idle" and len(w.ha.runs) == 2
    assert w.service.get_state()["awaiting_reply"] is False
    await w.execute("activate")
    assert w.ha.requests[2]["conversation_id"] == "mine"


async def test_audio_waits_for_the_run_and_the_end_waits_for_the_audio():
    w = await world()
    _, stream = await hand_over(w)
    stream.audio(PCM)
    stream.on_control("end")
    stream.on_control("end")
    stream.audio(MIC)  # after the end: dropped
    await settle()
    assert w.ha.audio == b""
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    assert (w.ha.audio, w.ha.runs[0].ended) == (PCM, 1)
    assert stream.events == [{"type": "state", "state": "processing"}]


async def test_audio_that_was_on_its_way_when_home_assistant_heard_the_end_is_dropped():
    w = await world()
    _, stream = await hand_over(w, "open-audio-listen")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    stream.audio(PCM)
    stream.audio(PCM)
    w.service._apply(w.service.session.end_audio(w.clock()))
    stream.audio(PCM)
    await settle()
    assert w.ha.audio == b"" and run.ended == 1
    assert w.service.session.end_audio(w.clock()) == []


async def test_a_full_start_buffer_and_live_audio_fit_and_more_than_that_ends_the_turn():
    w = await world()
    _, stream = await hand_over(w)
    for _ in range(20):
        stream.audio(b"\x01\x00" * 1600)  # two seconds at once
    for _ in range(150):
        stream.audio(PCM)  # and three seconds of speech while Home Assistant starts the run
    await settle()
    assert w.state == "wake"
    assert not stream.finished
    stream.audio(PCM)
    await settle()
    assert stream.last["reason"] == "overflow"
    assert (stream.last["code"], stream.last["sent"]) == ("invalid_request", False)
    assert w.state == "error"
    assert remote_input.MAX_WAITING == 160000


@pytest.mark.parametrize("destination", ["tv", "silent"])
async def test_the_caller_cancels(destination):
    w = await world()
    _, stream = await hand_over(w, destination=destination)
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    stream.on_control("cancel")
    stream.on_control("cancel")
    await settle()
    assert stream.last == {"type": "cancelled", "reason": "caller"}
    assert w.ha.runs[0].cancelled
    assert w.state == "idle" and not busy(w)


@pytest.mark.parametrize("destination", ["tv", "silent"])
@pytest.mark.parametrize("command", ["cancel", "back"])
async def test_the_television_cancels(destination, command):
    w = await world()
    _, stream = await hand_over(w, destination=destination)
    reply = await w.execute(command)
    assert reply["result"] == ({} if command == "cancel" else {"action": "dismissed"})
    assert stream.last == {"type": "cancelled", "reason": "tv"}
    assert not busy(w)
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    assert w.ha.runs[0].cancelled  # it was still starting
    assert (await w.execute("back"))["result"] == {"action": "none"}


@pytest.mark.parametrize("destination", ["tv", "silent"])
async def test_the_button_takes_over(destination):
    w = await world()
    _, stream = await hand_over(w, destination=destination)
    assert (await w.execute("toggle"))["result"] == {"action": "activate"}
    assert stream.last == {"type": "cancelled", "reason": "tv"}
    assert w.state == "wake" and w.capture.running
    assert w.publisher.origins == (["Pixel 8", ""] if destination == "tv" else [])
    # Paused and ducked once, and not put back in between.
    way = ["duck", "pause"] if destination == "tv" else ["pause", "duck"]
    assert w.order == ["recover volumes", "recover players", *way]
    await w.execute("cancel")
    await settle()
    assert w.order[4:] == ["unduck", "resume"]


async def test_the_button_only_stops_a_phone_when_no_turn_can_start():
    w = await world(microphone=False)
    _, stream = await hand_over(w)
    assert (await w.execute("toggle"))["error"]["code"] == "unavailable"
    assert stream.last["reason"] == "tv"
    assert w.state == "idle"
    assert w.order[-2:] == ["duck", "unduck"]


@pytest.mark.parametrize("destination", ["tv", "silent"])
async def test_what_the_other_commands_do_during_a_phones_turn(destination):
    w = await world(Settings(wake_word_enabled=True))
    _, stream = await hand_over(w, destination=destination)
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    assert (await w.execute("activate"))["ok"]
    assert (await w.execute("prepare"))["result"] == {"prepared": False}
    assert (await w.execute("finish"))["result"] == {"finished": "nothing"}
    # The television's microphone, wake word included, is not listened to.
    await w.audio(b"WAKE" + MIC, MIC)
    assert w.detector.fed == []
    assert w.ha.audio == b""
    w.capture.fail("unplugged")
    await w.service.configure({"microphone": "other"})
    await w.execute("set_muted", muted=True)
    assert not stream.finished
    assert len(w.ha.runs) == 1


async def test_choosing_another_microphone_does_not_end_a_phones_turn():
    w = await world(Settings(wake_word_enabled=True))
    _, stream = await hand_over(w)
    assert w.capture.running
    await w.service.configure({"microphone": "other"})
    await settle()
    assert not stream.finished


async def test_a_phone_does_not_get_what_the_button_kept():
    w = await world()
    await w.service.execute('{"id": "h", "command": "activate", "mode": "hold"}', caller=":1.7")
    await w.execute("cancel")
    await w.execute("prepare")
    await w.audio(MIC)
    _, stream = await hand_over(w)
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    assert not w.capture.running
    assert w.ha.audio == b""
    w.service.caller_gone(":1.7")  # it held a button once: not this turn's
    await settle()
    assert w.ha.runs[0].ended == 0 and not stream.finished


@pytest.mark.parametrize("destination", ["tv", "silent"])
async def test_home_assistants_wake_word_gives_way_and_comes_back(destination):
    w = await world(Settings(wake_word_enabled=True, wake_word_mode="home_assistant"))
    await w.clock.advance(1)
    (wake,) = w.ha.runs
    wake.emit("run-start", STARTED)
    await settle()
    _, stream = await hand_over(w, destination=destination)
    assert wake.cancelled
    assert [r["start"] for r in w.ha.requests] == ["wake_word", "stt"]
    await w.clock.advance(1)
    assert len(w.ha.runs) == 2
    stream.on_control("cancel")
    await settle()
    assert [r["start"] for r in w.ha.requests] == ["wake_word", "stt", "wake_word"]


async def test_locking_ends_it_and_refuses_the_next():
    w = await world()
    _, stream = await hand_over(w)
    await w.lock.set(True)
    await settle()
    assert stream.last == {"type": "cancelled", "reason": "locked"}
    reply, refused = await hand_over(w)
    assert reply["error"]["code"] == "locked"
    assert refused.stopped and refused.events == []


@pytest.mark.parametrize("destination", ["tv", "silent"])
async def test_the_caller_goes_away_while_listening_or_after_the_end(destination):
    w = await world(Settings(tts=False))
    _, stream = await hand_over(w, destination=destination)
    stream.gone("closed")
    await settle()
    assert w.state == "idle" and not busy(w)
    assert w.service.remote.active is False
    _, stream = await hand_over(w, destination=destination)
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    await settle()
    stream.on_control("end")
    stream.gone("closed")
    await settle()
    run.emit("stt-end", {"stt_output": {"text": "turn it off"}})
    run.emit("intent-end", done())
    run.emit("run-end")
    await settle()
    assert stream.last["type"] == "result"
    assert not run.cancelled


async def test_a_stream_that_breaks_at_once_or_speaks_nonsense():
    w = await world()
    reply, stream = await hand_over(w, stream=FakeStream(broken=True))
    assert reply["ok"]
    assert stream.last["type"] == "cancelled"
    _, stream = await hand_over(w)
    stream.gone("malformed")
    assert stream.last == {"type": "cancelled", "reason": "caller"}
    stream.gone("closed")  # and then it closes: nothing more
    assert len(stream.events) == 1


@pytest.mark.parametrize("method", ["send", "finish"])
@pytest.mark.parametrize("destination", ["tv", "silent"])
async def test_a_stream_that_fails_keeps_nobody_waiting(destination, method, caplog):
    w = await world()
    stream = FakeStream()

    def fails(*_):
        raise RuntimeError("private words")

    setattr(stream, method, fails)
    await hand_over(w, stream=stream, destination=destination)
    assert busy(w)
    stream.on_control("cancel")
    await settle()
    assert not busy(w) and not w.service.remote.active
    assert "RuntimeError" in caplog.text and "private words" not in caplog.text
    reply, _ = await hand_over(w)
    assert reply["ok"]


@pytest.mark.parametrize(
    ("destination", "text", "code", "reason", "sent"),
    [
        ("tv", False, "stt-no-text-recognized", "no_speech", False),
        ("silent", False, "stt-stream-failed", "speech", False),
        ("silent", True, "intent-failed", "intent", True),
        ("tv", True, "connection-lost", "disconnected", True),
    ],
)
async def test_failures(destination, text, code, reason, sent):
    w = await world()
    name = "open-text" if text else "open-audio-hold"
    _, stream = await hand_over(w, name, destination=destination)
    w.ha.runs[0].emit("run-start", TYPED if text else STARTED)
    await settle()
    stream.on_control("end")
    await settle()
    w.ha.runs[0].emit("error", {"code": code, "message": "private words"})
    await settle()
    assert (stream.last["reason"], stream.last["sent"]) == (reason, sent)
    assert "private words" not in str(stream.events)
    assert not busy(w)  # an error only shown keeps nobody waiting
    assert w.state == ("error" if destination == "tv" else "idle")
    await w.clock.advance(ERROR_HOLD)
    assert w.state == "idle"


@pytest.mark.parametrize("name", ["open-text", "open-silent"])
@pytest.mark.parametrize(("code", "sent"), [("pipeline-not-found", False), ("connection-lost", True)])
async def test_a_run_that_is_refused(name, code, sent):
    w = await world()
    w.ha.refuse = code
    _, stream = await hand_over(w, name)
    assert (stream.last["type"], stream.last["sent"]) == ("error", sent)


async def test_the_connection_goes_while_audio_is_sent():
    w = await world()
    _, stream = await hand_over(w, destination="silent")
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()

    async def broken(pcm):
        raise ConnectionError

    w.ha.runs[0].send_audio = broken
    stream.audio(PCM)
    await settle()
    assert (stream.last["reason"], stream.last["sent"]) == ("disconnected", False)


async def test_home_assistant_never_answers_a_silent_turn():
    w = await world()
    _, stream = await hand_over(w, "open-silent")
    await w.clock.advance(START_TIMEOUT)
    assert (stream.last["reason"], stream.last["sent"]) == ("timeout", True)
    assert not busy(w)
    # The run that starts after all is stopped, and so is one that was still being asked for.
    assert w.ha.runs[0].cancelled


async def test_a_silent_run_that_starts_after_the_cancel_is_stopped():
    w = await world()
    stream = FakeStream()
    raw = json.dumps(load("open-silent"))
    await w.service.remote.open(raw, stream, yes)
    w.service.remote.cancel("tv")  # before Home Assistant was even asked
    await settle()
    assert w.ha.runs[0].cancelled


async def test_a_held_phone_ends_after_max_hold():
    w = await world(Settings(max_hold=5.0))
    _, stream = await hand_over(w, destination="silent")
    await w.clock.advance(MIN_HOLD)
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    await w.clock.advance(5)
    assert w.ha.runs[0].ended == 1
    assert stream.events == [{"type": "state", "state": "processing"}]


async def test_no_follow_up_turn_of_the_television_opens_during_a_silent_turn():
    w = await world(Settings(tts=False))
    await w.execute("activate")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "hello"}})
    run.emit("intent-end", done("Which one?", ask=True))
    run.emit("run-end")
    await settle()
    assert not busy(w)  # only shown
    reply, stream = await hand_over(w, "open-silent")
    assert reply["ok"]
    assert w.publisher.responses == ["Which one?"]
    await w.clock.advance(5)
    assert w.state == "idle"
    assert [r["start"] for r in w.ha.requests] == ["stt", "intent"]
    assert not stream.finished


async def test_open_is_refused_before_the_start_without_home_assistant_and_for_strangers():
    w = World()
    assert (await hand_over(w))[0]["error"]["code"] == "not_ready"
    await w.start()
    w.ha.connected = False
    reply, _ = await hand_over(w)
    assert (reply["id"], reply["error"]["code"]) == (load("open-audio-hold")["id"], "unavailable")
    assert w.ha.pokes == 1

    async def no() -> bool:
        return False

    async def gone() -> bool:
        raise ConnectionError("the bus went away with private words")

    assert (await hand_over(w, trusted=no))[0]["error"]["code"] == "untrusted"
    reply, stream = await hand_over(w, trusted=gone)
    assert reply["error"] == {"code": "internal", "message": "ConnectionError in Open"}
    assert stream.stopped


@pytest.mark.parametrize("destination", ["tv", "silent"])
async def test_a_stop_during_a_phones_turn(destination):
    w = await world()
    _, stream = await hand_over(w, destination=destination)
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    await w.service.stop()
    assert stream.last == {"type": "cancelled", "reason": "shutdown"}
    assert stream.stopped
    assert w.ha.runs[0].cancelled


async def test_the_session_has_nothing_to_hand_over_when_idle():
    w = await world()
    assert w.service.session.hand_over(0) == []
    assert w.service.session.showing is False
    assert w.service.session.progress is None


# With the bridge, which gives the sound output to a turn at the television.


async def spoken(w: World, stream: FakeStream) -> None:
    """The run of a phone's turn up to its answer, which is being spoken."""
    w.ha.runs[-1].emit("run-start", STARTED)
    w.ha.runs[-1].emit("stt-end", {"stt_output": {"text": "turn it off"}})
    w.ha.runs[-1].emit("intent-end", done())
    w.ha.runs[-1].emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/a.mp3"}})
    w.ha.runs[-1].emit("run-end")
    await settle()
    assert stream.last["type"] == "result"


async def test_a_phones_turn_does_not_ask_the_bridge_to_pause_what_plays():
    w = await world(sound=True)
    _, stream = await hand_over(w)
    await spoken(w, stream)
    w.player.finish()
    await w.clock.advance(20)
    assert w.state == "idle"
    assert w.sound.reasons == []
    assert w.order[2:] == ["duck", "speech", "speech done", "unduck"]


async def test_without_ducking_the_answer_waits_for_the_sound_output_and_gives_it_back():
    w = await world(Settings(ducking=False), sound=True)
    _, stream = await hand_over(w)
    assert w.sound.reasons == []  # not while the phone listens
    await spoken(w, stream)
    assert w.order[2:] == ["take", "pause", "speech"]
    w.player.finish()
    await w.clock.advance(20)
    assert w.order[2:] == ["take", "pause", "speech", "speech done", "resume", "release"]
    assert w.sound.active == []


async def test_a_phone_gives_back_the_sound_output_of_the_answer_it_replaces():
    w = await world(sound=True)
    await w.execute("activate")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "hello"}})
    run.emit("intent-end", done())
    run.emit("run-end")
    await settle()
    assert w.sound.active == ["i1"]
    reply, _ = await hand_over(w)
    assert reply["ok"]
    assert w.sound.active == [] and w.sound.released == ["i1"]
    assert w.order[2:] == ["take", "pause", "duck", "unduck", "resume", "release", "duck"]
    # The button takes over: the television's turn holds the sound output again, once.
    await w.execute("toggle")
    await settle()
    assert w.sound.active == ["i2"]
    await w.execute("cancel")
    await settle()
    assert w.sound.active == []


async def test_speech_that_fails_after_the_answer_leaves_the_phone_its_result():
    w = await world()
    _, stream = await hand_over(w)
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    run.emit("stt-end", {"stt_output": {"text": "turn it off"}})
    run.emit("intent-end", done())
    run.emit("error", {"code": "tts-failed", "message": "private words"})
    await settle()
    assert stream.last["type"] == "result"
    assert w.state == "executing" and not busy(w)
    await w.clock.advance(20)
    assert w.state == "idle" and w.order[2:] == ["duck", "unduck"]
