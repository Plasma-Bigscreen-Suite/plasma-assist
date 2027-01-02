"""A fake bridge on the private session bus: `org.bigscreen.Bridge` with the read-only
`org.bigscreen.Bridge.Status.Status()` (bigscreen-bridge `status.py`), whose JSON has the bridge's
device id in `snapshot.device_id`, and `org.bigscreen.Bridge.Interruptions` (`local.py`), which
pauses the players and frees the sound output for a component until it says it is done. dbus-fast
reads the D-Bus types from the annotations: hence the lint exceptions for this file."""

import asyncio
import json
import time
from typing import Any

from dbus_fast import Message, MessageType
from dbus_fast.aio import MessageBus
from dbus_fast.constants import ErrorType
from dbus_fast.errors import DBusError
from dbus_fast.service import ServiceInterface, method

NAME = "org.bigscreen.Bridge"
PATH = "/org/bigscreen/Bridge"
INTERFACE = "org.bigscreen.Bridge.Status"
INTERRUPTIONS = "org.bigscreen.Bridge.Interruptions"
BRIDGE = "6a1c4e1e-1f2b-4f7b-9a66-1c2d3e4f5a6b"


class Interruptions(ServiceInterface):
    """Both forms of `Begin` and `End`, told apart by the signature of the call, as the bridge's."""

    def __init__(self) -> None:
        super().__init__(INTERRUPTIONS)
        # An older bridge: only the plain forms (`no_options`), or options without `resume`.
        self.no_options = False
        self.no_resume = False
        # Knows nothing of a film that keeps the television (`display`).
        self.no_display = False
        # An error `Begin` with options is refused with.
        self.refuse: str | None = None
        # An error `Begin` answers with although it has begun.
        self.fail_begun: str | None = None
        # While set and not open, `Begin` has begun but is not answered yet.
        self.hold_begin: asyncio.Event | None = None
        # `Begin` begins, and is never answered.
        self.silent_begin = False
        # What `Begin` answers instead of its JSON.
        self.answer: str | None = None
        # What became of each player's sound: true, false or null (not known).
        self.released: list[bool | None] = [True]
        self.refuse_end = False
        # What `List` answers instead of what is going on.
        self.listing: str | None = None
        # Every call to begin (its options, None for the plain form) and to end, and when it came.
        self.begun: list[tuple[str, str, str | None]] = []
        self.ended: list[str] = []
        self.begun_at: list[float] = []
        self.ended_at: list[float] = []
        self.active: dict[str, tuple[str, str]] = {}
        self.lists = 0  # calls of `List`
        self.refuse_list = False
        self._answers: set[asyncio.Task[None]] = set()

    async def _begin(self, owner: str, reason: str, options: str | None) -> str:
        self.begun.append((owner, reason, options))
        self.begun_at.append(time.time())
        interruption_id = f"i{len(self.begun)}"
        self.active[interruption_id] = (owner, reason)
        if self.silent_begin:
            await asyncio.Event().wait()
        if self.hold_begin is not None:
            await self.hold_begin.wait()
        if self.fail_begun is not None:
            raise DBusError(self.fail_begun, "no clear answer")
        return interruption_id

    # dbus-fast finds an exported method by its name alone, so of two named `Begin` it answers one:
    # `export` answers the form with options itself, as the bridge's does.
    def export(self, bus: MessageBus) -> None:
        async def answer(message: Message) -> None:
            try:
                reply = Message.new_method_return(message, "s", [await self._begin_options(*message.body)])
            except DBusError as error:
                reply = Message.new_error(message, error.type, error.text)
            bus.send(reply)

        def with_options(message: Message) -> bool:
            call = (message.message_type, message.path, message.interface, message.member, message.signature)
            if call != (MessageType.METHOD_CALL, PATH, INTERRUPTIONS, "Begin", "sss"):
                return False
            task = asyncio.create_task(answer(message))
            self._answers.add(task)
            task.add_done_callback(self._answers.discard)
            return True

        bus.export(PATH, self)
        bus.add_message_handler(with_options)

    @method(name="Begin")
    async def BeginOptions(self, owner: "s", reason: "s", options: "s") -> "s":
        """For introspection; `export` answers it."""

    async def _begin_options(self, owner: str, reason: str, options: str) -> str:
        if self.no_options:
            raise DBusError(ErrorType.UNKNOWN_METHOD, "no such method")
        if self.refuse is not None:
            self.begun.append((owner, reason, options))
            raise DBusError(self.refuse, "refused")
        if self.no_display and "display" in json.loads(options):
            self.begun.append((owner, reason, options))
            raise DBusError(ErrorType.INVALID_ARGS, "display is not an option")
        if self.no_resume and "resume" in json.loads(options):
            self.begun.append((owner, reason, options))
            raise DBusError(ErrorType.INVALID_ARGS, "resume is not an option")
        interruption_id = await self._begin(owner, reason, options)
        if self.answer is not None:
            return self.answer
        players: list[dict[str, Any]] = [
            {"player": f"p{number}", "app": "stremio", "released": released}
            for number, released in enumerate(self.released, 1)
        ]
        return json.dumps({"interruption_id": interruption_id, "players": players})

    @method(name="Begin")
    async def Begin_(self, owner: "s", reason: "s") -> "s":
        return await self._begin(owner, reason, None)

    @method()
    def End(self, interruption_id: "s"):
        self.ended.append(interruption_id)
        self.ended_at.append(time.time())
        if self.refuse_end:
            raise DBusError(ErrorType.FAILED, "refused")
        self.active.pop(interruption_id, None)  # one that is not known does nothing

    @method()
    def List(self) -> "s":
        self.lists += 1
        if self.refuse_list:
            raise DBusError(ErrorType.FAILED, "refused")
        if self.listing is not None:
            return self.listing
        return json.dumps(
            [
                {"id": interruption_id, "owner": owner, "reason": reason, "players": []}
                for interruption_id, (owner, reason) in self.active.items()
            ]
        )


class FakeBridge(ServiceInterface):
    def __init__(self, device_id: str = BRIDGE, interruptions: Interruptions | None = None) -> None:
        super().__init__(INTERFACE)
        self.answer = json.dumps({"snapshot": {"device_id": device_id}, "diagnostics": {}, "pairing": None})
        # Without them the fake is a bridge from before interruptions.
        self.interruptions = interruptions
        self.bus: MessageBus | None = None

    @method()
    def Status(self) -> "s":
        return self.answer

    async def start(self) -> "FakeBridge":
        self.bus = await MessageBus().connect()
        self.bus.export(PATH, self)
        if self.interruptions is not None:
            self.interruptions.export(self.bus)
        await self.bus.request_name(NAME)
        return self

    def stop(self) -> None:
        assert self.bus is not None
        self.bus.disconnect()
