"""Every way a turn can end gives the paused players and the ducked sound back exactly once,
including the ways it fails."""

import logging

import pytest

from plasma_assist.core.session import ERROR_HOLD, START_TIMEOUT
from plasma_assist.core.settings import Settings
from tests.fakes import World, settle

STARTED = {"conversation_id": "c1", "runner_data": {"stt_binary_handler_id": 1}}


async def world(settings: Settings | None = None) -> World:
    w = World(settings, detector=False)
    await w.start()
    return w


async def refused_by_home_assistant(w: World) -> None:
    w.ha.refuse = "unavailable"
    await w.execute("activate", source="remote")


async def run_never_starts(w: World) -> None:
    await w.execute("activate", source="remote")
    await w.clock.advance(START_TIMEOUT)


async def error_before_run_start(w: World) -> None:
    await w.execute("activate", source="remote")
    w.ha.runs[-1].emit("error", {"code": "stt-provider-missing", "message": "no"})
    await settle()


async def nothing_heard(w: World) -> None:
    await w.execute("activate", source="remote")
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    await settle()
    await w.clock.advance(Settings().listen_timeout)  # no audio at all: the listening times out
    run.emit("error", {"code": "stt-no-text-recognized", "message": "No text recognized"})
    await settle()


async def connection_lost(w: World) -> None:
    await w.execute("activate", source="remote")
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    await settle()
    run.emit("error", {"code": "connection-lost", "message": ""})
    await settle()


async def microphone_stops(w: World) -> None:
    await w.execute("activate", source="remote")
    await settle()
    w.capture.fail("pw-record stopped (exit code 1)")
    await settle()


async def run_ends_without_an_answer(w: World) -> None:
    await w.execute("activate", source="remote")
    run = w.ha.runs[-1]
    run.emit("run-start", STARTED)
    run.emit("run-end")
    await settle()


@pytest.mark.parametrize(
    "fail",
    [
        refused_by_home_assistant,
        run_never_starts,
        error_before_run_start,
        nothing_heard,
        connection_lost,
        microphone_stops,
        run_ends_without_an_answer,
    ],
)
async def test_a_failed_turn_gives_way_back_once_after_its_error_shows(fail):
    w = await world()
    await fail(w)
    assert w.state == "error"
    assert "resume" not in w.order  # the error shows first
    await w.clock.advance(ERROR_HOLD + 1)
    assert w.state == "idle"
    assert w.service.session.last_outcome == "error"
    assert w.order[2:] == ["pause", "duck", "unduck", "resume"]
    assert (await w.execute("cancel"))["result"] == {}
    assert w.order.count("resume") == 1


async def test_cancel_while_the_error_shows_gives_way_back_once():
    w = await world()
    await run_never_starts(w)
    assert w.state == "error"
    await w.execute("cancel")
    await w.clock.advance(ERROR_HOLD + 1)
    assert w.order[2:] == ["pause", "duck", "unduck", "resume"]


async def test_the_streams_of_the_players_paused_are_spared_and_looked_for_after():
    w = await world()
    w.media.paused_processes = {270}
    await nothing_heard(w)
    await w.clock.advance(ERROR_HOLD + 1)
    await settle()
    assert w.ducker.spared == [{270}]
    assert w.ducker.settled == 2  # once from the start, once after the turn


async def test_volumes_an_earlier_run_turned_down_are_looked_for_from_the_start():
    """A program started after the assistant (at boot) opens its stream at a volume an earlier run
    ducked: it is looked for without waiting for a turn."""
    w = await world()
    await settle()
    assert w.ducker.log == ["recover"]
    assert w.ducker.settled == 1


async def test_a_step_that_fails_does_not_keep_the_players_paused(caplog):
    w = await world()

    async def broken() -> None:
        raise RuntimeError("a bug")

    working, w.ducker.restore = w.ducker.restore, broken  # type: ignore[method-assign]
    await run_never_starts(w)
    with caplog.at_level(logging.ERROR, logger="plasma_assist.service"):
        await w.clock.advance(ERROR_HOLD + 1)
        await settle()
    assert w.order[2:] == ["pause", "duck", "resume"]
    assert any("giving way" in record.getMessage() for record in caplog.records)
    w.ducker.restore = working  # type: ignore[method-assign]
