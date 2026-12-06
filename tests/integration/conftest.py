"""Whole turns: the real plasma-assist-voice and plasma-assist programs, the fake Home Assistant run
as a program, and the stub PipeWire tools and overlay, all on the private session bus with a
private HOME. Nothing here records, plays or shows anything."""

import asyncio
import contextlib
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from plasma_assist.adapters.files import CredentialsFile

ROOT = Path(__file__).resolve().parents[2]
STUBS = ROOT / "tests" / "fixtures" / "bin"
AUDIO = ROOT / "tests" / "fixtures" / "audio"
TOKEN = "eyJhbGciOiJIUzI1NiJ9." + "i" * 100


class Harness:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        runtime = tmp_path / "runtime"
        runtime.mkdir(mode=0o700)
        self.stub_log = tmp_path / "stubs.jsonl"
        self.pw_state = tmp_path / "pipewire.json"
        self.pw(volumes={}, nodes=[], sources=["@DEFAULT_AUDIO_SOURCE@"])
        self.env = {
            **os.environ,
            "HOME": str(tmp_path / "home"),
            "XDG_CONFIG_HOME": str(tmp_path / "config"),
            "XDG_DATA_HOME": str(tmp_path / "data"),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
            "XDG_STATE_HOME": str(tmp_path / "state"),
            "XDG_RUNTIME_DIR": str(runtime),
            # The service listens to logind on the system bus: here the private bus stands in.
            "DBUS_SYSTEM_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
            "PATH": f"{STUBS}{os.pathsep}{os.environ['PATH']}",
            "PYTHONPATH": f"{ROOT / 'src'}{os.pathsep}{ROOT}",
            "STUB_LOG": str(self.stub_log),
            "STUB_PW_STATE": str(self.pw_state),
            "STUB_SPEED": "4",
        }
        self.scenario = tmp_path / "scenario.json"
        self.fake_log = Path(f"{self.scenario}.log.json")
        self.processes: list[asyncio.subprocess.Process] = []
        self.service: asyncio.subprocess.Process | None = None
        self.url = ""

    # Set-up.

    def pw(self, **state: Any) -> None:
        self.pw_state.write_text(json.dumps(state))

    def settings(self, **values: Any) -> None:
        path = self.tmp / "config" / "plasma-assist" / "settings.json"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps(values))

    def credentials(self, url: str, token: str = TOKEN) -> None:
        CredentialsFile(self.tmp / "config" / "plasma-assist" / "credentials.json").save(url, token)

    async def home_assistant(self, **behaviour: Any) -> str:
        self.scenario.write_text(json.dumps({"token": TOKEN, **behaviour}))
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "tests.fake_ha", str(self.scenario),
            cwd=ROOT, env=self.env, stdout=asyncio.subprocess.PIPE,
        )  # fmt: skip
        self.processes.append(process)
        line = await asyncio.wait_for(process.stdout.readline(), 20)
        self.url = f"http://127.0.0.1:{int(line.split()[1])}"
        return self.url

    async def start(self, *, connected: bool = True) -> None:
        log = (self.tmp / "service.log").open("ab")
        self.service = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "plasma_assist.cli", "voice", cwd=self.tmp, env=self.env, stderr=log
        )
        log.close()
        self.processes.append(self.service)
        await self.until(lambda state: state["ready"], what="the service to start")
        if connected:
            await self.until(lambda state: state["home_assistant"]["connected"], what="Home Assistant")

    async def stop(self) -> int:
        """SIGTERM, as systemd does; the service stops cleanly (and so writes its coverage data)."""
        assert self.service is not None
        self.service.send_signal(signal.SIGTERM)
        code = await asyncio.wait_for(self.service.wait(), 15)
        assert code == 0, f"the service exited with {code}\n{self.service_log()}"
        return code

    async def close(self) -> None:
        for process in self.processes:
            if process.returncode is None:
                process.send_signal(signal.SIGTERM)
                try:
                    await asyncio.wait_for(process.wait(), 15)
                except TimeoutError:
                    process.kill()
                    await process.wait()

    # Driving.

    async def command(self, *argv: str) -> tuple[int, str, str]:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "plasma_assist.cli", *argv,
            cwd=self.tmp, env=self.env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        out, err = await asyncio.wait_for(process.communicate(), 30)
        return process.returncode, out.decode(), err.decode()

    async def state(self) -> dict[str, Any] | None:
        code, out, _ = await self.command("state")
        return json.loads(out) if code == 0 else None

    async def until(self, condition, *, what: str, limit: float = 20.0) -> dict[str, Any]:
        deadline = time.monotonic() + limit
        while True:
            state = await self.state()
            if state is not None and condition(state):
                return state
            if time.monotonic() > deadline:
                raise AssertionError(
                    f"timed out waiting for {what}; last state {state}\n{self.service_log()}"
                )
            await asyncio.sleep(0.1)

    async def states_until_idle(self, limit: float = 20.0) -> list[str]:
        """Poll the state until it is idle again; the distinct states seen on the way."""
        seen: list[str] = []
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            state = await self.state()
            if state is not None and (not seen or seen[-1] != state["state"]):
                seen.append(state["state"])
            if seen and seen[-1] == "idle" and len(seen) > 1:
                return seen
            await asyncio.sleep(0.05)
        raise AssertionError(f"never idle again: {seen}\n{self.service_log()}")

    # Looking.

    def fake(self) -> dict[str, Any]:
        return json.loads(self.fake_log.read_text()) if self.fake_log.exists() else {}

    def run_audio(self, run_id: int | str) -> bytes:
        path = Path(f"{self.fake_log}.audio-{run_id}.raw")
        return path.read_bytes() if path.exists() else b""

    def stubs(self, tool: str | None = None) -> list[dict[str, Any]]:
        if not self.stub_log.exists():
            return []
        entries = [json.loads(line) for line in self.stub_log.read_text().splitlines()]
        return [entry for entry in entries if tool is None or entry["tool"] == tool]

    def service_log(self) -> str:
        path = self.tmp / "service.log"
        return path.read_text(errors="replace") if path.exists() else ""


@pytest.fixture
async def harness(tmp_path):
    h = Harness(tmp_path)
    yield h
    await h.close()
    assert TOKEN not in h.service_log()


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with contextlib.suppress(OSError):
        # A zombie (exited, not yet reaped by the service) counts as gone.
        status = Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].split()[0]
        return status != "Z"
    return True
