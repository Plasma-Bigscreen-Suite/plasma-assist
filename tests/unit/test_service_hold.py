"""The service with fakes for every port: the remote's assistant button. A press toggles, a hold
is push-to-talk, and `prepare` at the moment the button goes down keeps the first word."""

import pytest

from plasma_assist.core.session import MIN_HOLD
from plasma_assist.core.settings import Settings
from plasma_assist.service import PREPARE_HOLD
from tests.fakes import World, settle

STARTED = {"conversation_id": "c1", "runner_data": {"stt_binary_handler_id": 1}}
FIRST, SECOND, THIRD = b"\x01\x00" * 8, b"\x02\x00" * 8, b"\x03\x00" * 8


async def world(settings: Settings | None = None, **kwargs) -> World:
    w = World(settings, **kwargs)
    await w.start()
    return w


async def test_toggle_starts_a_turn_when_idle_and_sends_it_while_listening():
    w = await world()
    reply = await w.execute("toggle", source="remote")
    assert reply["result"] == {"action": "activate"}
    assert w.state == "wake"
    assert w.service.get_state()["mode"] == "listen"
    assert "hold" not in w.ha.requests[0]
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    reply = await w.execute("toggle")
    assert reply["result"] == {"action": "send"}
    assert w.state == "processing"
    assert w.ha.runs[0].ended == 1
    assert not w.ha.runs[0].cancelled


async def test_toggle_is_refused_like_activate():
    w = World()
    w.ha.connected = False
    await w.start()
    reply = await w.execute("toggle")
    assert reply["error"]["code"] == "unavailable"
    assert w.ha.pokes == 1
    assert w.state == "idle"


async def test_a_hold_streams_until_finish_without_end_of_speech():
    w = await world()
    assert (await w.execute("activate", mode="hold"))["ok"]
    assert w.state == "wake"
    assert w.publisher.modes == ["hold"]
    assert w.service.get_state()["mode"] == "hold"
    await w.audio(FIRST)
    assert w.ha.runs == []  # nothing goes anywhere during the shortest hold
    await w.clock.advance(MIN_HOLD)
    (run,) = w.ha.runs
    assert w.ha.requests[0]["hold"] is True
    run.emit("run-start", STARTED)
    await settle()
    assert w.state == "listening"
    await w.audio(SECOND)
    run.emit("stt-vad-end", {"timestamp": 1})  # a pause: the held turn goes on
    await settle()
    await w.audio(THIRD)
    assert run.audio == [FIRST, SECOND, THIRD]
    assert run.ended == 0
    await w.clock.advance(5)  # listen_timeout does not apply either: max_hold does
    reply = await w.execute("finish")
    assert reply["result"] == {"finished": "sent"}
    assert run.ended == 1
    assert w.state == "processing"
    assert not w.capture.running  # nothing more is heard
    assert run.audio == [FIRST, SECOND, THIRD]


async def test_a_brush_of_the_button_sends_nothing():
    w = await world()
    await w.execute("activate", mode="hold")
    await w.audio(FIRST)
    await w.clock.advance(MIN_HOLD / 2)
    assert (await w.execute("finish"))["result"] == {"finished": "too_short"}
    assert w.state == "idle"
    assert w.ha.requests == [] and w.ha.audio == b""
    assert w.service.session.last_outcome == "cancelled"
    assert w.publisher.modes == ["hold", ""]
    await w.clock.advance(1)
    assert w.ha.requests == []


async def test_finish_with_nothing_held_is_harmless():
    w = await world()
    assert (await w.execute("finish"))["result"] == {"finished": "nothing"}
    await w.execute("activate")
    assert (await w.execute("finish"))["result"] == {"finished": "nothing"}
    assert w.state == "wake"


async def test_let_go_before_home_assistant_started_the_run():
    w = await world()
    await w.execute("activate", mode="hold")
    await w.audio(FIRST)
    await w.clock.advance(MIN_HOLD)
    await w.audio(SECOND)
    assert (await w.execute("finish"))["result"] == {"finished": "sent"}
    assert not w.capture.running  # let go: nothing more is heard
    (run,) = w.ha.runs
    run.emit("run-start", STARTED)
    await settle()
    assert run.audio == [FIRST + SECOND]
    assert run.ended == 1
    assert w.state == "processing"


