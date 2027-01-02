"""The WebSocket client against the fake Home Assistant (tests/fake_ha.py) on 127.0.0.1."""

import asyncio
import json
import logging

import aiohttp
import pytest
from aiohttp import web

from plasma_assist.adapters import homeassistant
from plasma_assist.adapters.homeassistant import Client, HomeAssistantError, Run, _Connection
from plasma_assist.core import credentials
from tests.fake_ha import STREAMED_BODY, TTS_BODY, Behaviour, FakeHomeAssistant
from tests.helpers import fast, until

TOKEN = "t" * 40


@pytest.fixture
async def fake():
    server = FakeHomeAssistant(Behaviour(token=TOKEN))
    await server.start()
    yield server
    await server.stop()


def client_for(url, token=TOKEN, **kwargs):
    target = credentials.target(url)
    changes = []
    client = Client(lambda: (target, token), sleep=fast, on_change=lambda: changes.append(1), **kwargs)
    client.changes = changes
    return client


@pytest.fixture
async def connected(fake):
    client = client_for(fake.url)
    task = asyncio.create_task(client.serve())
    await until(lambda: client.connected)
    yield client
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def collect(run: Run):
    return [(kind, data) async for kind, data in run.events()]


async def test_connects_and_authenticates(fake, connected, caplog):
    assert connected.configured
    assert connected.version == "2026.12.0"
    assert connected.changes  # configured and connected were announced
    assert fake.received.auths == 1


async def test_a_full_voice_run(fake, connected):
    fake.behaviour.vad_bytes = 6400
    run = await connected.run("stt", "tts", conversation_id="01c")
    events = run.events()
    kind, _ = await anext(events)
    assert kind == "run-start"
    assert run.handler_id == 1
    for _ in range(4):
        await run.send_audio(b"\x01\x00" * 800)
    await run.send_audio(b"")  # nothing to send
    rest = [kind async for kind, _ in events]
    assert rest[:3] == ["stt-start", "stt-vad-start", "stt-vad-end"]
    assert rest[-4:] == ["intent-end", "tts-start", "tts-end", "run-end"]
    assert bytes(fake.received.audio[run.id]) == b"\x01\x00" * 3200
    assert run.frames_sent == 4
    assert fake.received.runs == [
        {
            "type": "assist_pipeline/run",
            "start_stage": "stt",
            "end_stage": "tts",
            "input": {"sample_rate": 16000},
            "conversation_id": "01c",
        }
    ]
    # After the end nothing more goes out, and the end frame is never sent twice.
    await run.end_audio()
    await run.send_audio(b"\x00\x00")
    assert fake.received.stray_frames == 0
    assert run.id not in fake.received.ended
    assert await connected.fetch("/api/tts_proxy/abcdefghijklmnopqrstuv.mp3") == TTS_BODY


async def test_the_end_frame_is_sent_once(fake, connected):
    fake.behaviour.vad_bytes = 10**9
    run = await connected.run("stt", "tts")
    events = run.events()
    await anext(events)
    await run.send_audio(b"\x00\x00" * 10)
    await run.end_audio()
    await run.end_audio()
    kinds = [kind async for kind, _ in events]
    assert "stt-vad-end" not in kinds
    assert kinds[-1] == "run-end"
    assert fake.received.ended == {run.id: 1}


async def test_audio_before_run_start_is_not_sent(fake, connected):
    run = Run(connected, connected._connection, 99)
    await run.send_audio(b"\x00\x00")
    await run.end_audio()
    assert run.frames_sent == 0


async def test_streamed_answer_and_pipeline_by_name(fake, connected):
    fake.behaviour.deltas = ["Turned ", "on"]
    fake.behaviour.vad_bytes = 2
    run = await connected.run("stt", "tts", pipeline="Kitchen")
    await anext(run.events())
    await run.send_audio(b"\x00\x00")
    progress = [data for kind, data in await collect(run) if kind == "intent-progress"]
    assert [item["chat_log_delta"] for item in progress] == [
        {"role": "assistant"},
        {"content": "Turned "},
        {"content": "on"},
    ]
    assert fake.received.runs[-1]["pipeline"] == "01kitchen"
    assert await connected.pipeline_id("01default") == "01default"
    assert await connected.pipelines() == (fake.behaviour.pipelines, "01default")
    with pytest.raises(HomeAssistantError) as error:
        await connected.run("stt", "tts", pipeline="Garage")
    assert error.value.code == "pipeline-not-found"


