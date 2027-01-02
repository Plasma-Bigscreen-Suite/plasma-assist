"""When the real service starts the update unit: when the computer wakes, when the assistant is idle
again while a staged release waits, and when the settings window asks; never by itself with
automatic updates off. Also what an update that was refused tells the window. systemd's user manager
and logind are fakes on the test's private bus, which also stands in for the system bus (see
conftest.py)."""

import asyncio
import json
import sys

import pytest
from dbus_fast.aio import MessageBus

from plasma_assist.adapters import logind, systemd
from tests import fake_update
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


async def test_a_refused_release_is_told_to_the_window_until_an_update_succeeds(harness, system):
    data = harness.tmp / "data" / "plasma-assist"
    await harness.start(connected=False)
    window = await Window.connect()

    async def updates() -> dict:
        return (await window.ask("get_settings"))["result"]["updates"]

    async def update(outcome: str) -> str:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "tests.fake_update", str(data), outcome,
            env=harness.env, stdout=asyncio.subprocess.PIPE,
        )  # fmt: skip
        out, _ = await process.communicate()
        assert process.returncode == 0
        return out.decode().split()[0]

    assert (await updates())["problem"] is None
    assert await update("refused") == "skipped-bad"
    known = await updates()
    assert known["problem"] == {
        "version": fake_update.VERSION, "kind": "programs", "details": fake_update.REASON,
    }  # fmt: skip
    # What the command line, and the suite's status, say of it is the same.
    assert known["message"].endswith(fake_update.REASON)
    # The tools are there now: the same release goes in.
    assert await update("updated") == "updated"
    assert (await updates())["problem"] is None
