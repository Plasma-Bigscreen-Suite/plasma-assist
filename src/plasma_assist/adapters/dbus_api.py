"""The `org.bigscreen.Assist` object on the session bus (contracts.md, sections 1 and 4).

`Execute` hands the request to the service. The properties and signals are the service's
`Publisher`: `State` and `StateChanged` for everyone, `Streaming`, `Level`, `Transcript` and
`Response` for the overlay only. dbus-next reads the D-Bus types from the annotations, which are
strings such as "s": hence the lint exceptions for this file.
"""

from collections.abc import Awaitable, Callable

from dbus_next import NameFlag, RequestNameReply
from dbus_next.aio import MessageBus
from dbus_next.service import PropertyAccess, ServiceInterface, dbus_property, method, signal

from ..core import protocol

NAME = "org.bigscreen.Assist"
PATH = "/org/bigscreen/Assist"


class AlreadyRunning(Exception):
    """Another process owns org.bigscreen.Assist."""


class AssistObject(ServiceInterface):
    def __init__(self, version: str, execute: Callable[[str], Awaitable[str]]) -> None:
        super().__init__(NAME)
        self._version = version
        self._execute = execute
        self._state = "idle"
        self._streaming = False

    # The interface.

    @method()
    async def Execute(self, request: "s") -> "s":
        return await self._execute(request)

    @signal()
    def StateChanged(self):  # no arguments, so no annotation (it would be read as a D-Bus type)
        return None

    @signal()
    def Level(self, value: float) -> "d":
        return value

    @signal()
    def Transcript(self, text: str, final: bool) -> "sb":
        return [text, final]

    @signal()
    def Response(self, text: str) -> "s":
        return text

    @dbus_property(access=PropertyAccess.READ)
    def Protocol(self) -> "u":
        return protocol.PROTOCOL

    @dbus_property(access=PropertyAccess.READ)
    def Version(self) -> "s":
        return self._version

    @dbus_property(access=PropertyAccess.READ)
    def State(self) -> "s":
        return self._state

    @dbus_property(access=PropertyAccess.READ)
    def Streaming(self) -> "b":
        return self._streaming

    # The service's Publisher.

    def state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.emit_properties_changed({"State": state})
        self.StateChanged()

    def changed(self) -> None:
        self.StateChanged()

    def streaming(self, on: bool) -> None:
        if on != self._streaming:
            self._streaming = on
            self.emit_properties_changed({"Streaming": on})

    def level(self, value: float) -> None:
        self.Level(min(1.0, max(0.0, value)))

    def transcript(self, text: str, final: bool) -> None:
        self.Transcript(text, final)

    def response(self, text: str) -> None:
        self.Response(text)


async def serve(bus: MessageBus, assist: AssistObject) -> None:
    """Put `assist` on the bus and take the name, or raise AlreadyRunning. Owning the name is the
    single-instance lock, so a second service never queues for it."""
    bus.export(PATH, assist)
    reply = await bus.request_name(NAME, NameFlag.DO_NOT_QUEUE)
    if reply != RequestNameReply.PRIMARY_OWNER:
        bus.unexport(PATH, assist)
        raise AlreadyRunning(f"{NAME} is already owned by another process")
