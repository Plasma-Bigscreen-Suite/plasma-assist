"""One call to the running service, for the command line and the updater: `Execute`, or
`OpenSettings` of the local interface."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus

from .dbus_api import ERROR, LOCAL, NAME, PATH

Connect = Callable[[], Awaitable[MessageBus]]


class Unreachable(Exception):
    """The service is not running, or did not answer in time."""


class Refused(Exception):
    """The service answered with one of its own errors; the text is its message."""


async def _call(message: Message, limit: float, connect: Connect) -> Message:
    try:
        bus = await asyncio.wait_for(connect(), limit)
    except (OSError, TimeoutError) as error:
        raise Unreachable(f"the session bus is not reachable ({type(error).__name__})") from None
    try:
        try:
            reply = await asyncio.wait_for(bus.call(message), limit)
        except TimeoutError:
            raise Unreachable("the assistant did not answer in time") from None
        if reply.message_type == MessageType.ERROR:
            if reply.error_name.startswith(f"{ERROR}."):
                raise Refused(reply.body[0] if reply.body else reply.error_name)
            raise Unreachable(f"the assistant is not running ({reply.error_name})")
        return reply
    finally:
        bus.disconnect()


async def call(
    request: dict[str, Any],
    limit: float = 5.0,
    *,
    connect: Connect = lambda: MessageBus().connect(),
) -> dict[str, Any]:
    """The service's reply to `request`."""
    message = Message(
        destination=NAME,
        path=PATH,
        interface=NAME,
        member="Execute",
        signature="s",
        body=[json.dumps(request)],
    )
    reply = await _call(message, limit, connect)
    return json.loads(reply.body[0])


async def open_settings(limit: float = 5.0, *, connect: Connect = lambda: MessageBus().connect()) -> None:
    """Ask the service to show its settings window; Refused (locked, not installed) or Unreachable."""
    await _call(Message(destination=NAME, path=PATH, interface=LOCAL, member="OpenSettings"), limit, connect)
