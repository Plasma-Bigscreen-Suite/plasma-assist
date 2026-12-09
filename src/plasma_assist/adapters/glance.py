"""Glance (org.bigscreen.Glance on the session bus, contracts.md sections 1 and 2): the assistant
opens its cards there and closes them again, and follows its state to notice a card closed by
Glance itself (its own Back, while it has the keyboard).

Requests are `Execute` calls with a fresh id each; nothing here starts Glance: without it on the
bus every call fails at once (`unavailable`), `state` says None, and the answer stays compact.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import Callable
from typing import Any

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus

from ..ports import GlanceError

log = logging.getLogger(__name__)

NAME = "org.bigscreen.Glance"
PATH = "/org/bigscreen/Glance"
BUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
# get_state never blocks (contracts.md, section 1); dismissing is quick.
TIMEOUT = 1.5
# Opening may wait for the bridge to pause what plays (contracts.md, section 5: up to 1.5 s) first.
OPEN_TIMEOUT = 5.0
RULES = (
    f"type='signal',interface='{NAME}',path='{PATH}',member='StateChanged'",
    f"type='signal',sender='{BUS}',interface='{BUS}',member='NameOwnerChanged',arg0='{NAME}'",
)


class GlanceClient:
    def __init__(self, bus: MessageBus, timeout: float = TIMEOUT, open_timeout: float = OPEN_TIMEOUT) -> None:
        self.bus = bus
        self.timeout = timeout
        self.open_timeout = open_timeout
        self._on_change: Callable[[], None] | None = None

    async def _execute(self, seconds: float, command: str, **arguments: Any) -> dict[str, Any]:
        request = {"id": uuid.uuid4().hex, "command": command, **arguments}
        message = Message(
            destination=NAME,
            path=PATH,
            interface=NAME,
            member="Execute",
            signature="s",
            body=[json.dumps(request)],
        )
        try:
            reply = await asyncio.wait_for(self.bus.call(message), seconds)
        except TimeoutError:
            raise GlanceError("timeout", f"{command} was not answered") from None
        except Exception as error:  # a closed or broken connection: dbus-next raises several kinds
            raise GlanceError("unavailable", type(error).__name__) from None
        assert reply is not None  # a method call expects a reply
        if reply.message_type == MessageType.ERROR:
            raise GlanceError("unavailable", reply.error_name or "")
        try:
            decoded = json.loads(reply.body[0])
        except (ValueError, TypeError, IndexError):
            decoded = None
        if not isinstance(decoded, dict):
            raise GlanceError("internal", "the reply is not a JSON object")
        result = decoded.get("result")
        if decoded.get("ok") is True and isinstance(result, dict):
            return result
        error = decoded.get("error") if isinstance(decoded.get("error"), dict) else {}
        raise GlanceError(str(error.get("code") or "internal")[:64], str(error.get("message") or "")[:300])

    async def state(self) -> dict[str, Any] | None:
        try:
            return await self._execute(self.timeout, "get_state")
        except GlanceError as error:
            log.debug("Glance's state: %s", error)
            return None

    async def open(self, experience: str, params: dict[str, Any], presentation: str) -> str:
        result = await self._execute(
            self.open_timeout, "open", experience=experience, params=params, presentation=presentation
        )
        overlay_id = result.get("overlay_id")
        if not isinstance(overlay_id, str) or not overlay_id:
            raise GlanceError("internal", "open answered without an overlay id")
        return overlay_id

    async def dismiss(self, overlay_id: str) -> None:
        try:
            await self._execute(self.timeout, "dismiss", overlay_id=overlay_id)
        except GlanceError as error:
            log.debug("dismissing a card on Glance: %s", error)

    async def watch(self, on_change: Callable[[], None]) -> None:
        self._on_change = on_change
        self.bus.add_message_handler(self._handle)
        for rule in RULES:
            await self.bus.call(
                Message(
                    destination=BUS,
                    path=BUS_PATH,
                    interface=BUS,
                    member="AddMatch",
                    signature="s",
                    body=[rule],
                )
            )

    def _handle(self, message: Message) -> None:
        if message.message_type != MessageType.SIGNAL:
            return
        changed = message.interface == NAME and message.path == PATH and message.member == "StateChanged"
        moved = (
            message.sender == BUS
            and message.member == "NameOwnerChanged"
            and message.signature == "sss"
            and message.body[0] == NAME
        )
        if changed or moved:
            assert self._on_change is not None  # the handler is added by watch
            self._on_change()
