"""When the service starts the update unit between nightly runs: after the computer wakes, and when
the assistant is idle again while a staged release waits; never when automatic updates are off."""

import logging

from plasma_assist.service import UPDATE_RETRY
from tests.fakes import World, settle

WAITING = {"version": "0.2.0", "reason": "busy"}


async def turn(w: World) -> None:
    """A request that ends: the assistant was busy and is idle again."""
    await w.execute("activate")
    assert w.state != "idle"
    await w.execute("cancel")
    assert w.state == "idle"


async def test_waking_up_starts_the_update():
    w = World()
    await w.start()
    await w.service.resumed()
    assert w.updates.starts == 1
    w.updates.automatic_on = False
    await w.service.resumed()
    assert w.updates.starts == 1


async def test_idle_again_switches_to_a_waiting_release():
    w = World()
    await w.start()
    await turn(w)
    assert w.updates.starts == 0  # nothing waits
    w.updates.staged = WAITING
    await turn(w)
    await settle()
    assert w.updates.starts == 1
    # At most one try in ten minutes.
    await turn(w)
    await settle()
    assert w.updates.starts == 1
    await w.clock.advance(UPDATE_RETRY)
    await turn(w)
    await settle()
    assert w.updates.starts == 2


async def test_not_when_automatic_updates_are_off():
    w = World()
    await w.start()
    w.updates.staged = WAITING
    w.updates.automatic_on = False
    await turn(w)
    await settle()
    assert w.updates.starts == 0


async def test_a_failing_systemd_is_only_logged(caplog):
    caplog.set_level(logging.INFO)
    w = World()
    await w.start()
    w.updates.broken = True
    await w.service.resumed()
    w.updates.staged = WAITING
    await turn(w)
    await settle()
    assert w.updates.starts == 0
    assert "the update could not be started" in caplog.text
