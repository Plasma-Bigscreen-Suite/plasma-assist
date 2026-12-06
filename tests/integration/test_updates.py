"""When the real service starts the update unit: when the computer wakes, when the assistant is idle
again while a staged release waits, and when the settings window asks; never by itself with
automatic updates off. systemd's user manager and logind are fakes on the test's private bus, which
also stands in for the system bus (see conftest.py)."""

import asyncio
import json

import pytest
from dbus_next.aio import MessageBus

from plasma_assist.adapters import logind, systemd
from tests.component.test_systemd import FakeLogin, FakeManager
from tests.integration.test_settings import Window


@pytest.fixture
async def system():
    """The fake user manager and logind, on their own connection to the private bus."""
    bus = await MessageBus().connect()
    manager, login = FakeManager(), FakeLogin()
    bus.export(systemd.PATH, manager)
    bus.export(logind.PATH, login)
    await bus.request_name(systemd.NAME)
    await bus.request_name(logind.NAME)
    yield manager, login
    bus.disconnect()
    await bus.wait_for_disconnect()


def starts(manager: FakeManager) -> int:
    return manager.calls.count(("start", systemd.SERVICE, "replace"))


async def test_the_update_unit_is_started_between_the_nightly_runs(harness, system):
    manager, login = system
    url = await harness.home_assistant()
    harness.credentials(url)
    state = harness.tmp / "data" / "plasma-assist" / "state"
    state.mkdir(parents=True)
    (state / "update.json").write_text(json.dumps({
        "staged": {"version": "99.0.0", "reason": "busy"}, "checked": "2026-12-06T04:41:00+00:00",
        "result": "deferred", "message": "Plasma Assist is busy; 99.0.0 waits.",
    }))  # fmt: skip
    await harness.start()

    # Woken from suspend.
    login.sleeping = False
    login.PrepareForSleep()
    await harness.until(lambda _: starts(manager) == 1, what="the update after waking")

    # Busy, then idle again while 99.0.0 waits.
    assert (await harness.command("activate"))[0] == 0
    await harness.until(lambda s: s["state"] != "idle", what="busy")
    assert (await harness.command("cancel"))[0] == 0
    await harness.until(lambda _: starts(manager) == 2, what="the update when idle again")

    # The settings window: how updates stand, Update now, and automatic updates off.
    window = await Window.connect()
    updates = (await window.ask("get_settings"))["result"]["updates"]
    assert updates["staged"] == {"version": "99.0.0", "reason": "busy"}
    assert updates["automatic"] is True and updates["result"] == "deferred"
    assert (await window.ask("update_now"))["ok"]
    assert starts(manager) == 3
    assert (await window.ask("set_automatic_updates", False))["ok"]
    assert (await window.ask("get_settings"))["result"]["updates"]["automatic"] is False
    login.PrepareForSleep()
    await asyncio.sleep(1.0)
    assert starts(manager) == 3
    assert ("disable", [systemd.TIMER], False) in manager.calls
