"""The service with fakes for every port: a turn started by the button (or the command line)."""

import itertools
import json

import pytest

from plasma_assist.core.settings import Settings
from tests.fakes import World, settle

STARTED = {"conversation_id": "c1", "runner_data": {"stt_binary_handler_id": 1}}
INTENT = {
    "intent_output": {
        "response": {"speech": {"plain": {"speech": "Turned on the lights"}}, "response_type": "action_done"},
        "conversation_id": "c1",
        "continue_conversation": False,
    }
}


async def world(settings: Settings | None = None, **kwargs) -> World:
    w = World(settings, **kwargs)
    await w.start()
    return w


async def test_activate_runs_one_turn():
    w = await world()
    assert w.overlay.appearance == Settings().appearance()
    assert w.ducker.log == ["recover"]
    assert (await w.execute("activate", source="remote"))["ok"]
    assert w.state == "wake"
    assert w.capture.running
    await w.audio(b"\x01\x00" * 10, b"\x02\x00" * 10)  # before run-start: kept, in order
    (run,) = w.ha.runs
    assert w.ha.requests == [
        {"start": "stt", "end": "tts", "pipeline": None, "conversation_id": None, "phrase": None, "buffer": 0}
    ]
    run.emit("run-start", STARTED)
    await settle()
    assert w.state == "listening"
    await w.audio(b"\x03\x00" * 10)
    assert run.audio == [b"\x01\x00" * 10 + b"\x02\x00" * 10, b"\x03\x00" * 10]
    run.emit("stt-vad-end", {"timestamp": 1})
    run.emit("stt-end", {"stt_output": {"text": "turn on the lights"}})
    run.emit("intent-end", INTENT)
    run.emit("tts-end", {"tts_output": {"url": "/api/tts_proxy/x"}})
    run.emit("run-end")
    await settle()
    assert not w.capture.running  # after the end of speech: nothing more is heard
    assert run.ended == 1
    assert len(run.audio) == 2
    assert w.publisher.transcripts == [("turn on the lights", True)]
    assert w.publisher.responses == ["Turned on the lights"]
    assert w.state == "executing"
    assert w.ha.fetched == ["/api/tts_proxy/x"]
    assert w.player.played == [b"ID3 answer"]
    w.player.finish()
    await w.clock.advance(10)
    assert w.state == "idle"
    assert w.publisher.states == ["idle", "wake", "listening", "processing", "executing", "idle"]
    assert w.ducker.log == ["recover", ("duck", 0.3), "restore"]
    assert not w.capture.running  # the wake word is off: the microphone closes again


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (lambda w: setattr(w.lock, "locked", True), "locked"),
        (lambda w: w.service._save(Settings(muted=True)), "unavailable"),
        (lambda w: setattr(w, "microphone", False), "unavailable"),
        (lambda w: setattr(w.ha, "configured", False), "unavailable"),
        (lambda w: setattr(w.ha, "connected", False), "unavailable"),
    ],
)
async def test_activate_refusals(setup, code):
    w = World()
    setup(w)
    await w.start()
    reply = await w.execute("activate")
    assert reply["error"]["code"] == code
    assert not w.capture.running
    assert w.ha.runs == []


async def test_activate_pokes_a_disconnected_client():
    w = await world()
    w.ha.connected = False
    await w.execute("activate")
    assert w.ha.pokes == 1


async def test_activate_twice_is_one_run():
    w = await world()
    await w.execute("activate")
    await w.execute("activate")
    assert len(w.ha.runs) == 1


async def test_repeated_id_returns_the_first_reply():
    w = await world()
    first = await w.execute("activate", request_id="press")
    await w.execute("cancel")
    second = await w.execute("activate", request_id="press")
    assert first == second
    assert len(w.ha.runs) == 1
    assert w.state == "idle"


async def test_busy_while_a_command_is_carried_out():
    w = await world()
    w.service._busy = True
    reply = await w.execute("cancel")
    assert reply["error"]["code"] == "busy"
    assert (await w.execute("get_state"))["ok"]


async def test_bad_requests():
    w = await world()
    reply = json.loads(await w.service.execute("not json"))
    assert reply["error"]["code"] == "invalid_request"


async def test_cancel_mid_turn():
    w = await world()
    await w.execute("activate")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    await w.execute("cancel")
    assert run.cancelled
    assert w.state == "idle"
    assert not w.capture.running
    assert w.publisher.responses == []


async def test_cancel_while_home_assistant_starts_the_run():
    w = await world()
    gate = __import__("asyncio").Event()
    original = w.ha.run

    async def slow(*args, **kwargs):
        await gate.wait()
        return await original(*args, **kwargs)

    w.ha.run = slow
    await w.execute("activate")
    await w.execute("cancel")
    gate.set()
    await settle()
    assert w.ha.runs[0].cancelled


async def test_home_assistant_lost_mid_turn():
    w = await world()
    await w.execute("activate")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    run.emit("error", {"code": "connection-lost", "message": "the connection closed"})
    await settle()
    assert w.state == "error"
    assert w.publisher.responses == ["The connection to Home Assistant was lost."]
    await w.clock.advance(3.9)
    assert w.state == "error"
    await w.clock.advance(0.2)
    assert w.state == "idle"


