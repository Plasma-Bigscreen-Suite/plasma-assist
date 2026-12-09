"""The bridge's device id, for Home Assistant to tell which television's timers are meant.

The bridge (`org.bigscreen.Bridge` on the session bus) answers `org.bigscreen.Bridge.Status.Status()`
with JSON whose `snapshot.device_id` is its own device id, readable without a token. Without the
bridge, or with an answer that has none, the id is None and Home Assistant picks the only
television there is.
"""

import asyncio
import json
import logging

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus

log = logging.getLogger(__name__)

NAME = "org.bigscreen.Bridge"
PATH = "/org/bigscreen/Bridge"
INTERFACE = "org.bigscreen.Bridge.Status"
TIMEOUT = 1.5
# The integration takes a bridge id of 1 to 128 characters.
MAX_ID = 128


async def device_id(bus: MessageBus, seconds: float = TIMEOUT) -> str | None:
    message = Message(destination=NAME, path=PATH, interface=INTERFACE, member="Status")
    try:
        reply = await asyncio.wait_for(bus.call(message), seconds)
    except Exception as error:  # not on the bus, slow, or the connection broke: no id
        log.debug("the bridge's status: %s", type(error).__name__)
        return None
    if reply is None or reply.message_type == MessageType.ERROR or reply.signature != "s":
        return None
    try:
        status = json.loads(reply.body[0])
    except ValueError:
        return None
    snapshot = status.get("snapshot") if isinstance(status, dict) else None
    found = snapshot.get("device_id") if isinstance(snapshot, dict) else None
    return found if isinstance(found, str) and 1 <= len(found.strip()) == len(found) <= MAX_ID else None
