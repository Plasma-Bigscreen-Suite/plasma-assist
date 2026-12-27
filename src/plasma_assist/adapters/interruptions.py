"""The sound output of the television, asked for from the bridge (`org.bigscreen.Bridge.Interruptions`
on the session bus): `Begin` pauses what plays and has the players close the sound output, so a
film that sends its sound to the receiver untouched does not keep the assistant's voice from being
heard; `End` lets the bridge play them again.

`Begin` exists twice and the signature of the call chooses the form, so calls are written out here
rather than made through a proxy, which binds by name alone. A bridge that does not know the
options (`UnknownMethod`) is asked with the plain form, one that does not know `resume`
(`InvalidArgs`) once more without it. After anything else, a timeout above all, nothing is asked a
second time: the bridge may have begun without its answer arriving. Once that call is over, or
LATE_TIMEOUT later, `List` says what is held in this component's name, and what nobody here knows
about is ended.

Nothing here raises or starts the bridge: without it on the bus there is no hold, at once."""

import asyncio
import json
import logging
from collections.abc import Coroutine
from typing import Any

from dbus_next import Message, MessageFlag, MessageType
from dbus_next.aio import MessageBus
from dbus_next.constants import ErrorType

from ..ports import Hold

log = logging.getLogger(__name__)

NAME = "org.bigscreen.Bridge"
PATH = "/org/bigscreen/Bridge"
INTERFACE = "org.bigscreen.Bridge.Interruptions"
OWNER = "assist"
RELEASE = '{"release_audio":true}'
RELEASE_AND_RESUME = '{"release_audio":true,"resume":true}'
UNKNOWN_METHOD = ErrorType.UNKNOWN_METHOD.value
INVALID_ARGS = ErrorType.INVALID_ARGS.value
# The bridge is not on the bus.
ABSENT = (ErrorType.SERVICE_UNKNOWN.value, "org.freedesktop.DBus.Error.NameHasNoOwner")
# The bridge answers `Begin` within 3 s with options (the players close the sound output first)
# and within 1 s without.
BEGIN_TIMEOUT = 4.5
PLAIN_TIMEOUT = 1.5
END_TIMEOUT = 5.0
# How long an answer that did not come in time is still waited for before `List` is asked.
LATE_TIMEOUT = 30.0


class Failed(Exception):
    """A call that gave no usable answer. `name`: the D-Bus error, or what happened instead."""

    def __init__(self, member: str, name: str) -> None:
        super().__init__(f"{member}: {name}")
        self.name = name


class Unanswered(Failed):
    def __init__(self, member: str) -> None:
        super().__init__(member, "not answered")


