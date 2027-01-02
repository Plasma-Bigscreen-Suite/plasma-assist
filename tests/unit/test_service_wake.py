"""The service and the wake word (local and Home Assistant's), captions, the lock, set_wake_word."""

from plasma_assist.core.settings import Settings
from tests.fakes import FakeDetector, World, settle
from tests.unit.test_service_turn import INTENT, STARTED

LOCAL = Settings(wake_word_enabled=True)
REMOTE = Settings(wake_word_enabled=True, wake_word_mode="home_assistant")
DETECTED = {
    "wake_word_output": {"wake_word_id": "okay_nabu", "wake_word_phrase": "Okay Nabu", "timestamp": 1}
}


def chunk(number: int, wake: bool = False) -> bytes:
    """20 ms of 'audio' that says which chunk it is."""
    return (b"WAKE" if wake else b"NUMB") + number.to_bytes(4, "big") + bytes(632)


def numbers(audio: bytes) -> list[int]:
    return [int.from_bytes(audio[i + 4 : i + 8], "big") for i in range(0, len(audio), 640)]


async def world(settings=LOCAL, **kwargs) -> World:
    w = World(settings, **kwargs)
    await w.start()
    return w


async def test_nothing_leaves_the_device_before_the_wake_word():
    w = await world()
    assert w.capture.running
    await w.audio(*[chunk(i) for i in range(500)])  # 10 s
    assert w.ha.requests == []
    assert w.ha.audio == b""
    assert True not in w.publisher.streams
    assert len(w.detector.fed) == 500


async def test_wake_word_and_command_in_one_breath():
    w = await world()
    await w.audio(*[chunk(i) for i in range(30)], chunk(30, wake=True))
    assert w.state == "wake"
    assert w.ha.requests[0]["phrase"] == "Okay Nabu"
    await w.audio(chunk(31), chunk(32))
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    await w.audio(chunk(33))
    # 200 ms before the end of the detecting chunk (10 chunks, that one included), then all after.
    assert numbers(b"".join(run.audio)) == list(range(21, 34))


async def test_own_voice_cannot_wake():
    w = await world()
    await w.audio(chunk(0, wake=True))
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    run.emit("intent-end", INTENT)
    run.emit("tts-end", {"tts_output": {"url": "/x"}})
    await settle()
    assert w.state == "executing"
    w.detector.log.clear()
    await w.audio(chunk(1, wake=True), chunk(2))  # the assistant's own voice
    await w.execute("cancel")
    await w.audio(chunk(3, wake=True))  # its echo, within the quiet window
    assert w.detector.log == []
    assert w.state == "idle"
    await w.clock.advance(0.8)
    await w.audio(chunk(4))
    assert w.detector.log == ["reset", "feed"]


async def test_home_assistant_wake_mode_streams_and_says_so():
    w = await world(REMOTE)
    (run,) = w.ha.runs
    assert w.ha.requests[0] == {
        "start": "wake_word",
        "end": "tts",
        "pipeline": None,
        "conversation_id": None,
        "phrase": None,
        "buffer": 0.2,
    }
    run.emit("run-start", STARTED)
    await settle()
    assert w.publisher.streams[-1] is True
    assert w.state == "idle"
    await w.audio(chunk(0))
    run.emit("wake_word-end", DETECTED)
    await settle()
    assert w.state == "listening"
    await w.audio(chunk(1))
    assert len(w.ha.runs) == 1
    assert numbers(b"".join(run.audio)) == [0, 1]
    run.emit("stt-vad-end", {})
    await settle()
    assert run.ended == 1
    assert w.detector.fed == []  # Home Assistant listens; the local detector does not


