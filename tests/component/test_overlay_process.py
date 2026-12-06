"""The overlay supervisor against the stub plasma-assist-overlay (tests/fixtures/bin)."""

import asyncio
import json
import logging
import os
from pathlib import Path

import pytest

from plasma_assist.adapters import overlay
from plasma_assist.adapters.overlay import OverlayProcess
from plasma_assist.core.settings import Settings
from tests.helpers import until

STUB = str(Path(__file__).parent.parent / "fixtures" / "bin" / "plasma-assist-overlay")


@pytest.fixture
def log(tmp_path, monkeypatch):
    path = tmp_path / "log.jsonl"
    monkeypatch.setenv("STUB_LOG", str(path))

    def entries():
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    return entries


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_started_with_the_appearance_and_stopped(log):
    process = OverlayProcess(STUB)
    settings = Settings(colors=("#112233", "#445566"), motion="reduced", intensity=0.5, overscan=0.04)
    await process.start(settings.appearance())
    await until(lambda: log())
    (entry,) = log()
    assert entry["argv"] == [
        "--colors",
        "#112233,#445566",
        "--intensity",
        "0.5",
        "--text-scale",
        str(settings.text_scale),
        "--motion",
        "reduced",
        "--overscan",
        "0.04",
    ]
    await process.stop()
    assert not alive(entry["pid"])
    await process.stop()  # twice is harmless


async def test_restarts_with_back_off_then_gives_up(log, monkeypatch, caplog):
    monkeypatch.setenv("STUB_OVERLAY_EXIT", "1")
    delays = []
    now = [0.0]

    async def sleep(seconds):
        delays.append(seconds)
        now[0] += seconds

    process = OverlayProcess(STUB, sleep=sleep, clock=lambda: now[0])
    await process.start(Settings().appearance())
    await until(lambda: process._task.done())
    assert delays == [1.0, 2.0, 5.0, 10.0]
    assert len(log()) == 5
    assert caplog.text.count("not restarting it") == 1


async def test_exits_far_apart_keep_restarting(log, monkeypatch):
    monkeypatch.setenv("STUB_OVERLAY_EXIT", "1")
    delays = []
    now = [0.0]

    async def sleep(seconds):
        delays.append(seconds)
        now[0] += 100  # long after
        if len(delays) == 7:
            await asyncio.Event().wait()

    process = OverlayProcess(STUB, sleep=sleep, clock=lambda: now[0])
    await process.start(Settings().appearance())
    await until(lambda: len(delays) == 7)
    assert delays == [1.0] * 7
    await process.stop()


async def test_a_stubborn_overlay_is_killed(log, monkeypatch):
    monkeypatch.setenv("STUB_OVERLAY_STUBBORN", "1")
    monkeypatch.setattr(overlay, "STOP_GRACE", 0.2)
    process = OverlayProcess(STUB)
    await process.start(Settings().appearance())
    await until(lambda: log())
    child = process._process
    await process.stop()
    assert child.returncode == -9


async def test_missing_program_warns_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    process = OverlayProcess(str(tmp_path / "nowhere"))
    await process.start(Settings().appearance())
    await until(lambda: process._task.done())
    assert caplog.text.count("cannot be started") == 1
    await process.stop()
