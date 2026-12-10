"""The Glance client against a fake Glance on the private session bus."""

import asyncio
import json

import pytest
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method

from plasma_assist.adapters.glance import NAME, PATH, GlanceClient
from plasma_assist.ports import GlanceError
from tests.fake_glance import FakeGlance
from tests.helpers import until


@pytest.fixture
async def bus():
    connection = await MessageBus().connect()
    yield connection
    connection.disconnect()


@pytest.fixture
async def glance():
    fake = await FakeGlance().start()
    yield fake
    fake.stop()


async def test_open_watch_and_dismiss(bus, glance):
    client = GlanceClient(bus)
    changes = []
    await client.watch(lambda: changes.append(1))
    state = await client.state()
    assert state["experience"] is None and "open" in state["capabilities"]
    params = {"ends_at": 1_765_290_300, "duration": 300}
    overlay_id = await client.open("timer", params, "interactive")
    opened = glance.requests[-1]
    assert opened["command"] == "open"
    assert (opened["experience"], opened["params"], opened["presentation"]) == (
        "timer",
        params,
        "interactive",
    )
    await until(lambda: changes)
    # Over the application: Glance names the experience only while it is fullscreen.
    state = await client.state()
    assert (state["active"]["overlay_id"], state["active"]["presentation"]) == (overlay_id, "interactive")
    assert (state["state"], state["experience"]) == ("interactive", None)
    # Every request has its own id.
    assert len({request["id"] for request in glance.requests}) == len(glance.requests)
    count = len(changes)
    await client.dismiss(overlay_id)
    await until(lambda: len(changes) > count)
    assert (await client.state())["active"] is None
    # Glance leaving the bus is a change too; then nothing answers.
    count = len(changes)
    glance.stop()
    await until(lambda: len(changes) > count)
    assert await client.state() is None
    with pytest.raises(GlanceError) as caught:
        await client.open("timer", params, "interactive")
    assert caught.value.code == "unavailable"
    await client.dismiss(overlay_id)  # never raises


async def test_refusals_and_odd_replies(bus, glance):
    client = GlanceClient(bus)
    with pytest.raises(GlanceError) as caught:
        await client.open("dashboard", {}, "interactive")
    assert (caught.value.code, caught.value.message) == ("not_found", "no such experience")
    # A presentation the experience does not have, and a Glance from before `presentation`.
    with pytest.raises(GlanceError) as caught:
        await client.open("timer", {}, "passive")
    assert (caught.value.code, caught.value.message) == (
        "invalid_request",
        "presentation is not supported by this experience",
    )
    glance.legacy = True
    with pytest.raises(GlanceError) as caught:
        await client.open("timer", {}, "interactive")
    assert caught.value.code == "invalid_request"
    glance.legacy = False
    for raw, code in (
        ("not json", "internal"),
        ("[1]", "internal"),
        (json.dumps({"id": "x", "ok": True, "result": {}}), "internal"),  # no overlay id
        (json.dumps({"id": "x", "ok": False}), "internal"),
    ):
        glance.raw_reply = raw
        with pytest.raises(GlanceError) as caught:
            await client.open("timer", {}, "interactive")
        assert caught.value.code == code
    assert await client.state() is None


async def test_a_glance_that_does_not_answer(bus):
    class Hanging(ServiceInterface):
        def __init__(self):
            super().__init__(NAME)

        @method()
        async def Execute(self, request: "s") -> "s":  # noqa: F821
            await asyncio.sleep(10)
            return request

    other = await MessageBus().connect()
    other.export(PATH, Hanging())
    await other.request_name(NAME)
    client = GlanceClient(bus, timeout=0.1, open_timeout=0.1)
    try:
        with pytest.raises(GlanceError) as caught:
            await client.open("timer", {}, "interactive")
        assert caught.value.code == "timeout"
        assert await client.state() is None
    finally:
        other.disconnect()


async def test_a_glance_whose_interface_is_missing(bus):
    other = await MessageBus().connect()
    await other.request_name(NAME)
    try:
        with pytest.raises(GlanceError) as caught:
            await GlanceClient(bus).open("timer", {}, "interactive")
        assert caught.value.code == "unavailable"
    finally:
        other.disconnect()


async def test_signals_of_others_are_not_changes(bus, glance):
    client = GlanceClient(bus)
    await client.watch(lambda: changes.append(1))
    changes = []
    glance.StateChanged()
    await until(lambda: changes)
    # Messages that are not signals, or other signals, are not changes.
    await bus.introspect(NAME, PATH)
    await asyncio.sleep(0.05)
    assert changes == [1]


async def test_a_broken_connection():
    class Broken:
        async def call(self, message):
            raise EOFError

    with pytest.raises(GlanceError) as caught:
        await GlanceClient(Broken()).open("timer", {}, "interactive")
    assert caught.value.code == "unavailable"
