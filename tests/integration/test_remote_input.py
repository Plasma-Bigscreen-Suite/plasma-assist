"""Turns from Couchloom Cast against the real service, on a private bus: every flow of
tests/fixtures/input/flows with the fake Home Assistant (as a program) and a fake Couchloom Cast.
The television has no microphone in any of them."""

import asyncio
import json
import os
import re
import socket
from pathlib import Path

import pytest
from dbus_next.aio import MessageBus

from plasma_assist.adapters.homeassistant import Client
from plasma_assist.adapters.input_stream import StreamInput
from plasma_assist.core import credentials
from tests.component.test_lock import NAME as SCREENSAVER
from tests.component.test_lock import PATH as SCREENSAVER_PATH
from tests.component.test_lock import FakeScreenSaver
from tests.fake_cast import FakeCast
from tests.fake_ha import Behaviour, FakeHomeAssistant
from tests.fake_mpris import PREFIX, serve
from tests.fakes import World
from tests.helpers import until
from tests.input_fixtures import FLOWS, load


@pytest.fixture
async def cast(harness):
    fake = await FakeCast().connect()
    yield fake
    fake.close()


@pytest.fixture
async def screensaver():
    bus = await MessageBus().connect()
    fake = FakeScreenSaver(active=False)
    bus.export(SCREENSAVER_PATH, fake)
    await bus.request_name(SCREENSAVER)
    yield fake
    bus.disconnect()
    await bus.wait_for_disconnect()


async def begin(harness, scenario, **settings) -> None:
    await harness.home_assistant(**scenario)
    harness.credentials(harness.url)
    harness.pw(volumes={}, nodes=[], sources=[])  # no microphone at all
    harness.settings(**settings)
    await harness.start()


def private(value) -> set[str]:
    """Every word a flow must not leave in the log."""
    found = set()
    if isinstance(value, dict):
        for name, item in value.items():
            if name in ("text", "transcript", "response", "answer", "conversation", "conversation_id"):
                found |= {item} if isinstance(item, str) and item else set()
            else:
                found |= private(item)
    elif isinstance(value, list):
        for item in value:
            found |= private(item)
    return found


@pytest.mark.parametrize("name", FLOWS)
async def test_a_flow(harness, cast, screensaver, name):
    flow = load(f"flows/{name}")
    await begin(harness, flow["home_assistant"])
    assert (await cast.state())["microphone"]["available"] is False
    cast.heard.clear()
    request = stream = reply = None
    sent = b""
    for step in flow["steps"]:
        if "open" in step:
            request = step["open"]
            reply, stream = await cast.open(request)
        elif "reply" in step:
            assert reply == {"id": request["id"], "ok": True, "result": step["reply"]}
        elif "audio_bytes" in step:
            sent += await stream.audio(step["audio_bytes"])
        elif "bytes" in step:
            await stream.send(bytes.fromhex(step["bytes"]))
        elif "command" in step:
            assert "ok" in await cast.execute(step["command"])
        elif "locked" in step:
            screensaver.active = step["locked"]
            screensaver.ActiveChanged()
        elif step["from"] == "cast" and "message" in step:
            await stream.message(step["message"])
        elif "message" in step:
            assert await stream.read() == step["message"], step
        elif step["from"] == "assist":
            assert await stream.read() is None
        else:
            stream.close()
    if name == "gone-listening":
        state = await cast.until(lambda s: s["state"] == "idle", what="the turn to be cancelled")
        assert state["last_outcome"] == "cancelled"
        assert set(harness.fake()["ended"].values()) <= {0}
    if name == "gone-after-end":
        await cast.until(lambda s: s["last_outcome"] == "done", what="the turn to finish")
        assert list(harness.fake()["ended"].values()) == [1]
        assert ("Response", ["Turned off the light"]) in cast.heard
    if name in ("listen", "hold", "silent-audio"):
        (run,) = harness.fake()["runs"]
        assert harness.run_audio(run["id"]) == sent
    if request["destination"] == "silent":
        await cast.until(lambda s: not s["remote_input"]["busy"], what="the silent turn to end")
        assert {member for member, _ in cast.heard} == {"StateChanged"}
        assert harness.stubs("pw-play") == []
    else:
        assert ("PropertiesChanged", {"Origin": "Pixel 8"}) in cast.heard
        if name != "take-over":  # there, without a microphone, no turn follows either
            await cast.until(lambda s: s["state"] == "idle", what="the end of the turn", limit=25)
    assert (await cast.state())["conversation"] is False
    await harness.stop()
    log = harness.service_log()
    assert len(re.findall("from cast: ", log)) == 1
    assert request["id"] in log
    for words in private(flow):
        assert words not in log


