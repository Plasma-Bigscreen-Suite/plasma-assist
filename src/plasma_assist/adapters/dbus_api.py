"""The `org.bigscreen.Assist` object on the session bus (contracts.md, sections 1 and 4).

`Execute` hands the request to the service. The properties and signals are the service's
`Publisher`: `State` and `StateChanged` for everyone; `Presented` (something of the assistant is
on screen: the remote sends Back here while it is true) and `Expandable` (the answer on screen
has a card) for the remote's button conditions too; `Streaming`, `Expanded`, `Level`,
`Transcript` and `Response` for the overlay only. `org.bigscreen.Assist.Local` on the same object is for the
settings window (contracts.md, section 3 has Ambient's): the bridge does not forward it.
`org.bigscreen.Assist.Input` is for Couchloom Cast (section 4): `Open` hands over a turn, with a socket.
dbus-fast reads the D-Bus types from the annotations, which are
strings such as "s": hence the lint exceptions for this file.

Who called: a held turn belongs to the connection that asked for it (service.py). dbus-fast does
not hand a method the message it came in, so a message handler, which the bus runs for every
message just before the method's task is created, puts the sender in CALLER; the task copies the
context when it is created, so each `Execute` and each `Open` reads its own sender. The
same handler reports the connections that close (`NameOwnerChanged` with no new owner).
"""

import os
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import TYPE_CHECKING

from dbus_fast import ErrorType, Message, MessageType, NameFlag, RequestNameReply
from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusError
from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_property, method, signal

from ..core import protocol
from ..core.protocol import Refusal

if TYPE_CHECKING:
    from ..local import Local

NAME = "org.bigscreen.Assist"
PATH = "/org/bigscreen/Assist"
LOCAL = f"{NAME}.Local"
INPUT = f"{NAME}.Input"
# Who may hand over a turn: the connection that owns this name.
CAST = "org.bigscreen.Cast"
ERROR = f"{NAME}.Error"
BUS = "org.freedesktop.DBus"
GONE_RULE = f"type='signal',sender='{BUS}',interface='{BUS}',member='NameOwnerChanged'"
# The unique bus name of the sender of the Execute call being carried out.
CALLER: ContextVar[str | None] = ContextVar("caller", default=None)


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
        self._mode = ""
        self._awaiting = False
        self._presented = False
        self._expanded = ""
        self._expandable = False
        self._origin = ""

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

    @signal()
    def Playback(self, status: str) -> "s":
        return status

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

    @dbus_property(access=PropertyAccess.READ)
    def Mode(self) -> "s":
        return self._mode

    @dbus_property(access=PropertyAccess.READ)
    def AwaitingReply(self) -> "b":
        return self._awaiting

    @dbus_property(access=PropertyAccess.READ)
    def Presented(self) -> "b":
        return self._presented

    @dbus_property(access=PropertyAccess.READ)
    def Expanded(self) -> "s":
        return self._expanded

    @dbus_property(access=PropertyAccess.READ)
    def Expandable(self) -> "b":
        return self._expandable

    @dbus_property(access=PropertyAccess.READ)
    def Origin(self) -> "s":
        return self._origin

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

    def mode(self, mode: str) -> None:
        if mode != self._mode:
            self._mode = mode
            self.emit_properties_changed({"Mode": mode})

    def awaiting_reply(self, on: bool) -> None:
        if on != self._awaiting:
            self._awaiting = on
            self.emit_properties_changed({"AwaitingReply": on})

    def presented(self, on: bool) -> None:
        if on != self._presented:
            self._presented = on
            self.emit_properties_changed({"Presented": on})

    def expanded(self, experience: str) -> None:
        if experience != self._expanded:
            self._expanded = experience
            self.emit_properties_changed({"Expanded": experience})

    def expandable(self, on: bool) -> None:
        if on != self._expandable:
            self._expandable = on
            self.emit_properties_changed({"Expandable": on})

    def origin(self, label: str) -> None:
        if label != self._origin:
            self._origin = label
            self.emit_properties_changed({"Origin": label})

    def level(self, value: float) -> None:
        self.Level(min(1.0, max(0.0, value)))

    def transcript(self, text: str, final: bool) -> None:
        self.Transcript(text, final)

    def response(self, text: str) -> None:
        self.Response(text)

    def playback(self, status: str) -> None:
        self.Playback(status)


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


