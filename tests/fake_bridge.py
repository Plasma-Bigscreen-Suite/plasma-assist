"""A fake bridge on the private session bus: `org.bigscreen.Bridge` with the read-only
`org.bigscreen.Bridge.Status.Status()` (bigscreen-bridge `status.py`), whose JSON has the bridge's
device id in `snapshot.device_id`."""

import json

from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method

NAME = "org.bigscreen.Bridge"
PATH = "/org/bigscreen/Bridge"
INTERFACE = "org.bigscreen.Bridge.Status"
BRIDGE = "6a1c4e1e-1f2b-4f7b-9a66-1c2d3e4f5a6b"


class FakeBridge(ServiceInterface):
    def __init__(self, device_id: str = BRIDGE) -> None:
        super().__init__(INTERFACE)
        self.answer = json.dumps({"snapshot": {"device_id": device_id}, "diagnostics": {}, "pairing": None})
        self.bus: MessageBus | None = None

    @method()
    def Status(self) -> "s":  # noqa: F821
        return self.answer

    async def start(self) -> "FakeBridge":
        self.bus = await MessageBus().connect()
        self.bus.export(PATH, self)
        await self.bus.request_name(NAME)
        return self

    def stop(self) -> None:
        assert self.bus is not None
        self.bus.disconnect()
