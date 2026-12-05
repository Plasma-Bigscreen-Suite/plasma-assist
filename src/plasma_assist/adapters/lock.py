"""Whether the session is locked, from org.freedesktop.ScreenSaver (KWin/KScreenLocker serve it)."""

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable

from dbus_next.aio import MessageBus
from dbus_next.errors import DBusError

log = logging.getLogger(__name__)

NAME = "org.freedesktop.ScreenSaver"
PATH = "/org/freedesktop/ScreenSaver"


class ScreenSaverLock:
    def __init__(self, bus: MessageBus) -> None:
        self._bus = bus
        self._tasks: set[asyncio.Task[None]] = set()

    async def watch(self, on_change: Callable[[bool], Awaitable[None] | None]) -> bool:
        """Whether the session is locked now; `on_change` hears of every change after. Without a
        screen saver service the session counts as unlocked."""
        try:
            introspection = await self._bus.introspect(NAME, PATH)
            screensaver = self._bus.get_proxy_object(NAME, PATH, introspection).get_interface(NAME)
            locked = bool(await screensaver.call_get_active())
        except DBusError as error:
            log.info("no screen saver service (%s): the session counts as unlocked", error.type)
            return False

        def changed(active: bool) -> None:
            result = on_change(bool(active))
            if inspect.isawaitable(result):
                task = asyncio.ensure_future(result)
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

        screensaver.on_active_changed(changed)
        return locked
