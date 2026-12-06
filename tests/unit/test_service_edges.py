"""The service's less travelled paths: failures at awkward moments, starting and stopping."""

import asyncio
import logging

from plasma_assist.core.settings import Settings
from tests.fakes import World, settle
from tests.unit.test_service_turn import STARTED
from tests.unit.test_service_wake import REMOTE, chunk


async def world(settings=None, **kwargs) -> World:
    w = World(settings, **kwargs)
    await w.start()
    return w


async def test_settings_problems_are_logged(caplog):
    caplog.set_level(logging.WARNING)
    await world(Settings(problems=("colors: not a colour scheme",)))
    assert "settings: colors: not a colour scheme" in caplog.text


async def test_stop_while_idle_and_while_the_microphone_is_opening():
    w = await world()
    await w.service.stop()
    assert w.overlay.stopped
    w = await world()
    opening = asyncio.Event()
    start = w.capture.start

    async def slow_start(on_audio, on_stop):
        await opening.wait()
        await start(on_audio, on_stop)

    w.capture.start = slow_start
    await w.execute("activate")
    assert w.service._capturing is not None
    stopping = asyncio.ensure_future(w.service.stop())
    await settle()
    assert not stopping.done()  # it waits for the microphone to finish opening, then closes it
    opening.set()
    await stopping
    assert not w.capture.running


async def test_blocking_work_runs_on_a_thread():
    w = World()
    w.service._executor = w.service._thread
    assert await w.service._thread(lambda: 6 * 7) == 42


async def test_a_run_that_fails_to_cancel(caplog):
    caplog.set_level(logging.INFO)
    w = await world()
    await w.execute("activate")
    run = w.ha.runs[0]

    async def broken():
        raise ConnectionError("gone")

    run.cancel = broken
    await w.execute("cancel")
    assert w.state == "idle"
    assert "ending a run: ConnectionError" in caplog.text


async def test_home_assistant_refuses_a_run_that_was_cancelled_meanwhile():
    w = await world()
    gate = asyncio.Event()

    async def slow(*args, **kwargs):
        await gate.wait()
        raise ConnectionError("refused")

    w.ha.run = slow
    await w.execute("activate")
    await w.execute("cancel")
    gate.set()
    await settle()
    assert w.state == "idle"
    assert w.publisher.responses == []


async def test_events_of_no_interest_are_skipped():
    w = await world()
    await w.execute("activate")
    run = w.ha.runs[0]
    run.emit("stt-start", {})
    run.emit("run-start", STARTED)
    await settle()
    assert w.state == "listening"


async def test_sending_fails_after_the_turn_was_cancelled():
    w = await world()
    await w.execute("activate")
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    gate = asyncio.Event()

    async def late_failure(pcm):
        await gate.wait()
        raise ConnectionError("gone")

    run.send_audio = late_failure
    w.capture.emit(b"\x00\x00")
    await settle()
    await w.execute("cancel")
    gate.set()
    await settle()
    assert w.state == "idle"
    assert w.publisher.responses == []


async def test_home_assistant_wake_mode_audio_before_the_run_starts_is_dropped():
    w = await world(REMOTE)
    await w.audio(chunk(0))
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()
    await w.audio(chunk(1))
    assert len(run.audio) == 1


async def test_home_assistant_wake_run_that_cannot_take_audio(caplog):
    caplog.set_level(logging.INFO)
    w = await world(REMOTE)
    run = w.ha.runs[0]
    run.emit("run-start", STARTED)
    await settle()

    async def broken(pcm):
        raise ConnectionError("gone")

    run.send_audio = broken
    await w.audio(chunk(0))
    assert "the wake run lost its connection: ConnectionError" in caplog.text
