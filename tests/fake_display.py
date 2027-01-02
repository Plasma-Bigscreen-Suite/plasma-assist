"""A fake `org.bigscreen.ExclusiveDisplay` on the private session bus, as far as the assistant's
service reads it: whether a film has the television, and how it sends its sound. dbus-fast reads the
D-Bus types from the annotations: hence the lint exceptions for this file."""

import json

from dbus_fast import PropertyAccess
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_property

NAME = "org.bigscreen.ExclusiveDisplay"
PATH = "/org/bigscreen/ExclusiveDisplay"


class Base(ServiceInterface):
    def __init__(self, in_use: bool) -> None:
        super().__init__(NAME)
        self.in_use = in_use

    @dbus_property(access=PropertyAccess.READ)
    def InUse(self) -> "b":
        return self.in_use


class Overlays(ServiceInterface):
    def __init__(self, info: str) -> None:
        super().__init__(f"{NAME}.Overlays")
        self.info = info

    @dbus_property(access=PropertyAccess.READ)
    def Info(self) -> "s":
        return self.info


class FakeDisplay:
    """`overlays` False: a service from before images over the film."""

    def __init__(self, audio_mode: str = "pcm", *, in_use: bool = True, overlays: bool = True) -> None:
        self.base = Base(in_use)
        self.overlays = Overlays(json.dumps({"audio_mode": audio_mode})) if overlays else None
        self.bus: MessageBus | None = None

    async def start(self) -> "FakeDisplay":
        self.bus = await MessageBus().connect()
        self.bus.export(PATH, self.base)
        if self.overlays is not None:
            self.bus.export(PATH, self.overlays)
        await self.bus.request_name(NAME)
        return self

    def stop(self) -> None:
        assert self.bus is not None
        self.bus.disconnect()