async def test_a_typed_request_is_a_run_that_starts_at_the_agent(harness, cast):
    await begin(harness, {"conversation": "01JG"}, tts=False)
    _, stream = await cast.open({**load("open-text"), "conversation_id": "01JE"})
    (*_, result) = await stream.rest()
    assert (result["conversation_id"], result["spoken"]) == ("01JE", "none")
    (run,) = harness.fake()["runs"]
    assert (run["start_stage"], run["end_stage"]) == ("intent", "intent")
    assert run["input"] == {"text": "turn off the hallway light"}
    assert run["conversation_id"] == "01JE"
    await cast.state()  # the signals sent before the answer have arrived now
    assert ("Transcript", ["turn off the hallway light", True]) in cast.heard
    await harness.stop()


async def test_who_is_refused(harness, cast, screensaver):
    await begin(harness, {"hold": True})
    stranger = await FakeCast().connect(own=False)
    try:
        reply, stream = await stranger.open(load("open-text"))
        assert reply["error"]["code"] == load("open-untrusted")["error"]["code"]
        assert await stream.read() is None
    finally:
        stranger.close()
    reply, stream = await cast.open(load("invalid/mode-tap"))
    assert reply["error"]["code"] == "invalid_request"
    assert await stream.read() is None

    reply, first = await cast.open(load("open-audio-hold"))
    assert reply["ok"]
    assert (await cast.state())["remote_input"]["busy"] is True
    for name in ("open-audio-listen", "open-silent"):
        reply, second = await cast.open(load(name))
        assert reply["error"]["code"] == load("open-busy")["error"]["code"]
        assert await second.read() is None
    screensaver.active = True
    screensaver.ActiveChanged()
    assert await first.rest() == [{"type": "cancelled", "reason": "locked"}]
    reply, _ = await cast.open(load("open-text"))
    assert reply["error"]["code"] == load("open-locked")["error"]["code"]
    remote_input = (await cast.state())["remote_input"]
    assert (remote_input["audio"], remote_input["text"], remote_input["busy"]) == (False, False, False)
    await harness.stop()


async def test_without_home_assistant(harness, cast):
    harness.pw(volumes={}, nodes=[], sources=[])
    await harness.start(connected=False)
    reply, stream = await cast.open(load("open-text"))
    assert reply["error"]["code"] == load("open-unavailable")["error"]["code"]
    assert await stream.read() is None
    await harness.stop()


async def test_a_stop_tells_the_caller(harness, cast):
    await begin(harness, {"hold": True})
    _, stream = await cast.open(load("open-audio-hold"))
    await stream.audio(640)
    await harness.stop()
    assert await stream.rest() == [{"type": "cancelled", "reason": "shutdown"}]


async def test_a_full_start_buffer_and_live_audio_do_not_end_the_turn(harness, cast):
    """Two seconds at once, then live frames while Home Assistant takes 2.7 s to start the run."""
    await begin(harness, {"start_delay": 2.7})
    _, stream = await cast.open(load("open-audio-hold"))
    sent = await stream.audio(64000)
    began = asyncio.get_running_loop().time()
    for number in range(150):  # three seconds, in step with the clock
        sent += await stream.audio(640)
        await asyncio.sleep(max(0.0, began + 0.02 * (number + 1) - asyncio.get_running_loop().time()))
    await stream.message({"type": "end"})
    assert (await stream.rest())[-1]["type"] == "result"
    (run,) = harness.fake()["runs"]
    assert harness.run_audio(run["id"]) == sent
    await harness.stop()