async def test_a_refused_run(fake, connected):
    fake.behaviour.refuse = "stt-provider-missing"
    with pytest.raises(HomeAssistantError) as error:
        await connected.run("stt", "tts")
    assert error.value.code == "stt-provider-missing"
    assert connected._connection.runs == {}


async def test_an_error_event_ends_the_run(fake, connected):
    fake.behaviour.error = "stt-stream-failed"
    run = await connected.run("stt", "tts")
    events = await collect(run)
    assert [kind for kind, _ in events] == ["run-start", "error"]
    assert events[-1][1]["code"] == "stt-stream-failed"
    assert run.finished


async def test_wake_word_run(fake, connected):
    fake.behaviour.wake_after_bytes = 4
    fake.behaviour.vad_bytes = 4
    run = await connected.run("wake_word", "tts", buffer_seconds=0.2)
    events = run.events()
    assert (await anext(events))[0] == "run-start"
    assert (await anext(events))[0] == "wake_word-start"
    await run.send_audio(b"\x00" * 4)
    assert (await anext(events)) == (
        "wake_word-end",
        {
            "wake_word_output": {
                "wake_word_id": "okay_nabu",
                "wake_word_phrase": "Okay Nabu",
                "timestamp": 500,
            }
        },
    )
    await run.send_audio(b"\x00" * 4)
    assert [kind async for kind, _ in events][-1] == "run-end"
    sent = fake.received.runs[-1]
    assert sent["input"] == {"sample_rate": 16000, "timeout": 0, "audio_seconds_to_buffer": 0.2}
    assert sent["timeout"] == homeassistant.WAKE_RUN_TIMEOUT


async def test_cancel_mid_run(fake, connected):
    fake.behaviour.hold = True
    fake.behaviour.vad_bytes = 2
    run = await connected.run("stt", "tts")
    await anext(run.events())
    await run.send_audio(b"\x00\x00")
    await until(lambda: fake.received.audio)
    await run.cancel()
    await run.cancel()
    assert run.finished
    assert fake.received.unsubscribed == [run.id]
    await run.send_audio(b"\x00\x00")
    assert len(fake.received.audio[run.id]) == 2


async def test_who_follows_a_cancelled_run_is_let_go(fake, connected):
    fake.behaviour.hold = True
    run = await connected.run("intent", "intent", text="turn off the light")
    following = asyncio.create_task(collect(run))
    await until(lambda: fake.received.runs)
    await run.cancel()
    assert (await asyncio.wait_for(following, 5))[-1] == ("run-end", None)


async def test_cancel_after_home_assistant_ended_the_run(fake, connected, caplog):
    fake.behaviour.vad_bytes = 2
    run = await connected.run("stt", "tts")
    await anext(run.events())
    await run.send_audio(b"\x00\x00")
    await collect(run)
    run.finished = False  # as if the run-end had not arrived yet
    with caplog.at_level(logging.DEBUG, "plasma_assist.adapters.homeassistant"):
        await run.cancel()
    assert "not_found" in caplog.text


async def test_connection_lost_mid_run_and_reconnect(fake, connected, caplog):
    fake.behaviour.drop_after_bytes = 2
    fake.behaviour.vad_bytes = 100
    run = await connected.run("stt", "tts")
    await anext(run.events())
    await run.send_audio(b"\x00\x00")
    kinds = [(kind, data) async for kind, data in run.events()]
    assert kinds[-1] == ("error", {"code": "connection-lost", "message": "the connection closed"})
    await until(lambda: fake.received.auths == 2 and connected.connected)
    # The old run is gone with its connection: cancelling it sends nothing and raises nothing.
    run.finished = False
    with caplog.at_level(logging.DEBUG, "plasma_assist.adapters.homeassistant"):
        await run.cancel()
    assert "connection-lost" in caplog.text
    fake.behaviour.drop_after_bytes = None
    fake.behaviour.vad_bytes = 2
    again = await connected.run("stt", "tts")
    await anext(again.events())
    await again.send_audio(b"\x00\x00")
    assert (await collect(again))[-1][0] == "run-end"


async def test_home_assistant_restarts(fake, connected):
    await fake.drop()
    await until(lambda: fake.received.auths == 2 and connected.connected)