class Interruptions:
    def __init__(
        self,
        bus: MessageBus,
        timeout: float = BEGIN_TIMEOUT,
        plain_timeout: float = PLAIN_TIMEOUT,
        end_timeout: float = END_TIMEOUT,
        late_timeout: float = LATE_TIMEOUT,
    ) -> None:
        self.bus = bus
        self.timeout = timeout
        self.plain_timeout = plain_timeout
        self.end_timeout = end_timeout
        self.late_timeout = late_timeout
        self._held: set[str] = set()
        # One at a time, so that `List` never shows an interruption whose id is still on its way.
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()

    # The bus.

    def _keep(self, work: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _call(self, member: str, *arguments: str) -> Any:
        """The value a method answers with (None for none), however long it takes."""
        message = Message(
            destination=NAME,
            path=PATH,
            interface=INTERFACE,
            member=member,
            flags=MessageFlag.NO_AUTOSTART,
            signature="s" * len(arguments),
            body=list(arguments),
        )
        try:
            reply = await self.bus.call(message)
        except Exception as error:  # a closed or broken connection: dbus-next raises several kinds
            raise Failed(member, type(error).__name__) from None
        assert reply is not None  # a method call expects a reply
        if reply.message_type == MessageType.ERROR:
            raise Failed(member, reply.error_name or "")
        return reply.body[0] if reply.body else None

    async def _within(self, seconds: float, member: str, *arguments: str) -> Any:
        try:
            return await asyncio.wait_for(self._call(member, *arguments), seconds)
        except TimeoutError:
            raise Unanswered(member) from None

    # Beginning.

    async def _begin(self, seconds: float, *arguments: str) -> Any:
        """`Begin`. One that is not answered in time is ended once it has begun."""
        call = self._keep(self._call("Begin", OWNER, *arguments))
        try:
            return await asyncio.wait_for(asyncio.shield(call), seconds)
        except TimeoutError:
            self._keep(self._reconcile_after(call))
            raise Unanswered("Begin") from None

    async def _reconcile_after(self, call: asyncio.Task[Any]) -> None:
        await asyncio.wait([call], timeout=self.late_timeout)
        async with self._lock:
            await self._end_all_but(self._held)

    async def _begin_with_options(self, reason: str) -> Any:
        try:
            return await self._begin(self.timeout, reason, RELEASE_AND_RESUME)
        except Failed as error:
            if error.name != INVALID_ARGS:
                raise
        return await self._begin(self.timeout, reason, RELEASE)

    async def _take(self, reason: str) -> Hold:
        try:
            return _hold(await self._begin_with_options(reason))
        except Failed as error:
            if error.name != UNKNOWN_METHOD:
                raise
        interruption_id = await self._begin(self.plain_timeout, reason)
        return Hold(_id(interruption_id), options=False, output="unknown", players=())

    # The port.

    async def take(self, reason: str) -> Hold | None:
        async with self._lock:
            try:
                hold = await self._take(reason)
            except Failed as error:
                if error.name in ABSENT:
                    log.debug("no bridge to ask for the sound output")
                    return None
                log.warning("the bridge did not give the sound output: %s", error)
                if not isinstance(error, Unanswered):  # else it may still begin: ended after that
                    await self._end_all_but(self._held)
                return None
            self._held.add(hold.interruption_id)
            return hold

    async def release(self, hold: Hold) -> None:
        async with self._lock:
            if hold.interruption_id not in self._held:
                return
            self._held.discard(hold.interruption_id)
            await self._end(hold.interruption_id)

    async def reconcile(self, held: set[str]) -> None:
        async with self._lock:
            await self._end_all_but(held)

    # Ending.

    async def _end(self, interruption_id: str) -> None:
        try:
            await self._within(self.end_timeout, "End", interruption_id)
        except Failed as error:
            level = logging.DEBUG if error.name in ABSENT else logging.WARNING
            log.log(level, "the sound output was not given back to the bridge: %s", error)

    async def _end_all_but(self, held: set[str]) -> None:
        try:
            entries = json.loads(await self._within(self.plain_timeout, "List"))
        except (Failed, ValueError, TypeError) as error:
            log.debug("what the bridge holds is not known: %s", error)
            return
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict) or entry.get("owner") != OWNER:
                continue
            interruption_id = entry.get("id")
            if isinstance(interruption_id, str) and interruption_id not in held:
                await self._end(interruption_id)


def _id(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise Failed("Begin", "answered without an id")
    return value


def _hold(answer: object) -> Hold:
    """The answer of `Begin` with options."""
    try:
        result = json.loads(answer)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        result = None
    if not isinstance(result, dict):
        raise Failed("Begin", "answered with something else than a JSON object")
    interruption_id = _id(result.get("interruption_id"))
    listed = result.get("players")
    if not isinstance(listed, list) or not all(isinstance(player, dict) for player in listed):
        return Hold(interruption_id, options=True, output="unknown", players=())
    released = [player.get("released") for player in listed]
    if any(value is False for value in released):
        output = "busy"
    else:
        output = "free" if all(value is True for value in released) else "unknown"
    return Hold(interruption_id, options=True, output=output, players=tuple(listed))
