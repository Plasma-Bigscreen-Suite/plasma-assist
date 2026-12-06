"""org.bigscreen.Assist on the private session bus, seen from a second connection, and the client."""

import asyncio
import json

import pytest
from dbus_next.aio import MessageBus

from plasma_assist.adapters import client
from plasma_assist.adapters.dbus_api import NAME, PATH, AlreadyRunning, AssistObject, serve
from tests.helpers import until


async def echo(request: str) -> str:
    return json.dumps({"id": json.loads(request)["id"], "ok": True, "result": {"echo": request}})


@pytest.fixture
async def service():
    bus = await MessageBus().connect()
    assist = AssistObject("1.2.3", echo)
    await serve(bus, assist)
    yield assist
    bus.disconnect()
    await bus.wait_for_disconnect()


@pytest.fixture
async def watcher():
    bus = await MessageBus().connect()
    introspection = await bus.introspect(NAME, PATH)
    proxy = bus.get_proxy_object(NAME, PATH, introspection)
    yield proxy
    bus.disconnect()


async def test_execute_round_trip(service):
    reply = await client.call({"id": "a", "command": "get_state"})
    assert reply["ok"] and reply["id"] == "a"


async def test_properties(service, watcher):
    assist = watcher.get_interface(NAME)
    assert await assist.get_protocol() == 1
    assert await assist.get_version() == "1.2.3"
    assert await assist.get_state() == "idle"
    assert await assist.get_streaming() is False


async def test_signals(service, watcher):
    assist = watcher.get_interface(NAME)
    properties = watcher.get_interface("org.freedesktop.DBus.Properties")
    heard = []
    assist.on_state_changed(lambda: heard.append("StateChanged"))
    assist.on_level(lambda value: heard.append(("Level", value)))
    assist.on_transcript(lambda text, final: heard.append(("Transcript", text, final)))
    assist.on_response(lambda text: heard.append(("Response", text)))
    properties.on_properties_changed(
        lambda interface, changed, invalidated: heard.append({k: v.value for k, v in changed.items()})
    )
    await asyncio.sleep(0.05)
    service.level(0.5)
    service.level(7)
    service.transcript("turn on", False)
    service.response("Done")
    service.streaming(True)
    service.streaming(True)
    service.state("listening")
    service.state("listening")  # the same state: only get_state changed
    service.changed()
    await until(lambda: len(heard) >= 9)
    await asyncio.sleep(0.05)
    assert heard == [
        ("Level", 0.5),
        ("Level", 1.0),
        ("Transcript", "turn on", False),
        ("Response", "Done"),
        {"Streaming": True},
        {"State": "listening"},
        "StateChanged",
        "StateChanged",
        "StateChanged",
    ]
    assert await assist.get_state() == "listening"


async def test_a_second_instance_is_refused(service):
    bus = await MessageBus().connect()
    try:
        with pytest.raises(AlreadyRunning):
            await serve(bus, AssistObject("1.2.3", echo))
    finally:
        bus.disconnect()


async def test_client_without_a_service():
    with pytest.raises(client.Unreachable, match="not running"):
        await client.call({"id": "a", "command": "get_state"})


async def test_client_when_the_service_hangs():
    bus = await MessageBus().connect()
    never = asyncio.Event()

    async def hang(request):
        await never.wait()

    await serve(bus, AssistObject("1", hang))
    try:
        with pytest.raises(client.Unreachable, match="in time"):
            await client.call({"id": "a", "command": "get_state"}, limit=0.2)
    finally:
        never.set()
        bus.disconnect()


async def test_client_without_a_bus():
    async def no_bus():
        raise FileNotFoundError("no socket")

    with pytest.raises(client.Unreachable, match="session bus"):
        await client.call({"id": "a", "command": "get_state"}, connect=no_bus)