async def test_wake_run_restarts_with_backoff(caplog):
    w = await world(REMOTE)
    w.ha.runs[0].emit("wake_word-end", {"wake_word_output": {}})
    w.ha.runs[0].emit("run-end")
    await settle()
    assert w.clock.sleeping == [1.0]
    await w.clock.advance(1.0)
    assert len(w.ha.runs) == 2
    w.ha.refuse = "unavailable"
    w.ha.runs[1].emit("error", {"code": "timeout", "message": ""})
    delays = []
    for _ in range(3):
        await settle()
        delays.append(w.clock.sleeping[0])
        await w.clock.advance(delays[-1])
    assert delays == [2.0, 5.0, 10.0]
    w.ha.refuse = "wake-engine-missing"
    await w.clock.advance(30)
    assert w.clock.sleeping == []
    assert w.service.get_state()["wake_word"]["enabled"] is False
    assert caplog.text.count("cannot detect a wake word") == 1


async def test_wake_word_heard_while_a_turn_is_running_is_ignored():
    w = await world(REMOTE)
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    w.service.session.state = "processing"  # as if a turn were in progress
    run.emit("wake_word-end", DETECTED)
    await settle()
    w.service.session.state = "idle"
    assert w.service.session.turn is None


async def test_button_during_wake_mode_swaps_runs():
    w = await world(REMOTE)
    wake = w.ha.runs[0]
    wake.emit("run-start", STARTED)
    await settle()
    await w.audio(chunk(0), chunk(1))
    await w.execute("activate")
    assert wake.cancelled
    turn = w.ha.runs[1]
    assert w.ha.requests[1]["start"] == "stt"
    await w.audio(chunk(2))
    turn.emit("run-start", STARTED)
    await settle()
    await w.audio(chunk(3))
    assert numbers(b"".join(wake.audio)) == [0, 1]
    assert numbers(b"".join(turn.audio)) == [2, 3]


async def test_wake_mode_closes_without_a_connection():
    w = await world(REMOTE)
    assert w.ha.runs
    w.ha.connected = False
    w.service.on_home_assistant_changed()
    await settle()
    assert w.ha.runs[0].cancelled
    assert not w.capture.running


async def test_duplicate_wake_up_is_silent():
    w = await world()
    await w.audio(chunk(0, wake=True))
    w.ha.runs[0].emit("run-start", STARTED)
    w.ha.runs[0].emit(
        "error", {"code": "duplicate_wake_up_detected", "message": "Duplicate wake-up detected"}
    )
    await settle()
    assert w.state == "idle"
    assert w.publisher.responses == []


async def test_captions_are_provisional_and_replaced():
    w = await world(Settings(), partials=True)
    await w.execute("activate")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    await w.audio(b"t" + bytes(639), b"u" + bytes(639))
    assert w.publisher.transcripts == [("t", False), ("tu", False)]
    run.emit("stt-end", {"stt_output": {"text": "turn on"}})
    await settle()
    assert not w.capture.running
    assert w.publisher.transcripts[-1] == ("turn on", True)
    assert w.service.get_state()["partial_transcription"] is True


async def test_captions_off_never_feeds_the_engine():
    w = await world(Settings(captions=False), partials=True)
    await w.execute("activate")
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    await w.audio(b"t" + bytes(639))
    assert w.partials.heard == ""
    assert w.publisher.transcripts == []


async def test_lock_cancels_and_closes_the_microphone():
    w = await world()
    await w.execute("activate")
    await w.lock.set(True)
    await settle()
    assert w.state == "idle"
    assert w.ha.runs[0].cancelled
    assert not w.capture.running
    assert (await w.execute("activate"))["error"]["code"] == "locked"


async def test_unlock_reopens_for_the_wake_word():
    w = World(LOCAL)
    w.lock.locked = True
    await w.start()
    assert not w.capture.running
    await w.lock.set(False)
    await settle()
    assert w.capture.running


