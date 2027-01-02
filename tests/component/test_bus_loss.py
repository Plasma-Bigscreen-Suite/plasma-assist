"""The session bus goes away under the service: a call fails at once with an OSError, a signal goes
nowhere. Nothing the service does during a turn may raise; it does not connect again (systemd starts it
with the next session)."""

import asyncio
import json
import subprocess

import pytest
from dbus_fast import Message
from dbus_fast.aio import MessageBus

from plasma_assist.adapters import bridge
from plasma_assist.adapters.dbus_api import AssistObject, LocalObject, serve
from plasma_assist.adapters.glance import GlanceClient
from plasma_assist.adapters.interruptions import Interruptions
from plasma_assist.adapters.lock import ScreenSaverLock
from plasma_assist.adapters.logind import watch_wake
from plasma_assist.adapters.mpris import MediaPlayers
from plasma_assist.adapters.systemd import UpdateUnit
from plasma_assist.ports import GlanceError, Hold


@pytest.fixture
def daemon():
    with subprocess.Popen(
        ["dbus-daemon", "--session", "--print-address", "--nofork"], stdout=subprocess.PIPE, text=True
    ) as process:
        yield process
        process.kill()


@pytest.fixture
async def lost(daemon):
    """Gives a connection, and a function that ends its bus."""
    bus = await MessageBus(bus_address=daemon.stdout.readline().strip()).connect()

    async def lose() -> None:
        daemon.kill()
        daemon.wait()
        with pytest.raises((OSError, EOFError)):
            await asyncio.wait_for(bus.wait_for_disconnect(), 5)
        assert not bus.connected

    yield bus, lose


async def test_what_the_service_calls_survives_the_loss_of_the_bus(lost, tmp_path):
    bus, lose = lost
    faults = []
    asyncio.get_running_loop().set_exception_handler(lambda loop, context: faults.append(context))

    async def execute(request: str) -> str:
        return "{}"

    assist, changes = AssistObject("1.2.3", execute), []
    glance, sound = GlanceClient(bus), Interruptions(bus)
    await serve(bus, assist, LocalObject(), gone=changes.append)
    await glance.watch(lambda: changes.append("glance"))
    await sound.watch(lambda: changes.append("bridge"))
    assert await ScreenSaverLock(bus).watch(changes.append) is False  # nobody serves it here
    record = tmp_path / "paused.json"
    media = MediaPlayers(bus, record)
    await lose()

    with pytest.raises(OSError):  # at once, not after a timeout
        call = Message(destination="org.example", path="/", interface="org.example", member="Ping")
        await asyncio.wait_for(bus.call(call), 0.5)

    # What the overlay and the bridge are told: nowhere, and no error.
    assist.state("listening")
    assist.changed()
    assist.streaming(True)
    assist.mode("hold")
    assist.awaiting_reply(True)
    assist.presented(True)
    assist.expanded("weather")
    assist.expandable(True)
    assist.level(0.5)
    assist.transcript("turn on", True)
    assist.response("Done")
    assist.playback("failed")

    # What a turn asks others: the answer is the one for somebody who is not there.
    async with asyncio.timeout(1):
        assert await bridge.device_id(bus) is None
        assert await glance.state() is None
        with pytest.raises(GlanceError) as error:
            await glance.open("timer", {}, "interactive")
        assert error.value.code == "unavailable"
        await glance.dismiss("some card")
        assert await sound.take("turn") is None
        await sound.release(Hold("x", True, "free", ()))
        await sound.reconcile(set())
        await media.pause()
        record.write_text(json.dumps([{"name": "org.mpris.MediaPlayer2.film", "owner": ":1.9"}]))
        await media.recover()  # a player that was paused: it cannot be reached, and is forgotten
        assert not record.exists()

        # What the settings window asks for is refused with an OSError, which the service answers.
        unit = UpdateUnit(bus, tmp_path)
        for refused in (unit.start(), unit.automatic(), unit.set_automatic(True)):
            with pytest.raises(OSError):
                await refused

        async def no_bus() -> MessageBus:
            return bus

        assert await watch_wake(lambda: None, connect=no_bus) is False
    await asyncio.sleep(0)
    assert faults == []