class InputObject(ServiceInterface):
    """org.bigscreen.Assist.Input: Couchloom Cast hands over a phone's turn. `open` gets the request and
    the descriptor of the stream, which is then its to close, and answers with the reply."""

    def __init__(self) -> None:
        super().__init__(INPUT)
        self.open: Callable[[str, int], Awaitable[str]] | None = None

    @method()
    async def Open(self, request: "s", stream: "h") -> "s":
        if self.open is None:
            os.close(stream)
            return protocol.error("", "not_ready", "the assistant is starting")
        return await self.open(request, stream)


def refuse_descriptors(message: Message) -> Message | None:
    """Close the descriptors of a message that is not a proper `Open`: dbus-fast hands them to nobody,
    and they would stay open. An `Open` that names anything but its one descriptor is answered here."""
    if not message.unix_fds and message.member != "Open":
        return None
    call = message.message_type == MessageType.METHOD_CALL
    known = (message.path, message.interface, message.member, message.signature)
    is_open = call and known == (PATH, INPUT, "Open", "sh")
    if is_open and len(message.unix_fds) == 1 and message.body[1] == 0:
        return None
    for descriptor in message.unix_fds:
        os.close(descriptor)
    if is_open:
        return Message.new_error(message, ErrorType.INVALID_ARGS, "Open takes one descriptor")
    return None


async def owner(bus: MessageBus, name: str) -> str | None:
    """The unique name of the connection that owns `name` now."""
    reply = await bus.call(
        Message(
            destination=BUS,
            path="/org/freedesktop/DBus",
            interface=BUS,
            member="GetNameOwner",
            signature="s",
            body=[name],
        )
    )
    return reply.body[0] if reply.message_type == MessageType.METHOD_RETURN else None


def watch_callers(bus: MessageBus, gone: Callable[[str], None]) -> Callable[[Message], None]:
    """Set CALLER for every Execute and Open call on PATH, and call `gone` with the unique name of every
    connection that closes. Returns the handler (to remove it again)."""

    def handler(message: Message) -> None:
        if message.message_type == MessageType.METHOD_CALL:
            if message.path == PATH and message.member in ("Execute", "Open"):
                CALLER.set(message.sender)
        elif (
            message.message_type == MessageType.SIGNAL
            and message.sender == BUS
            and message.member == "NameOwnerChanged"
            and message.signature == "sss"
        ):
            name, _, new_owner = message.body
            if name.startswith(":") and not new_owner:
                gone(name)

    bus.add_message_handler(handler)
    return handler


async def serve(
    bus: MessageBus,
    assist: AssistObject,
    local: LocalObject | None = None,
    gone: Callable[[str], None] | None = None,
    source: InputObject | None = None,
) -> None:
    """Put `assist` (and `local`, and `source`) on the bus and take the name, or raise
    AlreadyRunning. Owning the name is the single-instance lock, so a second service never queues
    for it. `gone` is called with the unique name of each connection to the bus that closes (see
    watch_callers)."""
    if gone is not None:
        watch_callers(bus, gone)
        await bus.call(
            Message(
                destination=BUS,
                path="/org/freedesktop/DBus",
                interface=BUS,
                member="AddMatch",
                signature="s",
                body=[GONE_RULE],
            )
        )
    bus.export(PATH, assist)
    if local is not None:
        bus.export(PATH, local)
    if source is not None:
        bus.add_message_handler(refuse_descriptors)
        bus.export(PATH, source)
    reply = await bus.request_name(NAME, NameFlag.DO_NOT_QUEUE)
    if reply != RequestNameReply.PRIMARY_OWNER:
        bus.unexport(PATH)
        raise AlreadyRunning(f"{NAME} is already owned by another process")