async def test_set_wake_word():
    w = await world(Settings())
    reply = await w.execute("set_wake_word", enabled=True, mode="local")
    assert reply["result"] == {"enabled": True, "mode": "local", "phrases": ["Okay Nabu"]}
    assert w.store.settings.wake_word_enabled
    assert w.capture.running
    reply = await w.execute("set_wake_word", enabled=True, mode="off")
    assert reply["error"]["code"] == "invalid_request"
    reply = await w.execute("set_wake_word", enabled=False, mode="home_assistant")
    assert reply["result"] == {"enabled": False, "mode": "off", "phrases": []}
    assert w.store.settings.wake_word_mode == "local"  # disabling keeps the stored mode
    reply = await w.execute("set_wake_word", enabled=True, mode="home_assistant")
    assert reply["result"]["mode"] == "home_assistant"


async def test_set_wake_word_local_without_the_extra():
    w = await world(Settings(), detector=False)
    reply = await w.execute("set_wake_word", enabled=True)
    assert reply["error"]["code"] == "unsupported"
    assert reply["error"]["message"] == "the local wake word needs the wakeword extra"
    assert not w.store.settings.wake_word_enabled


async def test_why_a_recogniser_cannot_be_used_is_in_the_state():
    w = World(LOCAL, detector=False)
    w.detector_fails = w.partials_fail = "bad_model"
    await w.start()
    await w.audio(chunk(0))
    state = w.service.get_state()
    assert state["unavailable"] == {"wake_word": "bad_model", "captions": "bad_model"}
    assert state["wake_word"]["mode"] == "off" and state["partial_transcription"] is False
    reply = await w.execute("set_wake_word", enabled=True)
    assert reply["error"]["message"] == "the local wake word cannot be used here (bad_model)"
    # Another phrase has another model: when that works, nothing is missing any more.
    w.detector = FakeDetector()
    await w.service.configure({"wake_word_model": "alexa"})
    state = w.service.get_state()
    assert state["unavailable"] == {"captions": "bad_model"} and state["wake_word"]["mode"] == "local"


async def test_why_there_is_no_overlay_is_in_the_state():
    w = World(LOCAL)
    await w.start()
    assert w.service.get_state()["unavailable"] == {}
    before = w.publisher.changes
    w.overlay.fail("libQt6Core.so.6 is not installed")
    assert w.service.get_state()["unavailable"] == {"overlay": "libQt6Core.so.6 is not installed"}
    assert w.publisher.changes == before + 1  # the settings window reads it again
    w.overlay.fail(None)
    assert w.service.get_state()["unavailable"] == {}


async def test_local_mode_without_the_extra_does_nothing():
    w = await world(LOCAL, detector=False)
    await w.audio(chunk(0, wake=True))
    assert w.ha.runs == []
    # And it says so: nothing listens for the wake word, whatever the settings (which are kept) want.
    assert w.service.get_state()["wake_word"] == {"enabled": False, "mode": "off", "phrases": []}
    await settle()
    assert not w.capture.running
    assert w.store.settings.wake_word_enabled and w.store.settings.wake_word_mode == "local"
    assert (await w.execute("activate"))["ok"]


async def test_a_detection_that_cannot_start_a_turn():
    w = await world()
    w.ha.connected = False
    await w.audio(chunk(0, wake=True))
    assert w.ha.runs == []
    assert w.state == "idle"


async def test_the_wake_run_opens_again_once_the_television_is_known():
    # Home Assistant's wake run carries the whole turn: one opened before the television's device
    # was known would set no timers for it.
    w = await world(REMOTE)
    (first,) = w.ha.runs
    first.emit("run-start", STARTED)
    await settle()
    w.ha.device_id = "4f1d0c3a9b8e4d7f8a6b5c4d3e2f1a0b"
    w.service.on_home_assistant_changed()
    await settle()
    assert first.cancelled
    assert len(w.ha.runs) == 2 and w.ha.requests[-1]["start"] == "wake_word"
    # Known already: left open.
    w.ha.runs[-1].emit("run-start", STARTED)
    await settle()
    w.service.on_home_assistant_changed()
    await settle()
    assert len(w.ha.runs) == 2 and not w.ha.runs[-1].cancelled