@pytest.mark.parametrize("name", ["open-audio-hold", "open-text"])
@pytest.mark.parametrize("call", ["Pause", "Next"])
async def test_a_request_about_what_plays_finds_it_playing(harness, cast, name, call):
    """The agent acts only on a player that plays, as Home Assistant's own does. What it did stays:
    a film paused by the request is not played again when the turn ends."""
    bus, film = await serve("Sendspin.integration")
    try:
        await begin(harness, {"media_player": f"{PREFIX}Sendspin.integration", "media_call": call})
        _, stream = await cast.open(load(name))
        if name == "open-audio-hold":
            await stream.audio(6400)
            await stream.message({"type": "end"})
        assert (await stream.rest())[-1]["response"] == "Turned on the lights"
        await cast.until(lambda s: s["state"] == "idle", what="the end of the turn", limit=25)
        assert await harness.stop() == 0
        assert film.called == [call]
        assert film.status == ("Paused" if call == "Pause" else "Playing")
        assert len(harness.stubs("pw-play")) == 1
    finally:
        bus.disconnect()


async def test_cancelled_turns_leave_no_task_behind():
    """The service with the real client, in this process: phones and the television, over and over."""
    fake = FakeHomeAssistant(Behaviour(token="t" * 40, hold=True))
    await fake.start()
    target = credentials.target(fake.url)
    client = Client(lambda: (target, "t" * 40))
    serving = asyncio.create_task(client.serve())
    await until(lambda: client.connected)
    w = World()
    w.service.ha = client
    await w.service.start()

    async def turn(begin) -> None:
        runs = len(fake.received.runs)
        await begin()
        await until(lambda: len(fake.received.runs) > runs)
        await w.execute("cancel")

    def phone(name):
        async def begin() -> None:
            ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            with ours:
                reply = await w.service.remote.open(json.dumps(load(name)), StreamInput(theirs.detach()), yes)
            assert json.loads(reply)["ok"], reply

        return begin

    async def yes() -> bool:
        return True

    async def button() -> None:
        assert (await w.execute("activate"))["ok"]

    try:
        kinds = (phone("open-text"), phone("open-silent"), button)
        for begin in kinds:
            await turn(begin)
        await asyncio.sleep(0.2)
        before = len(asyncio.all_tasks())
        for _ in range(20):
            for begin in kinds:
                await turn(begin)
        await until(lambda: len(asyncio.all_tasks()) <= before)
    finally:
        await w.service.stop()
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)
        await fake.stop()


@pytest.mark.skipif(not Path("/proc/self/fd").exists(), reason="counts descriptors in /proc")
async def test_no_descriptor_stays_open(harness, cast):
    await begin(harness, {}, tts=False)

    def descriptors() -> int:
        return len(os.listdir(f"/proc/{harness.service.pid}/fd"))

    async def round_trip() -> None:
        for request in (load("open-silent"), load("invalid/no-mode")):
            _, stream = await cast.open(request)
            await stream.rest()
            stream.close()
        # Descriptors that belong to no turn: two in one Open, and one in a call that takes none.
        ours, theirs = os.pipe()
        for member, body, fds in (("Open", ["{}", 0], [ours, theirs]), ("Close", ["", 0], [ours])):
            await cast.call(member, "sh", body, fds, "org.bigscreen.Assist.Input")
        # Not a socket.
        reply = await cast.call("Open", "sh", ["{}", 0], [ours], "org.bigscreen.Assist.Input")
        assert "not a socket" in reply.body[0]
        os.close(ours)
        os.close(theirs)
        await cast.until(lambda s: not s["remote_input"]["busy"], what="the end")

    await round_trip()
    await asyncio.sleep(0.2)
    before = descriptors()
    for _ in range(5):
        await round_trip()
    await asyncio.sleep(0.2)
    assert descriptors() <= before
    await harness.stop()