async def test_home_assistant_refuses_the_run():
    w = await world()
    w.ha.refuse = "pipeline-not-found"
    await w.execute("activate")
    assert w.state == "error"
    assert w.publisher.responses == ["The voice pipeline does not exist in Home Assistant."]


async def test_sending_fails_mid_turn():
    w = await world()
    await w.execute("activate")
    run = w.ha.runs[0]

    async def broken(pcm):
        raise RuntimeError("gone")

    run.send_audio = broken
    run.emit("run-start", STARTED)
    await settle()
    await w.audio(b"\x00\x00")
    assert w.state == "error"


async def test_capture_stops_mid_turn():
    w = await world()
    await w.execute("activate")
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    w.capture.fail("pw-record stopped (exit code 1)")
    await settle()
    assert w.state == "error"
    assert w.publisher.responses == ["The microphone is not available."]
    assert w.service.get_state()["microphone"]["available"] is False
    await w.clock.advance(5)
    assert w.state == "idle"
    checks = w.presence_checks
    await w.execute("activate")
    assert w.presence_checks == checks + 1
    assert w.state == "wake"


async def test_capture_stops_while_idle():
    w = await world(Settings(wake_word_enabled=True))
    w.capture.fail("unplugged")
    await settle()
    assert w.service.get_state()["microphone"]["available"] is False
    assert w.state == "idle"


async def test_level_is_published_only_while_listening_and_at_most_25_hz():
    w = await world()
    await w.execute("activate")
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    for _ in range(10):
        await w.audio(b"\x00\x40" * 320)
        w.clock.now += 0.01
    assert 2 <= len(w.publisher.levels) <= 4
    times = [when for when, _ in w.publisher.levels]
    assert all(b - a >= 0.039 for a, b in itertools.pairwise(times))
    await w.execute("cancel")
    count = len(w.publisher.levels)
    w.clock.now += 1
    assert w.capture.running is False
    assert len(w.publisher.levels) == count


async def test_get_state_shape():
    w = await world()
    await w.execute("activate")
    w.ha.runs[0].emit("run-start", STARTED)
    w.ha.runs[0].emit("stt-end", {"stt_output": {"text": "secret words"}})
    await settle()
    state = (await w.execute("get_state"))["result"]
    assert set(state) == {
        "protocol",
        "component",
        "version",
        "ready",
        "state",
        "capabilities",
        "wake_word",
        "microphone",
        "home_assistant",
        "pipeline",
        "conversation",
        "partial_transcription",
        "last_outcome",
        "mode",
        "awaiting_reply",
        "presented",
        "expanded",
        "expandable",
        "remote_input",
        "features",
        "sound",
        "unavailable",
    }
    assert state["state"] == "processing"
    assert (state["presented"], state["expanded"], state["expandable"]) == (True, None, None)
    assert state["mode"] == "listen"
    assert state["ready"] is True
    assert "secret" not in json.dumps(state)
    assert "http" not in json.dumps(state)


async def test_set_muted_stops_capture():
    w = await world(Settings(wake_word_enabled=True))
    assert w.capture.running
    await w.execute("activate")
    assert (await w.execute("set_muted", muted=True))["result"] == {"muted": True}
    assert not w.capture.running
    assert w.state == "idle"
    assert w.store.settings.muted
    assert (await w.execute("activate"))["error"]["code"] == "unavailable"
    await w.execute("set_muted", muted=False)
    assert w.capture.running


async def test_internal_error_names_no_secret():
    w = await world()

    async def broken(arguments):
        raise RuntimeError("token abcdef")

    w.service._command_cancel = broken
    reply = await w.execute("cancel")
    assert reply["error"] == {"code": "internal", "message": "RuntimeError in cancel"}


async def test_tts_off_asks_for_intent_end_stage():
    w = await world(Settings(tts=False))
    await w.execute("activate")
    assert w.ha.requests[0]["end"] == "intent"


async def test_playback_failure_still_ends_the_turn():
    w = await world()

    async def broken(path):
        raise RuntimeError("404")

    w.ha.fetch = broken
    await w.execute("activate")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    run.emit("intent-end", INTENT)
    run.emit("tts-end", {"tts_output": {"url": "/x"}})
    run.emit("run-end")
    await settle()
    await w.clock.advance(10)
    assert w.state == "idle"


async def test_stop_puts_everything_back():
    w = await world()
    await w.execute("activate")
    await w.service.stop()
    assert w.ha.runs[0].cancelled
    assert not w.capture.running
    assert w.overlay.stopped
    assert w.ducker.log[-1] == "restore"


async def test_lock_and_home_assistant_changes_are_published():
    w = await world()
    changes = w.publisher.changes
    w.service.on_home_assistant_changed()
    assert w.publisher.changes == changes + 1


async def test_last_outcome_is_reported():
    w = await world()
    assert w.service.get_state()["last_outcome"] is None
    await w.execute("activate")
    seen = []
    w.publisher.state = lambda state: seen.append((state, w.service.get_state()["last_outcome"]))
    await w.execute("cancel")
    assert seen == [("idle", "cancelled")]
