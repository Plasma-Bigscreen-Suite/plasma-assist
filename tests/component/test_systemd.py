"""The update unit through a fake systemd user manager, and the wake-up through a fake logind, both
on the test's private bus (the real ones would reach the user's session and the computer)."""

import asyncio
import json

import pytest
from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusError
from dbus_fast.service import ServiceInterface, method, signal

from plasma_assist.adapters import logind, systemd
from tests.helpers import until


class FakeManager(ServiceInterface):
    def __init__(self) -> None:
        super().__init__(systemd.MANAGER)
        self.calls: list[tuple] = []
        self.state = "enabled"
        self.refuse = False

    def _check(self) -> None:
        if self.refuse:
            raise DBusError("org.freedesktop.DBus.Error.AccessDenied", "no")

    @method()
    def StartUnit(self, name: "s", mode: "s") -> "o":
        self._check()
        self.calls.append(("start", name, mode))
        return "/org/freedesktop/systemd1/job/1"

    @method()
    def StopUnit(self, name: "s", mode: "s") -> "o":
        self._check()
        self.calls.append(("stop", name, mode))
        return "/org/freedesktop/systemd1/job/2"

    @method()
    def GetUnitFileState(self, name: "s") -> "s":
        self._check()
        self.calls.append(("state", name))
        return self.state

    @method()
    def EnableUnitFiles(self, files: "as", runtime: "b", force: "b") -> "ba(sss)":
        self._check()
        self.calls.append(("enable", files, runtime, force))
        self.state = "enabled"
        return [True, []]

    @method()
    def DisableUnitFiles(self, files: "as", runtime: "b") -> "a(sss)":
        self._check()
        self.calls.append(("disable", files, runtime))
        self.state = "disabled"
        return []


@pytest.fixture
async def manager():
    bus = await MessageBus().connect()
    fake = FakeManager()
    bus.export(systemd.PATH, fake)
    await bus.request_name(systemd.NAME)
    yield fake
    bus.disconnect()
    await bus.wait_for_disconnect()


@pytest.fixture
async def bus():
    connection = await MessageBus().connect()
    yield connection
    connection.disconnect()


async def test_starts_the_update_unit(manager, bus, tmp_path):
    updates = systemd.UpdateUnit(bus, tmp_path)
    await updates.start()
    assert manager.calls == [("start", "plasma-assist-update.service", "replace")]


async def test_a_failed_build_is_tried_again_only_when_the_person_asks(manager, bus, tmp_path):
    failed = tmp_path / "state" / "build-failed"
    failed.parent.mkdir()
    failed.write_text("0.2.0\nno compiler\n")
    missing = tmp_path / "state" / "missing-tools"
    missing.write_text("0.2.0\nabc\nno compiler\n")
    updates = systemd.UpdateUnit(bus, tmp_path)
    await updates.start()
    assert failed.exists() and missing.exists()
    await updates.start(asked=True)
    assert not failed.exists() and not missing.exists()


@pytest.mark.parametrize(("state", "on"), [("enabled", True), ("disabled", False), ("masked", False)])
async def test_automatic_is_the_timer_enabled(manager, bus, tmp_path, state, on):
    manager.state = state
    assert await systemd.UpdateUnit(bus, tmp_path).automatic() is on
    assert manager.calls == [("state", "plasma-assist-update.timer")]


async def test_turning_automatic_updates_off_and_on(manager, bus, tmp_path):
    updates = systemd.UpdateUnit(bus, tmp_path)
    await updates.set_automatic(False)
    assert manager.calls == [
        ("disable", ["plasma-assist-update.timer"], False),
        ("stop", "plasma-assist-update.timer", "replace"),
    ]
    assert await updates.automatic() is False
    manager.calls.clear()
    await updates.set_automatic(True)
    assert manager.calls == [
        ("enable", ["plasma-assist-update.timer"], False, True),
        ("start", "plasma-assist-update.timer", "replace"),
    ]


async def test_a_refusal_is_an_os_error(manager, bus, tmp_path):
    manager.refuse = True
    updates = systemd.UpdateUnit(bus, tmp_path)
    for call in (updates.start(), updates.automatic(), updates.set_automatic(True)):
        with pytest.raises(OSError, match="AccessDenied"):
            await call


async def test_without_systemd_it_is_an_os_error(bus, tmp_path):
    with pytest.raises(OSError):
        await systemd.UpdateUnit(bus, tmp_path).start()


async def test_status_is_what_the_last_run_recorded(tmp_path, bus):
    updates = systemd.UpdateUnit(bus, tmp_path)
    assert updates.status()["staged"] is None
    (tmp_path / "state").mkdir()
    recorded = {"staged": {"version": "0.2.0", "reason": "busy"}, "checked": "2026-12-06T04:41:00+00:00",
                "result": "deferred", "message": "busy"}  # fmt: skip
    (tmp_path / "state" / "update.json").write_text(json.dumps(recorded))
    # As a release from before "problem" recorded it, and as this one does.
    assert updates.status() == {**recorded, "problem": None}
    recorded["problem"] = {"version": "0.3.0", "kind": "build", "details": "the build failed."}
    (tmp_path / "state" / "update.json").write_text(json.dumps(recorded))
    assert updates.status() == recorded


async def nothing() -> None:
    pass


class FakeLogin(ServiceInterface):
    def __init__(self) -> None:
        super().__init__(logind.MANAGER)
        self.sleeping = True

    @signal()
    def PrepareForSleep(self) -> "b":
        return self.sleeping


@pytest.fixture
async def login():
    bus = await MessageBus().connect()
    fake = FakeLogin()
    bus.export(logind.PATH, fake)
    await bus.request_name(logind.NAME)
    yield fake
    bus.disconnect()
    await bus.wait_for_disconnect()


async def test_waking_up_is_heard_and_going_to_sleep_is_not(login, bus):
    woke: list[str] = []

    async def resumed() -> None:
        woke.append("async")

    async def system() -> MessageBus:
        return bus

    assert await logind.watch_wake(resumed, connect=system) is True
    login.sleeping = True
    login.PrepareForSleep()
    await asyncio.sleep(0.1)
    assert woke == []
    login.sleeping = False
    login.PrepareForSleep()
    await until(lambda: woke == ["async"])


async def test_without_logind_nothing_is_heard(bus):
    async def system() -> MessageBus:
        return bus

    assert await logind.watch_wake(nothing, connect=system) is False


async def test_without_a_system_bus_nothing_is_heard():
    async def no_bus() -> MessageBus:
        raise FileNotFoundError("no system bus")

    assert await logind.watch_wake(nothing, connect=no_bus) is False