async def test_auth_invalid_is_not_retried(fake, caplog):
    sleeps = []

    async def counting(seconds):
        sleeps.append(seconds)
        await asyncio.sleep(0.005)

    stamp = ["mtime 1"]
    target = credentials.target(fake.url)
    client = Client(lambda: (target, "x" * 40), sleep=counting, stamp=lambda: stamp[0])
    task = asyncio.create_task(client.serve())
    await until(lambda: len(sleeps) >= 10)
    assert fake.received.auths == 1
    assert client.last_error == "auth-invalid"
    assert not client.connected
    assert "x" * 40 not in caplog.text
    client.poke()
    await until(lambda: fake.received.auths == 2)
    await asyncio.sleep(0.1)
    assert fake.received.auths == 2
    stamp[0] = "mtime 2"  # the credentials file was written again
    await until(lambda: fake.received.auths == 3)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_run_sends_the_wake_word_phrase(fake, connected):
    await connected.run("stt", "tts", wake_word_phrase="Okay Nabu")
    assert fake.received.runs[0]["input"] == {"sample_rate": 16000, "wake_word_phrase": "Okay Nabu"}


async def test_pipeline_timeout_order(fake, connected):
    fake.behaviour.timeout_after = True
    fake.behaviour.vad_bytes = 2
    run = await connected.run("stt", "tts")
    await anext(run.events())
    await run.send_audio(b"\x00\x00")
    kinds = [kind for kind, _ in await collect(run)]
    assert kinds[-1] == "run-end"
    assert "error" not in kinds


async def test_not_configured_then_configured(fake):
    found = []
    client = Client(lambda: found[0] if found else None, sleep=fast)
    task = asyncio.create_task(client.serve())
    await asyncio.sleep(0.02)
    assert not client.configured
    with pytest.raises(HomeAssistantError) as error:
        await client.run("stt", "tts")
    assert error.value.code == "not-configured"
    found.append((credentials.target(fake.url), TOKEN))
    client.poke()
    await until(lambda: client.connected)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert not client.connected


async def test_unreachable(caplog):
    client = client_for("http://127.0.0.1:9")
    task = asyncio.create_task(client.serve())
    await until(lambda: client.last_error == "unavailable")
    with pytest.raises(HomeAssistantError) as error:
        await client.pipelines()
    assert error.value.code == "unavailable"
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_plain_connections_only_inside_the_home(fake):
    async def public(_host):
        return ["93.184.216.34"]

    async def broken(_host):
        raise OSError("no such name")

    for resolver, code in ((public, "insecure"), (broken, "unavailable")):
        client = client_for("http://ha.example:8123", resolver=resolver)
        task = asyncio.create_task(client.serve())
        await until(lambda c=client, k=code: c.last_error == k)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_plain_name_resolving_to_loopback_is_allowed(fake, caplog):
    async def loopback(_host):
        return ["127.0.0.1"]

    client = client_for(f"http://localhost:{fake.port}", resolver=loopback)
    task = asyncio.create_task(client.serve())
    await until(lambda: client.connected)
    assert "not encrypted" in caplog.text
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_resolve_really_resolves():
    assert "127.0.0.1" in await homeassistant.resolve("localhost")


async def test_fetch_rules(fake, connected):
    base = fake.url
    assert await connected.fetch(f"{base}/api/tts_proxy/x.mp3") == TTS_BODY
    for path, code in (
        ("//evil/x", "untrusted"),
        ("https://evil/x", "untrusted"),
        ("/api/tts_proxy/x.wav", "unavailable"),
    ):
        with pytest.raises(HomeAssistantError) as error:
            await connected.fetch(path)
        assert error.value.code == code
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(homeassistant, "MAX_FETCH", 4)
        with pytest.raises(HomeAssistantError) as error:
            await connected.fetch("/api/tts_proxy/x.mp3")
        assert "too large" in error.value.message
    await fake.stop()
    with pytest.raises(HomeAssistantError) as error:
        await connected.fetch("/api/tts_proxy/x.mp3")
    assert error.value.code == "unavailable"
    with pytest.raises(HomeAssistantError):
        await client_for(base).fetch("/x")


async def test_fetch_reads_a_streamed_answer_to_its_end(connected):
    # Home Assistant streams spoken answers in pieces: the whole file is played, not the first one.
    assert await connected.fetch("/api/tts_proxy/streamed-answer.mp3") == STREAMED_BODY


