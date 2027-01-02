"""org.bigscreen.Assist on the private session bus, seen from a second connection, and the client."""

import asyncio
import json
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest
from dbus_fast import Message
from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusError

from plasma_assist.adapters import client
from plasma_assist.adapters.dbus_api import (
    CALLER,
    LOCAL,
    NAME,
    PATH,
    AlreadyRunning,
    AssistObject,
    LocalObject,
    error_name,
    serve,
)
from plasma_assist.core.protocol import Refusal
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
    assist.on_playback(lambda status: heard.append(("Playback", status)))
    properties.on_properties_changed(
        lambda interface, changed, invalidated: heard.append({k: v.value for k, v in changed.items()})
    )
    await asyncio.sleep(0.05)
    service.level(0.5)
    service.level(7)
    service.transcript("turn on", False)
    service.response("Done")
    service.playback("failed")
    service.streaming(True)
    service.streaming(True)
    service.state("listening")
    service.state("listening")  # the same state: only get_state changed
    service.changed()
    await until(lambda: len(heard) >= 10)
    await asyncio.sleep(0.05)
    assert heard == [
        ("Level", 0.5),
        ("Level", 1.0),
        ("Transcript", "turn on", False),
        ("Response", "Done"),
        ("Playback", "failed"),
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


class FakeLocal:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.refusal: Refusal | None = None

    async def open_settings(self) -> None:
        self.calls.append(("open_settings",))
        if self.refusal:
            raise self.refusal

    def __getattr__(self, name):
        async def answer(*arguments):
            self.calls.append((name, *arguments))
            return json.dumps({"ok": True, "result": {"method": name}})

        return answer


@pytest.fixture
async def with_local():
    bus = await MessageBus().connect()
    local = LocalObject()
    await serve(bus, AssistObject("1.2.3", echo), local)
    yield local
    bus.disconnect()
    await bus.wait_for_disconnect()


async def test_local_methods(with_local, watcher):
    fake = FakeLocal()
    proxy = watcher.get_interface(LOCAL)
    # Before the service is wired up: not ready.
    with pytest.raises(DBusError) as error:
        await proxy.call_get_settings()
    assert error.value.type == "org.bigscreen.Assist.Error.NotReady"
    with_local.local = fake
    for call, expected in [
        (proxy.call_get_settings(), ("get_settings",)),
        (proxy.call_configure('{"tts": false}'), ("configure", '{"tts": false}')),
        (proxy.call_reset("[]"), ("reset", "[]")),
        (proxy.call_test_connection("https://ha", "x"), ("test_connection", "https://ha", "x")),
        (proxy.call_save_credentials("https://ha", "x"), ("save_credentials", "https://ha", "x")),
        (proxy.call_forget_home_assistant(), ("forget",)),
        (proxy.call_pipelines(), ("pipelines",)),
        (proxy.call_microphones(), ("microphones",)),
        (proxy.call_test_microphone(True), ("test_microphone", True)),
        (proxy.call_update_now(), ("update_now",)),
        (proxy.call_set_automatic_updates(False), ("set_automatic_updates", False)),
    ]:
        assert json.loads(await call)["ok"]
        assert fake.calls[-1] == expected


async def test_open_settings_and_its_errors(with_local, watcher):
    fake = FakeLocal()
    with_local.local = fake
    raised = []
    proxy = watcher.get_interface(LOCAL)
    proxy.on_raise(lambda: raised.append(1))
    await asyncio.sleep(0.05)
    await client.open_settings()
    assert fake.calls == [("open_settings",)]
    with_local.Raise()
    await until(lambda: raised == [1])
    fake.refusal = Refusal("locked", "the session is locked")
    with pytest.raises(client.Refused, match="the session is locked"):
        await client.open_settings()


async def test_open_settings_without_a_service():
    with pytest.raises(client.Unreachable, match="not running"):
        await client.open_settings()


def test_error_names():
    assert error_name("locked") == "org.bigscreen.Assist.Error.Locked"
    assert error_name("not_ready") == "org.bigscreen.Assist.Error.NotReady"


async def test_mode_property(service, watcher):
    assist = watcher.get_interface(NAME)
    properties = watcher.get_interface("org.freedesktop.DBus.Properties")
    heard = []
    properties.on_properties_changed(
        lambda interface, changed, invalidated: heard.append({k: v.value for k, v in changed.items()})
    )
    assert await assist.get_mode() == ""
    await asyncio.sleep(0.05)
    service.mode("hold")
    service.mode("hold")
    service.mode("")
    await until(lambda: len(heard) >= 2)
    await asyncio.sleep(0.05)
    assert heard == [{"Mode": "hold"}, {"Mode": ""}]


async def test_what_is_on_screen(service, watcher):
    assist = watcher.get_interface(NAME)
    properties = watcher.get_interface("org.freedesktop.DBus.Properties")
    heard = []
    properties.on_properties_changed(
        lambda interface, changed, invalidated: heard.append({k: v.value for k, v in changed.items()})
    )
    assert (await assist.get_presented(), await assist.get_expanded(), await assist.get_expandable()) == (
        False,
        "",
        False,
    )
    await asyncio.sleep(0.05)
    for _ in range(2):
        service.presented(True)
        service.expandable(True)
        service.expanded("timer")
    assert (await assist.get_presented(), await assist.get_expanded(), await assist.get_expandable()) == (
        True,
        "timer",
        True,
    )
    service.expanded("")
    service.expandable(False)
    service.presented(False)
    await until(lambda: len(heard) >= 6)
    await asyncio.sleep(0.05)
    assert heard == [
        {"Presented": True},
        {"Expandable": True},
        {"Expanded": "timer"},
        {"Expanded": ""},
        {"Expandable": False},
        {"Presented": False},
    ]


async def test_awaiting_reply_property(service, watcher):
    assist = watcher.get_interface(NAME)
    properties = watcher.get_interface("org.freedesktop.DBus.Properties")
    heard = []
    properties.on_properties_changed(
        lambda interface, changed, invalidated: heard.append({k: v.value for k, v in changed.items()})
    )
    assert await assist.get_awaiting_reply() is False
    await asyncio.sleep(0.05)
    service.awaiting_reply(True)
    service.awaiting_reply(True)
    assert await assist.get_awaiting_reply() is True
    service.awaiting_reply(False)
    await until(lambda: len(heard) >= 2)
    await asyncio.sleep(0.05)
    assert heard == [{"AwaitingReply": True}, {"AwaitingReply": False}]


async def test_each_call_knows_its_caller_and_closed_connections_are_reported():
    bus = await MessageBus().connect()
    seen: list[str | None] = []
    gone: list[str] = []

    async def execute(request: str) -> str:
        await asyncio.sleep(0.01)  # another call may be read meanwhile
        seen.append(CALLER.get())
        return json.dumps({"id": json.loads(request)["id"], "ok": True, "result": {}})

    await serve(bus, AssistObject("1", execute), gone=gone.append)
    first, second = await MessageBus().connect(), await MessageBus().connect()
    names = {first.unique_name, second.unique_name}

    async def ask(caller: MessageBus, request_id: str) -> None:
        from dbus_fast import Message

        await caller.call(
            Message(
                destination=NAME,
                path=PATH,
                interface=NAME,
                member="Execute",
                signature="s",
                body=[json.dumps({"id": request_id, "command": "get_state"})],
            )
        )

    await asyncio.gather(ask(first, "a"), ask(second, "b"), ask(first, "c"))
    assert sorted(seen) == sorted([first.unique_name, second.unique_name, first.unique_name])
    first.disconnect()
    await until(lambda: first.unique_name in gone)
    assert second.unique_name not in gone
    assert names - set(gone) == {second.unique_name}
    second.disconnect()
    bus.disconnect()
    await bus.wait_for_disconnect()


def members(xml: str) -> set[tuple]:
    """Every method, signal and property of an introspection, with its types and names in order."""
    return {
        (interface.get("name"), member.tag, *sorted(member.items()), *(tuple(arg.items()) for arg in member))
        for interface in ElementTree.fromstring(xml)
        for member in interface
    }


async def test_nothing_of_the_interfaces_was_lost_since_dbus_next():
    """What v0.10.0, the last release with dbus-next, answered to Introspect: clients bind to it."""
    bus = await MessageBus().connect()
    await serve(bus, AssistObject("1.2.3", echo), LocalObject())
    other = await MessageBus().connect()
    call = Message(NAME, PATH, "org.freedesktop.DBus.Introspectable", "Introspect")
    reply = await other.call(call)
    recorded = Path(__file__).parents[1] / "fixtures" / "introspection-0.10.0.xml"
    before = members(recorded.read_text())
    assert len(before) == 38 and before <= members(reply.body[0])
    bus.disconnect()
    other.disconnect()
