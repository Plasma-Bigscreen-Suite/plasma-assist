"""The settings window's process, with a stand-in program: one at a time, raised when asked again,
closed on request (also one that ignores SIGTERM)."""

import asyncio
import os
import stat

import pytest

from plasma_assist.adapters import window
from plasma_assist.adapters.window import SettingsProcess
from tests.helpers import until


def program(tmp_path, body: str):
    path = tmp_path / "plasma-assist-settings"
    path.write_text(f"#!/bin/sh\necho started >> {tmp_path}/log\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def starts(tmp_path) -> int:
    log = tmp_path / "log"
    return len(log.read_text().splitlines()) if log.exists() else 0


async def test_one_window_and_raise_when_asked_again(tmp_path):
    raised = []
    process = SettingsProcess(program(tmp_path, "exec sleep 30"), on_raise=lambda: raised.append(1))
    await process.open()
    await until(lambda: starts(tmp_path) == 1)
    await process.open()
    assert raised == [1] and process.running
    await process.close()
    assert not process.running
    await process.close()  # nothing open: nothing to do


async def test_a_window_that_closes_by_itself_can_open_again(tmp_path):
    process = SettingsProcess(program(tmp_path, "exit 0"), on_raise=lambda: None)
    await process.open()
    await until(lambda: not process.running)
    await process.open()
    await until(lambda: starts(tmp_path) == 2)
    await process.close()


async def test_a_stubborn_window_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(window, "STOP_GRACE", 0.2)
    process = SettingsProcess(program(tmp_path, "trap '' TERM\nwhile :; do sleep 0.05; done"), on_raise=None)
    await process.open()
    await until(lambda: starts(tmp_path) == 1)
    await asyncio.sleep(0.1)  # the trap is set
    await process.close()
    assert not process.running


async def test_a_missing_program_is_an_os_error(tmp_path):
    process = SettingsProcess(str(tmp_path / "nowhere"), on_raise=lambda: None)
    with pytest.raises(OSError):
        await process.open()
    assert not process.running
    assert not os.path.exists(tmp_path / "log")