async def test_fetch_refuses_a_streamed_answer_that_grows_too_large(connected):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(homeassistant, "MAX_FETCH", len(STREAMED_BODY) - 1)
        with pytest.raises(HomeAssistantError) as error:
            await connected.fetch("/api/tts_proxy/streamed-answer.mp3")
    assert "too large" in error.value.message


async def serve_app(app):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"


async def test_fetch_does_not_follow_a_redirect_away_from_home_assistant():
    # Only Home Assistant's own address is trusted for the spoken answer: a redirect from there
    # to another server is not followed, so nothing from that server is ever played.
    fetched = []

    async def answer(request):
        fetched.append(request.path)
        return web.Response(body=b"from elsewhere", content_type="audio/mpeg")

    elsewhere = web.Application()
    elsewhere.router.add_get("/answer.mp3", answer)
    elsewhere_runner, elsewhere_url = await serve_app(elsewhere)

    async def websocket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required"})
        await ws.receive()
        await ws.send_json({"type": "auth_ok", "ha_version": "2026.12.0"})
        await ws.receive()
        return ws

    async def redirect(request):
        raise web.HTTPFound(f"{elsewhere_url}/answer.mp3")

    home = web.Application()
    home.router.add_get("/api/websocket", websocket)
    home.router.add_get("/api/tts_proxy/{name}", redirect)
    runner, url = await serve_app(home)
    client = client_for(url)
    try:
        await client._connect(credentials.target(url), TOKEN)
        with pytest.raises(HomeAssistantError) as error:
            await client.fetch("/api/tts_proxy/abcdefghijklmnopqrstuv.mp3")
        assert error.value.code == "unavailable"
        assert error.value.message == "HTTP 302"
        assert fetched == []
    finally:
        await client.close()
        await runner.cleanup()
        await elsewhere_runner.cleanup()


# Servers that are not quite Home Assistant.


class Unsubscribed:
    """A WebSocket whose handler never sees the timer subscription: left unanswered, as by a
    server that knows nothing of it."""

    def __init__(self, ws):
        self.ws = ws

    async def receive(self):
        while True:
            message = await self.ws.receive()
            if message.type != aiohttp.WSMsgType.TEXT or homeassistant.TIMERS not in message.data:
                return message

    def __getattr__(self, name):
        return getattr(self.ws, name)


async def odd_server(handler):
    app = web.Application()

    async def websocket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await handler(Unsubscribed(ws))
        await ws.close()
        return ws

    app.router.add_get("/api/websocket", websocket)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"


async def hello_then(ws, answer):
    await ws.send_json({"type": "auth_required"})
    await ws.receive()
    if isinstance(answer, bytes):
        await ws.send_bytes(answer)
    else:
        await ws.send_str(answer)


@pytest.mark.parametrize(
    "behaviour",
    [
        lambda ws: ws.send_str("not json"),
        lambda ws: ws.send_json({"type": "hello"}),
        lambda ws: ws.send_bytes(b"\x00"),
        lambda ws: hello_then(ws, json.dumps({"type": "auth_strange"})),
        lambda ws: hello_then(ws, "[1]"),
        lambda ws: hello_then(ws, b"x"),
    ],
)
async def test_servers_that_are_not_home_assistant(behaviour):
    runner, url = await odd_server(behaviour)
    client = client_for(url)
    try:
        with pytest.raises(HomeAssistantError) as error:
            await client._connect(credentials.target(url), TOKEN)
        assert error.value.code == "unavailable"
        assert not client.connected
    finally:
        await client.close()
        await runner.cleanup()


async def test_a_silent_server_times_out(monkeypatch):
    monkeypatch.setattr(homeassistant, "COMMAND_TIMEOUT", 0.05)

    async def silent(ws):
        await asyncio.sleep(0.5)

    runner, url = await odd_server(silent)
    client = client_for(url)
    try:
        with pytest.raises(HomeAssistantError) as error:
            await client._connect(credentials.target(url), TOKEN)
        assert error.value.code == "timeout"
    finally:
        await client.close()
        await runner.cleanup()


