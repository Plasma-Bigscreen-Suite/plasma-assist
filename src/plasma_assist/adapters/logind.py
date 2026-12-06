"""The computer waking from suspend, from logind's PrepareForSleep(false) on the system bus. The
television's power button suspends it, so this is when it is next switched on."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from dbus_next import BusType
from dbus_next.aio import MessageBus
from dbus_next.errors import DBusError

log = logging.getLogger(__name__)

NAME = "org.freedesktop.login1"
PATH = "/org/freedesktop/login1"
MANAGER = "org.freedesktop.login1.Manager"


async def system_bus() -> MessageBus:
    return await MessageBus(bus_type=BusType.SYSTEM).connect()


_kept: set[object] = set()


async def watch_wake(
    on_wake: Callable[[], Awaitable[None]],
    connect: Callable[[], Awaitable[MessageBus]] = system_bus,
) -> bool:
    """Call `on_wake` each time the computer has woken up. False, and nothing is heard, without a
    system bus or logind."""
    try:
        bus = await connect()
        introspection = await bus.introspect(NAME, PATH)
        manager = bus.get_proxy_object(NAME, PATH, introspection).get_interface(MANAGER)
    except (OSError, ValueError, DBusError) as error:  # ValueError: a bad bus address
        log.info("waking from suspend is not heard (%s)", error)
        return False

    def changed(sleeping: bool) -> None:
        if sleeping:
            return
        task = asyncio.ensure_future(on_wake())
        _kept.add(task)
        task.add_done_callback(_kept.discard)

    manager.on_prepare_for_sleep(changed)
    _kept.add(bus)
    return True
