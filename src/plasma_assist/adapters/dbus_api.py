"""The `org.bigscreen.Assist` object on the session bus (contracts.md, sections 1 and 4).

`Execute` hands the request to the service. The properties and signals are the service's
`Publisher`: `State` and `StateChanged` for everyone, `Streaming`, `Level`, `Transcript` and
`Response` for the overlay only. `org.bigscreen.Assist.Local` on the same object is for the
settings window (contracts.md, section 3 has Ambient's): the bridge does not forward it.
dbus-next reads the D-Bus types from the annotations, which are
strings such as "s": hence the lint exceptions for this file.
"""

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from dbus_next import NameFlag, RequestNameReply
from dbus_next.aio import MessageBus
from dbus_next.errors import DBusError
from dbus_next.service import PropertyAccess, ServiceInterface, dbus_property, method, signal

from ..core import protocol
from ..core.protocol import Refusal

if TYPE_CHECKING:
    from ..local import Local

NAME = "org.bigscreen.Assist"
PATH = "/org/bigscreen/Assist"
LOCAL = f"{NAME}.Local"
ERROR = f"{NAME}.Error"


def error_name(code: str) -> str:
    """The D-Bus error for a refusal: `locked` is org.bigscreen.Assist.Error.Locked."""
    return f"{ERROR}.{code.title().replace('_', '')}"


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


class LocalObject(ServiceInterface):
    """org.bigscreen.Assist.Local: the settings window's methods. Each answers with JSON text (see
    local.py), except OpenSettings, which fails with an org.bigscreen.Assist.Error.* error."""

    def __init__(self) -> None:
        super().__init__(LOCAL)
        self.local: Local | None = None

    def _ready(self) -> "Local":
        if self.local is None:
            raise DBusError(error_name("not_ready"), "the assistant is starting")
        return self.local

    @method()
    async def OpenSettings(self):  # no arguments and no result, so no annotations
        try:
            await self._ready().open_settings()
        except Refusal as refusal:
            raise DBusError(error_name(refusal.code), refusal.message) from None

    @method()
    async def GetSettings(self) -> "s":
        return await self._ready().get_settings()

    @method()
    async def Configure(self, values: "s") -> "s":
        return await self._ready().configure(values)

    @method()
    async def Reset(self, names: "s") -> "s":
        return await self._ready().reset(names)

    @method()
    async def TestConnection(self, url: "s", token: "s") -> "s":
        return await self._ready().test_connection(url, token)

    @method()
    async def SaveCredentials(self, url: "s", token: "s") -> "s":
        return await self._ready().save_credentials(url, token)

    @method()
    async def ForgetHomeAssistant(self) -> "s":
        return await self._ready().forget()

    @method()
    async def Pipelines(self) -> "s":
        return await self._ready().pipelines()

    @method()
    async def Microphones(self) -> "s":
        return await self._ready().microphones()

    @method()
    async def TestMicrophone(self, on: "b") -> "s":
        return await self._ready().test_microphone(on)

    @method()
    async def UpdateNow(self) -> "s":
        return await self._ready().update_now()

    @method()
    async def SetAutomaticUpdates(self, on: "b") -> "s":
        return await self._ready().set_automatic_updates(on)

    @signal()
    def Raise(self):  # the open window comes to the front
        return None


async def serve(bus: MessageBus, assist: AssistObject, local: LocalObject | None = None) -> None:
    """Put `assist` (and `local`) on the bus and take the name, or raise AlreadyRunning. Owning the
    name is the single-instance lock, so a second service never queues for it."""
    bus.export(PATH, assist)
    if local is not None:
        bus.export(PATH, local)
    reply = await bus.request_name(NAME, NameFlag.DO_NOT_QUEUE)
    if reply != RequestNameReply.PRIMARY_OWNER:
        bus.unexport(PATH)
        raise AlreadyRunning(f"{NAME} is already owned by another process")
