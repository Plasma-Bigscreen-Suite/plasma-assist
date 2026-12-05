"""One `Execute` call to the running service, for the command line and the updater."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus

from .dbus_api import NAME, PATH


class Unreachable(Exception):
    """The service is not running, or did not answer in time."""


async def call(
    request: dict[str, Any],
    limit: float = 5.0,
    *,
    connect: Callable[[], Awaitable[MessageBus]] = lambda: MessageBus().connect(),
) -> dict[str, Any]:
    """The service's reply to `request`."""
    try:
        bus = await asyncio.wait_for(connect(), limit)
    except (OSError, TimeoutError) as error:
        raise Unreachable(f"the session bus is not reachable ({type(error).__name__})") from None
    try:
        message = Message(
            destination=NAME,
            path=PATH,
            interface=NAME,
            member="Execute",
            signature="s",
            body=[json.dumps(request)],
        )
        try:
            reply = await asyncio.wait_for(bus.call(message), limit)
        except TimeoutError:
            raise Unreachable("the assistant did not answer in time") from None
        if reply.message_type == MessageType.ERROR:
            raise Unreachable(f"the assistant is not running ({reply.error_name})")
        return json.loads(reply.body[0])
    finally:
        bus.disconnect()
