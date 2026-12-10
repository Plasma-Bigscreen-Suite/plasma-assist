"""The client's timer subscription against the fake Home Assistant (tests/fake_ha.py), and the
bridge's device id read from a fake bridge on the private session bus."""

import asyncio
import json
import logging

import pytest
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method

from plasma_assist.adapters import bridge
from plasma_assist.adapters.homeassistant import TIMERS
from tests.component.test_homeassistant import TOKEN, client_for
from tests.fake_bridge import BRIDGE, INTERFACE, NAME, PATH, FakeBridge
from tests.fake_ha import NO_TIMERS, TELEVISION, Behaviour, FakeHomeAssistant
from tests.helpers import until


@pytest.fixture
async def fake():
    server = FakeHomeAssistant(Behaviour(token=TOKEN, timers=True, bridge_id=BRIDGE))
    await server.start()
    yield server
    await server.stop()


async def serving(client):
    task = asyncio.create_task(client.serve())
    await until(lambda: client.connected)
    return task


async def stop(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def bridge_id():
    return BRIDGE


async def voice_run(client, fake):
    """A run through to its end (the fake hears speech after this much audio)."""
    fake.behaviour.vad_bytes = 3200
    run = await client.run("stt", "intent", conversation_id=None)
    events = run.events()
    await anext(events)
    await run.send_audio(b"\x01\x00" * 1600)
    return [(kind, data) async for kind, data in events]


async def test_subscribes_with_the_bridge_id_and_runs_carry_the_device(fake):
    seen = []
    client = client_for(fake.url, bridge_id=bridge_id, on_timer=seen.append)
    task = await serving(client)
    try:
        await until(lambda: client.device_id == TELEVISION)
        assert fake.received.subscriptions == [{"type": TIMERS, "bridge_id": BRIDGE}]
        assert seen == [{"type": "timers", "device_id": TELEVISION, "timers": []}]
        changes = len(client.changes)
        # A timer said in a run: the started event comes before intent-end.
        fake.behaviour.timer = {"seconds": 300, "name": "pasta"}
        events = await voice_run(client, fake)
        assert fake.received.runs[-1]["device_id"] == TELEVISION
        kinds = [kind for kind, _ in events]
        assert seen[-1]["type"] == "started"
        assert seen[-1]["timer"]["name"] == "pasta" and seen[-1]["timer"]["total_seconds"] == 300
        assert "intent-end" in kinds
        assert len(client.changes) == changes  # the same device: nothing new to say
        # The integration reloaded: a snapshot again, with the timer.
        await fake.snapshot()
        await until(lambda: seen[-1]["type"] == "timers")
        assert [timer["name"] for timer in seen[-1]["timers"]] == ["pasta"]
        # An event that is not an object is passed on (the service drops it).
        await fake.links[0].timer_event("odd")
        await until(lambda: seen[-1] == "odd")
        assert client.device_id == TELEVISION
    finally:
        await stop(task)
    assert client.device_id is None


async def test_the_only_television_without_the_bridge(fake):
    fake.behaviour.bridge_id = None
    client = client_for(fake.url)
    task = await serving(client)
    try:
        await until(lambda: client.device_id == TELEVISION)
        assert fake.received.subscriptions == [{"type": TIMERS}]
    finally:
        await stop(task)


@pytest.mark.parametrize("refusal", ["unknown_command", "not_found", "home_assistant_error"])
async def test_no_timers_means_runs_as_before(fake, refusal, caplog):
    caplog.set_level(logging.INFO)
    if refusal == "unknown_command":
        fake.behaviour.timers = False  # a Home Assistant without the integration
    else:
        fake.behaviour.timers_refuse = refusal
    seen = []
    client = client_for(fake.url, bridge_id=bridge_id, on_timer=seen.append)
    task = await serving(client)
    try:
        await until(lambda: f"No voice timers on this Home Assistant ({refusal})" in caplog.text)
        fake.behaviour.timer = {"seconds": 300}
        events = await voice_run(client, fake)
        assert "device_id" not in fake.received.runs[-1]
        intent = next(data for kind, data in events if kind == "intent-end")
        assert intent["intent_output"]["response"]["speech"]["plain"]["speech"] == NO_TIMERS
        assert seen == [] and client.device_id is None
        # Asked once on this connection, and again on the next one only.
        asked = len(fake.received.subscriptions)
        await asyncio.sleep(0.05)
        assert len(fake.received.subscriptions) == asked
        await fake.drop()
        await until(lambda: caplog.text.count("No voice timers on this Home Assistant") == 2)
        assert fake.received.auths == 2
    finally:
        await stop(task)


async def test_a_bridge_id_the_integration_does_not_know(fake):
    async def other():
        return "another-television"

    client = client_for(fake.url, bridge_id=other)
    task = await serving(client)
    try:
        await until(lambda: fake.received.subscriptions)
        await asyncio.sleep(0.05)
        assert client.device_id is None
    finally:
        await stop(task)


async def test_a_bridge_that_fails_is_no_bridge(fake):
    async def broken():
        raise RuntimeError("the bus went away")

    fake.behaviour.bridge_id = None
    client = client_for(fake.url, bridge_id=broken)
    task = await serving(client)
    try:
        await until(lambda: client.device_id == TELEVISION)
        assert fake.received.subscriptions == [{"type": TIMERS}]
    finally:
        await stop(task)


async def test_a_new_device_is_announced(fake):
    client = client_for(fake.url, bridge_id=bridge_id)
    task = await serving(client)
    try:
        await until(lambda: client.device_id == TELEVISION)
        changes = len(client.changes)
        link = fake.links[0]
        await link.timer_event({"type": "timers", "device_id": "0123456789abcdef", "timers": []})
        await until(lambda: client.device_id == "0123456789abcdef")
        assert len(client.changes) == changes + 1
        # An id of another shape is not taken.
        await link.timer_event({"type": "timers", "device_id": "not an id", "timers": []})
        await asyncio.sleep(0.05)
        assert client.device_id == "0123456789abcdef"
    finally:
        await stop(task)


# The bridge.


@pytest.fixture
async def bus():
    connection = await MessageBus().connect()
    yield connection
    connection.disconnect()


async def test_the_bridge_says_its_device_id(bus):
    status = await FakeBridge().start()
    assert (bridge.NAME, bridge.PATH, bridge.INTERFACE) == (NAME, PATH, INTERFACE)
    try:
        assert await bridge.device_id(bus) == BRIDGE
        for answer in (
            "not json",
            "[]",
            json.dumps({"snapshot": None}),
            json.dumps({"snapshot": {"device_id": 7}}),
            json.dumps({"snapshot": {"device_id": ""}}),
            json.dumps({"snapshot": {"device_id": " padded "}}),
            json.dumps({"snapshot": {"device_id": "x" * 129}}),
        ):
            status.answer = answer
            assert await bridge.device_id(bus) is None, answer
    finally:
        status.stop()


async def test_no_bridge_no_id(bus):
    # Nobody owns the name: an error reply.
    assert await bridge.device_id(bus) is None
    # A bridge without the Status interface: an error reply too.
    other = await MessageBus().connect()
    await other.request_name(bridge.NAME)
    try:
        assert await bridge.device_id(bus) is None
    finally:
        other.disconnect()


async def test_a_bridge_that_does_not_answer(bus):
    class Hanging(ServiceInterface):
        def __init__(self):
            super().__init__(bridge.INTERFACE)

        @method()
        async def Status(self) -> "s":  # noqa: F821
            await asyncio.sleep(10)
            return ""

    other = await MessageBus().connect()
    other.export(bridge.PATH, Hanging())
    await other.request_name(bridge.NAME)
    try:
        assert await bridge.device_id(bus, seconds=0.1) is None
    finally:
        other.disconnect()
