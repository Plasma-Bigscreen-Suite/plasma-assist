"""Whether a film has the television to itself (`org.bigscreen.ExclusiveDisplay` on the session bus),
and how it sends its sound. Asked when a turn needs to know, so nothing is followed and nothing is
kept. The service is never started for it: without an owner of the name the display is free."""

import asyncio
import json
import logging

from dbus_fast import Message, MessageFlag, MessageType, Variant
from dbus_fast.aio import MessageBus

log = logging.getLogger(__name__)

NAME = "org.bigscreen.ExclusiveDisplay"
PATH = "/org/bigscreen/ExclusiveDisplay"
OVERLAYS = "org.bigscreen.ExclusiveDisplay.Overlays"
TIMEOUT = 0.5


class ExclusiveDisplay:
    def __init__(self, bus: MessageBus, timeout: float = TIMEOUT) -> None:
        self._bus = bus
        self._timeout = timeout

    async def film_sound(self) -> str | None:
        if await self._get(NAME, "InUse") is not True:
            return None
        try:
            info = json.loads(await self._get(OVERLAYS, "Info"))  # type: ignore[arg-type]
        except (ValueError, TypeError):
            info = None
        mode = info.get("audio_mode") if isinstance(info, dict) else None
        return mode if isinstance(mode, str) else ""

    async def _get(self, interface: str, name: str) -> object:
        """A property's value; None when there is none to be had."""
        message = Message(
            destination=NAME,
            path=PATH,
            interface="org.freedesktop.DBus.Properties",
            member="Get",
            flags=MessageFlag.NO_AUTOSTART,
            signature="ss",
            body=[interface, name],
        )
        try:
            reply = await asyncio.wait_for(self._bus.call(message), self._timeout)
        except Exception as error:  # not answered, or the connection broke (dbus-fast raises several kinds)
            log.warning("whether a film has the television is not known: %s", type(error).__name__)
            return None
        assert reply is not None  # a method call expects a reply
        if reply.message_type == MessageType.ERROR or not reply.body:
            return None
        value = reply.body[0]
        return value.value if isinstance(value, Variant) else None
