"""Runs plasma-assist-overlay for as long as the service runs, and restarts it if it stops.

The overlay is started once with the appearance settings as options and stays running: it shows
nothing while the state is idle. A crash is followed by a restart after 1, 2, 5 or 10 seconds; after
five exits within a minute the supervisor gives up (one warning) until the service restarts. One that
is not made for this system (fits.py) is never started.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from . import fits

log = logging.getLogger(__name__)

DELAYS = (1.0, 2.0, 5.0, 10.0)
GIVE_UP_EXITS = 5
GIVE_UP_WINDOW = 60.0
STOP_GRACE = 2.0


def arguments(appearance: dict[str, Any]) -> list[str]:
    return [
        "--colors",
        ",".join(appearance["colors"]),
        "--intensity",
        str(appearance["intensity"]),
        "--text-scale",
        str(appearance["text_scale"]),
        "--motion",
        appearance["motion"],
        "--overscan",
        str(appearance["overscan"]),
    ]


class OverlayProcess:
    def __init__(
        self,
        program: str = "plasma-assist-overlay",
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        check: Callable[[str], Awaitable[str | None]] = fits.problem,
    ) -> None:
        self.program = program
        self._check = check
        self._sleep = sleep
        self._clock = clock
        self._process: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task[None] | None = None

    async def start(self, appearance: dict[str, Any]) -> None:
        await self.stop()
        self._task = asyncio.create_task(self._supervise([self.program, *arguments(appearance)]))

    async def _supervise(self, argv: list[str]) -> None:
        if reason := await self._check(argv[0]):
            log.warning("the overlay is not started (%s); the assistant runs without it", reason)
            return
        exits: list[float] = []
        while True:
            try:
                self._process = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL)
            except OSError as error:
                log.warning("the overlay cannot be started (%s); the assistant runs without it", error)
                return
            code = await self._process.wait()
            now = self._clock()
            exits = [when for when in exits if now - when < GIVE_UP_WINDOW] + [now]
            if len(exits) >= GIVE_UP_EXITS:
                log.warning(
                    "the overlay stopped %d times within a minute (exit code %s); not restarting it",
                    len(exits),
                    code,
                )
                return
            delay = DELAYS[min(len(exits), len(DELAYS)) - 1]
            log.info("the overlay stopped (exit code %s); restarting it in %g s", code, delay)
            await self._sleep(delay)

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        process, self._process = self._process, None
        if process is None or process.returncode is not None:
            return
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), STOP_GRACE)
        except TimeoutError:
            process.kill()
            await process.wait()
