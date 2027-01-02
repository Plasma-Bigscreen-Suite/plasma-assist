"""Runs plasma-assist-settings, the settings window, one at a time.

The window is an ordinary program that talks to the service over D-Bus only. Asking for it while it
runs raises it instead (the `Raise` signal of org.bigscreen.Assist.Local, which the window obeys).
The service closes it when the session locks and when the service stops. A window that is not made for
this system (fits.py) is never started."""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

from . import fits

log = logging.getLogger(__name__)

STOP_GRACE = 2.0


class SettingsProcess:
    def __init__(
        self,
        program: str,
        *,
        on_raise: Callable[[], None],
        check: Callable[[str], Awaitable[str | None]] = fits.problem,
    ) -> None:
        self.program = program
        self._check = check
        self._turn = asyncio.Lock()  # one opening or closing at a time: a second window never starts
        self._on_raise = on_raise
        self._process: asyncio.subprocess.Process | None = None
        self._reaper: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._process is not None

    async def open(self) -> None:
        """Start the window, or raise the one that runs. OSError when it cannot be started."""
        async with self._turn:
            await self._open()

    async def _open(self) -> None:
        if self._process is not None:
            self._on_raise()
            return
        if reason := await self._check(self.program):
            raise OSError(reason)
        process = await asyncio.create_subprocess_exec(self.program, stdin=asyncio.subprocess.DEVNULL)
        self._process = process
        self._reaper = asyncio.create_task(self._reap(process))
        log.info("the settings window opened")

    async def _reap(self, process: asyncio.subprocess.Process) -> None:
        code = await process.wait()
        if self._process is process:
            self._process = None
            self._reaper = None
            log.info("the settings window closed (exit code %s)", code)

    async def close(self) -> None:
        async with self._turn:
            await self._close()

    async def _close(self) -> None:
        process, reaper = self._process, self._reaper
        self._process = self._reaper = None
        if process is None:
            return
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), STOP_GRACE)
        except TimeoutError:
            process.kill()
            await process.wait()
        assert reaper is not None  # set together with the process
        await reaper
