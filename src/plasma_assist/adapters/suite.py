"""The nightly update where the suite runs the services instead of systemd: its command
`bigscreen-suite service` does what systemctl does (the suite's docs/contracts.md, section 19)."""

import asyncio
import json
from pathlib import Path
from typing import Any

from .. import update

TIMEOUT = 60.0  # longer than the suite waits for a program that does not end


class SuiteUpdates:
    def __init__(self, data: Path, command: str | None = None) -> None:
        self._data = data
        self._command = command or update.suite_command()

    def status(self) -> dict[str, Any]:
        return update.status(self._data)

    async def _run(self, *arguments: str) -> tuple[int, str]:
        process = await asyncio.create_subprocess_exec(
            self._command, "service", *arguments,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        )  # fmt: skip
        try:
            said, _ = await asyncio.wait_for(process.communicate(), TIMEOUT)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise OSError("bigscreen-suite took too long") from None
        return process.returncode or 0, said.decode(errors="replace")

    async def _ask(self, *arguments: str) -> None:
        code, _ = await self._run(*arguments)
        if code != 0:
            raise OSError(f"bigscreen-suite service {arguments[0]}: exit status {code}")

    async def start(self, *, asked: bool = False) -> None:
        if asked:
            update.forget_failed_build(self._data)
        await self._ask("start", update.UPDATE_UNIT)

    async def automatic(self) -> bool:
        code, said = await self._run("status", update.TIMER, "--json")
        try:
            timer = json.loads(said)
        except ValueError:
            timer = None
        # 0: it is on, 3: it is not.
        if code not in (0, 3) or not isinstance(timer, dict):
            raise OSError(f"bigscreen-suite does not know {update.TIMER}")
        return timer.get("enabled") is True

    async def set_automatic(self, on: bool) -> None:
        await self._ask("auto-update", update.TIMER, "on" if on else "off")