async def test_odd_messages_after_connecting(monkeypatch):
    monkeypatch.setattr(homeassistant, "COMMAND_TIMEOUT", 0.2)

    async def chatty(ws):
        await ws.send_json({"type": "auth_required"})
        await ws.receive()
        await ws.send_json({"type": "auth_ok", "ha_version": 5})
        request = json.loads((await ws.receive()).data)
        await ws.send_str("not json")
        # Coalesced messages, as Home Assistant sends when asked to.
        await ws.send_json(
            [{"id": request["id"], "type": "result", "success": True, "result": ["not a dict"]}]
        )
        request = json.loads((await ws.receive()).data)  # left unanswered: times out
        await ws.receive()  # until the client goes away
        await ws.send_bytes(b"\x01")

    runner, url = await odd_server(chatty)
    client = client_for(url)
    task = asyncio.create_task(client.serve())
    try:
        await until(lambda: client.connected)
        assert client.version is None
        assert await client.pipelines() == ([], None)
        with pytest.raises(HomeAssistantError) as error:
            await client.pipelines()
        assert error.value.code == "timeout"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await runner.cleanup()


class BrokenSocket:
    closed = False

    async def send_str(self, _text):
        raise aiohttp.ClientConnectionError("gone")

    async def send_bytes(self, _data):
        raise ConnectionResetError("gone")

    async def close(self):
        self.closed = True


async def test_sending_on_a_broken_connection():
    connection = _Connection(BrokenSocket())
    with pytest.raises(HomeAssistantError) as error:
        await connection.command({"type": "x"})
    assert error.value.code == "connection-lost"
    run = Run(None, connection, 1)
    run.handler_id = 1
    with pytest.raises(HomeAssistantError):
        await run.send_audio(b"\x00\x00")
    assert connection.results == {}


async def test_dispatch_ignores_what_it_cannot_place():
    connection = _Connection(BrokenSocket())
    loop = asyncio.get_running_loop()
    done = loop.create_future()
    done.set_result(None)
    connection.results[1] = done
    failing = loop.create_future()
    connection.results[2] = failing
    for message in (
        "x",
        {"type": "result"},
        {"id": "1", "type": "result"},
        {"id": 1, "type": "result", "success": True},
        {"id": 7, "type": "result", "success": True},
        {"id": 7, "type": "event", "event": {"type": "run-end"}},
        {"id": 2, "type": "result", "success": False, "error": "text"},
    ):
        connection.dispatch(message)
    with pytest.raises(HomeAssistantError) as error:
        await failing
    assert (error.value.code, error.value.message) == ("unknown", "")
    run = Run(None, connection, 3)
    connection.runs[3] = run
    connection.dispatch({"id": 3, "type": "event", "event": "not a dict"})
    connection.dispatch({"id": 3, "type": "event", "event": {"type": "run-start", "data": None}})
    connection.dispatch({"id": 3, "type": "event", "event": {"type": "run-end"}})
    run._deliver("stt-end", {})
    assert [kind async for kind, _ in run.events()] == ["run-start", "run-end"]
    assert run.handler_id is None
    pending = loop.create_future()
    connection.results[4] = pending
    connection.lost()
    with pytest.raises(HomeAssistantError):
        await pending


async def test_close_while_connected(fake, connected):
    run = await connected.run("stt", "tts")
    await connected.close()
    assert not connected.connected
    assert (await collect(run))[-1][1]["code"] == "connection-lost"


async def test_a_binary_message_from_the_server_drops_the_connection():
    async def binary(ws):
        await ws.send_json({"type": "auth_required"})
        await ws.receive()
        await ws.send_json({"type": "auth_ok", "ha_version": "1"})
        await ws.send_bytes(b"\x01")
        await ws.receive()

    runner, url = await odd_server(binary)
    client = client_for(url)
    task = asyncio.create_task(client.serve())
    try:
        await until(lambda: len(client.changes) >= 3)  # configured, connected, disconnected
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await runner.cleanup()


async def test_unreachable_backs_off_step_by_step():
    sleeps = []

    async def counting(seconds):
        sleeps.append(seconds)
        await asyncio.sleep(0.001)

    client = Client(lambda: (credentials.target("http://127.0.0.1:9"), TOKEN), sleep=counting)
    task = asyncio.create_task(client.serve())
    await until(lambda: len(sleeps) >= 8)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert sleeps[:8] == [1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 60.0, 60.0]


async def test_a_poke_before_the_pause_is_not_lost():
    sleeps = []

    async def counting(seconds):
        sleeps.append(seconds)
        await asyncio.sleep(10)

    client = Client(lambda: None, sleep=counting)
    client.poke()
    task = asyncio.create_task(client.serve())
    await until(lambda: len(sleeps) == 1)  # the first pause returned at once, without sleeping
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_check_logs_in_once_and_disconnects(fake):
    client = Client(lambda: None)
    assert await client.check(credentials.target(fake.url), TOKEN) == "2026.12.0"
    assert not client.connected
    assert fake.received.auths == 1
    with pytest.raises(HomeAssistantError) as refused:
        await client.check(credentials.target(fake.url), "x" * 40)
    assert refused.value.code == "auth-invalid"
    assert fake.received.auths == 2


