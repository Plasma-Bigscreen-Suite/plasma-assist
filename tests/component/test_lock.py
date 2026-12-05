"""The lock adapter against a fake org.freedesktop.ScreenSaver on the private bus."""

import asyncio

import pytest
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method, signal

from plasma_assist.adapters.lock import NAME, PATH, ScreenSaverLock
from tests.helpers import until


class FakeScreenSaver(ServiceInterface):
    def __init__(self, active: bool) -> None:
        super().__init__(NAME)
        self.active = active

    @method()
    def GetActive(self) -> "b":
        return self.active

    @signal()
    def ActiveChanged(self) -> "b":
        return self.active


@pytest.fixture
async def screensaver():
    bus = await MessageBus().connect()
    fake = FakeScreenSaver(active=True)
    bus.export(PATH, fake)
    await bus.request_name(NAME)
    yield fake
    bus.disconnect()
    await bus.wait_for_disconnect()


@pytest.fixture
async def bus():
    connection = await MessageBus().connect()
    yield connection
    connection.disconnect()


async def test_initial_state_and_changes(screensaver, bus):
    heard = []

    async def coroutine_listener(locked):
        heard.append(("async", locked))

    assert await ScreenSaverLock(bus).watch(coroutine_listener) is True
    assert await ScreenSaverLock(bus).watch(lambda locked: heard.append(("plain", locked))) is True
    await asyncio.sleep(0.05)
    screensaver.active = False
    screensaver.ActiveChanged()
    await until(lambda: len(heard) == 2)
    assert sorted(heard) == [("async", False), ("plain", False)]


async def test_without_a_screen_saver_the_session_is_unlocked(bus):
    assert await ScreenSaverLock(bus).watch(lambda locked: None) is False