async def test_a_hold_ends_by_itself_after_max_hold():
    w = await world(Settings(max_hold=5.0))
    await w.execute("activate", mode="hold")
    await w.clock.advance(MIN_HOLD)
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    await w.clock.advance(4.0)
    assert w.ha.runs[0].ended == 0
    await w.clock.advance(1.0)
    assert w.ha.runs[0].ended == 1
    assert w.state == "processing"
    assert (await w.execute("finish"))["result"] == {"finished": "nothing"}


async def test_the_program_that_holds_going_away_finishes_the_turn():
    w = await world()
    reply = await w.service.execute('{"id": "h1", "command": "activate", "mode": "hold"}', caller=":1.7")
    assert '"ok": true' in reply
    await w.clock.advance(MIN_HOLD)
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    w.service.caller_gone(":1.9")  # someone else
    assert run.ended == 0
    w.service.caller_gone(":1.7")
    await settle()
    assert run.ended == 1
    assert w.state == "processing"
    w.service.caller_gone(":1.7")  # a second time: nothing more
    await settle()
    assert run.ended == 1


async def test_a_holder_that_was_already_gone_finishes_at_once():
    w = await world()
    w.service.caller_gone(":1.8")
    await w.service.execute('{"id": "h2", "command": "activate", "mode": "hold"}', caller=":1.8")
    await settle()
    # Gone before the shortest hold: a brush, so nothing is sent.
    assert w.state == "idle"
    assert w.ha.requests == []


async def test_prepare_keeps_what_was_said_before_the_hold_started():
    w = await world()
    assert not w.capture.running
    assert (await w.execute("prepare"))["result"] == {"prepared": True}
    assert w.capture.running
    assert w.state == "idle"
    await w.audio(FIRST)  # the first word, before the remote's hold time is up
    await w.clock.advance(0.6)
    await w.execute("activate", mode="hold")
    await w.audio(SECOND)
    await w.clock.advance(MIN_HOLD)
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    await w.audio(THIRD)
    assert b"".join(run.audio) == FIRST + SECOND + THIRD
    assert w.ha.audio.startswith(FIRST)


async def test_prepare_then_a_press_keeps_it_for_the_ordinary_turn():
    w = await world()
    await w.execute("prepare")
    await w.audio(FIRST)
    await w.clock.advance(0.2)
    assert (await w.execute("toggle"))["result"] == {"action": "activate"}
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    await w.audio(SECOND)
    assert b"".join(run.audio) == FIRST + SECOND


async def test_prepare_ends_by_itself_and_forgets():
    w = await world()
    await w.execute("prepare")
    await w.audio(FIRST)
    await w.execute("prepare")  # pressed again: starts afresh
    await w.audio(SECOND)
    await w.clock.advance(PREPARE_HOLD)
    await settle()
    assert not w.capture.running
    assert w.service._prepared_until is None
    await w.execute("activate", mode="hold")
    await w.clock.advance(MIN_HOLD)
    w.ha.runs[0].emit("run-start", STARTED)
    await settle()
    assert w.ha.audio == b""


async def test_prepare_does_nothing_during_a_turn():
    w = await world()
    await w.execute("activate")
    assert (await w.execute("prepare"))["result"] == {"prepared": False}


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (lambda w: setattr(w.lock, "locked", True), "locked"),
        (lambda w: setattr(w.ha, "connected", False), "unavailable"),
    ],
)
async def test_prepare_is_refused_where_a_turn_could_not_start(setup, code):
    w = World()
    setup(w)
    await w.start()
    reply = await w.execute("prepare")
    assert reply["error"]["code"] == code
    assert not w.capture.running


async def test_muting_or_locking_ends_prepare():
    w = await world()
    await w.execute("prepare")
    await w.audio(FIRST)
    await w.execute("set_muted", muted=True)
    assert w.service._prepared_until is None
    await w.execute("set_muted", muted=False)
    await w.execute("prepare")
    await w.lock.set(True)
    await settle()
    assert w.service._prepared_until is None
    assert not w.capture.running


async def test_capabilities_name_the_button_commands():
    w = await world()
    assert w.service.get_state()["capabilities"] == [
        "activate",
        "prepare",
        "toggle",
        "back",
        "cancel",
        "expand",
        "finish",
        "get_state",
        "set_muted",
        "set_wake_word",
    ]
    assert w.service.get_state()["mode"] is None


async def test_audio_kept_while_starting_goes_before_the_end_of_an_ordinary_turn():
    w = await world()
    await w.execute("activate")
    await w.audio(FIRST)
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    run.emit("stt-vad-end", {"timestamp": 1})  # before any audio was sent
    await settle()
    assert run.audio == [FIRST]
    assert run.ended == 1