async def test_messages_of_other_types_and_bad_handler_ids_are_ignored():
    connection = _Connection(BrokenSocket())
    connection.dispatch({"id": 7, "type": "pong"})
    for handler in (0, 256, "1", True, None):
        run = Run(None, connection, 5)
        run._deliver("run-start", {"runner_data": {"stt_binary_handler_id": handler}})
        assert run.handler_id is None


async def test_reload_reconnects_with_new_credentials_at_once(fake):
    saved = {"value": (credentials.target(fake.url), TOKEN)}
    client = Client(lambda: saved["value"], sleep=fast)
    task = asyncio.create_task(client.serve())
    try:
        await until(lambda: client.connected)
        assert fake.received.auths == 1
        # Forgotten: the connection closes and the client is no longer configured.
        saved["value"] = None
        await client.reload()
        await until(lambda: not client.configured and not client.connected)
        # New ones: connected again without waiting for the poll.
        saved["value"] = (credentials.target(fake.url), TOKEN)
        await client.reload()
        await until(lambda: client.connected)
        assert fake.received.auths == 2
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_pipelines_are_listed(fake, connected):
    found, preferred = await connected.pipelines()
    assert [item["id"] for item in found] == [item["id"] for item in fake.behaviour.pipelines]
    assert preferred == fake.behaviour.preferred


async def test_a_held_run_takes_audio_until_its_end_frame(fake, connected):
    fake.behaviour.vad_bytes = 3200  # far less than is sent: Home Assistant's VAD is off
    run = await connected.run("stt", "tts", hold=True)
    events = run.events()
    assert (await anext(events))[0] == "run-start"
    for _ in range(6):
        await run.send_audio(b"\x01\x00" * 800)
    await asyncio.sleep(0.05)
    assert len(fake.received.audio[run.id]) == 9600
    assert fake.received.ended == {}  # Home Assistant has not ended it on its own
    await run.end_audio()
    rest = [kind async for kind, _ in events]
    assert "stt-vad-end" not in rest
    assert rest[-1] == "run-end"
    assert fake.received.ended == {run.id: 1}
    assert fake.received.runs[0]["input"] == {"sample_rate": 16000, "no_vad": True}


async def test_a_held_run_is_asked_again_without_no_vad_where_it_is_refused(fake, connected, caplog):
    fake.behaviour.stt_no_vad = False
    caplog.set_level(logging.INFO)
    run = await connected.run("stt", "intent", hold=True)
    assert [run["input"] for run in fake.received.runs] == [{"sample_rate": 16000}]
    assert "does not take no_vad" in caplog.text
    await run.cancel()


async def test_a_held_run_refused_for_another_reason_is_not_asked_again(fake, connected):
    fake.behaviour.refuse = "stt-provider-missing"
    with pytest.raises(HomeAssistantError) as error:
        await connected.run("stt", "tts", hold=True)
    assert error.value.code == "stt-provider-missing"
    assert fake.received.runs == []
    assert connected._connection.runs == {}


async def test_a_typed_request_is_a_run_that_starts_at_intent(fake, connected):
    run = await connected.run("intent", "intent", text="turn off the light", conversation_id="c1")
    kinds = [kind async for kind, _ in run.events()]
    assert kinds == ["run-start", "intent-start", "intent-end", "run-end"]
    (sent,) = fake.received.runs
    assert sent["input"] == {"text": "turn off the light"}
    assert (sent["start_stage"], sent["conversation_id"]) == ("intent", "c1")
    # No audio goes to a run that has no handler for it.
    await run.send_audio(b"\x00\x00")
    await run.end_audio()
    assert run.frames_sent == 0


@pytest.mark.parametrize("wrong", [{"sample_rate": 16000}, {"text": 7}])
async def test_the_fake_refuses_other_input_for_a_typed_request(fake, connected, wrong):
    message = {"type": "assist_pipeline/run", "start_stage": "intent", "end_stage": "intent", "input": wrong}
    with pytest.raises(HomeAssistantError) as error:
        await connected.command(message)
    assert error.value.code == "invalid_format"
