"""Whether a film has the television, asked of a fake service on the private session bus."""

import asyncio

import pytest
from dbus_fast import Message
from dbus_fast.aio import MessageBus

from plasma_assist.adapters.display import NAME, ExclusiveDisplay
from tests.fake_display import FakeDisplay


@pytest.fixture
async def bus():
    connection = await MessageBus().connect()
    yield connection
    connection.disconnect()


async def film_sound(bus, **kwargs) -> str | None:
    fake = await FakeDisplay(**kwargs).start()
    try:
        return await ExclusiveDisplay(bus).film_sound()
    finally:
        fake.stop()


async def test_without_the_service_no_film_has_the_television(bus, caplog):
    assert await ExclusiveDisplay(bus).film_sound() is None
    assert caplog.records == []  # the usual case: nothing to say


async def test_the_service_is_never_started(bus):
    flags = []

    class Seen:
        async def call(self, message):
            flags.append((message.destination, message.flags.name))
            return await bus.call(message)

    assert await ExclusiveDisplay(Seen()).film_sound() is None
    assert flags == [(NAME, "NO_AUTOSTART")]


async def test_a_free_display(bus):
    assert await film_sound(bus, in_use=False) is None


@pytest.mark.parametrize("mode", ["pcm", "passthrough", "none"])
async def test_how_the_film_sends_its_sound(bus, mode):
    assert await film_sound(bus, audio_mode=mode) == mode


async def test_a_service_without_overlays_does_not_say(bus):
    assert await film_sound(bus, overlays=False) == ""


@pytest.mark.parametrize("info", ["{}", "no JSON", "[]", '{"audio_mode": 3}'])
async def test_an_info_without_the_mode_does_not_say(bus, info):
    fake = await FakeDisplay().start()
    fake.overlays.info = info
    try:
        assert await ExclusiveDisplay(bus).film_sound() == ""
    finally:
        fake.stop()


async def test_a_service_that_does_not_answer_counts_as_a_free_display(bus, caplog):
    silent = await MessageBus().connect()
    await silent.request_name(NAME)
    silent.add_message_handler(lambda message: isinstance(message, Message) and message.member == "Get")
    try:
        started = asyncio.get_running_loop().time()
        assert await ExclusiveDisplay(bus, timeout=0.1).film_sound() is None
        assert asyncio.get_running_loop().time() - started < 1
        assert "is not known: TimeoutError" in caplog.text
    finally:
        silent.disconnect()
