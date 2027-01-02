"""The sound output of the television, asked for from the bridge (`org.bigscreen.Bridge.Interruptions`
on the session bus): `Begin` pauses what plays and has the players close the sound output, so a
film that sends its sound to the receiver untouched does not keep the assistant's voice from being
heard; `End` lets the bridge play them again. While a film has the television to itself, the option
`"display":"keep"` has it pause with its picture up, for the assistant's panel to be shown in.

`Begin` exists twice and the signature of the call chooses the form, so calls are written out here
rather than made through a proxy, which binds by name alone. A bridge that does not know the
options (`UnknownMethod`) is asked with the plain form, one that does not know `display` or
`resume` (`InvalidArgs`) once more without it, all only while the sound output is still `wanted`. `Busy`
began nothing. After anything else, a timeout above all, nothing is asked a second time: the bridge
may have begun without a clear answer (`unclear`). An answer that comes late is given to who asked
(`late`), who holds it or gives it back. Nothing is ended for want of an answer until who asked says
that it is over: then `reconcile` asks `List` what is held in this component's name and ends what
nobody here knows about, never what is held here. No interruption is ended twice while the bridge
stays on the bus.

`present` follows whether the bridge is on the bus (`watch`), so that nothing is asked, or waited
for, without one. While that is not known (the bus was slow to say) the bridge is asked: without
one the call fails at once, and what comes of it says whether there is one. Nothing here raises or
starts the bridge."""

import asyncio
import json
import logging
from collections.abc import Callable, Collection, Coroutine
from typing import Any

from dbus_fast import Message, MessageFlag, MessageType
from dbus_fast.aio import MessageBus
from dbus_fast.constants import ErrorType

from ..ports import Hold

log = logging.getLogger(__name__)

NAME = "org.bigscreen.Bridge"
PATH = "/org/bigscreen/Bridge"
INTERFACE = "org.bigscreen.Bridge.Interruptions"
OWNER = "assist"
BUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
RULE = f"type='signal',sender='{BUS}',interface='{BUS}',member='NameOwnerChanged',arg0='{NAME}'"
RELEASE = '{"release_audio":true}'
RELEASE_AND_RESUME = '{"release_audio":true,"resume":true}'
KEEP_DISPLAY = '{"release_audio":true,"resume":true,"display":"keep"}'
UNKNOWN_METHOD = ErrorType.UNKNOWN_METHOD.value
INVALID_ARGS = ErrorType.INVALID_ARGS.value
# At its limit, so nothing was begun.
BUSY = "org.bigscreen.Bridge.Error.Busy"
# The bridge is not on the bus.
ABSENT = (ErrorType.SERVICE_UNKNOWN.value, "org.freedesktop.DBus.Error.NameHasNoOwner")
# The bridge answers `Begin` within 3 s with options (the players close the sound output first)
# and within 1 s without.
BEGIN_TIMEOUT = 4.5
PLAIN_TIMEOUT = 1.5
END_TIMEOUT = 5.0


Late = Callable[[Hold], None]
Wanted = Callable[[], bool]
Reader = Callable[[object], Hold]


class Failed(Exception):
    """A call that gave no usable answer. `name`: the D-Bus error, or what happened instead."""

    def __init__(self, member: str, name: str) -> None:
        super().__init__(f"{member}: {name}")
        self.name = name


class Unanswered(Failed):
    def __init__(self, member: str) -> None:
        super().__init__(member, "not answered")


class NotWanted(Failed):
    """An older bridge would have to be asked again, and nobody waits for the answer any more."""

    def __init__(self) -> None:
        super().__init__("Begin", "no longer wanted")


# Nothing was begun; anything else is no clear answer.
REFUSED = (*ABSENT, UNKNOWN_METHOD, INVALID_ARGS, BUSY)


class Interruptions:
    def __init__(
        self,
        bus: MessageBus,
        timeout: float = BEGIN_TIMEOUT,
        plain_timeout: float = PLAIN_TIMEOUT,
        end_timeout: float = END_TIMEOUT,
    ) -> None:
        self.bus = bus
        self.timeout = timeout
        self.plain_timeout = plain_timeout
        self.end_timeout = end_timeout
        self._present: bool | None = None  # None: not known yet
        # Whether the bus tells when the bridge comes and goes.
        self._followed = False
        self._changed: Callable[[], None] | None = None
        self._held: set[str] = set()
        # Every id given to `End` since this bridge came: none is ended again.
        self._ended: set[str] = set()
        # The calls of `Begin` without a clear answer since `List` was last answered, and `List` itself
        # when it failed.
        self._unclear: set[object] = set()
        # One at a time, so that `List` never shows an interruption whose id is still on its way.
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()

    # Whether there is a bridge.

    @property
    def present(self) -> bool:
        return self._present is not False

    async def watch(self, changed: Callable[[], None] | None = None) -> None:
        self._changed = changed
        self.bus.add_message_handler(self._name_changed)
        try:
            await self._ask_bus("AddMatch", RULE)
            self._followed = True
            owned = await self._ask_bus("NameHasOwner", NAME)
        except Exception as error:  # refused, not answered, or the connection broke
            log.warning("whether there is a bridge is not known: %s", type(error).__name__)
            return
        if self._present is None:  # else it changed while this was answered
            self._present = owned

    async def _ask_bus(self, member: str, argument: str) -> bool:
        message = Message(
            destination=BUS, path=BUS_PATH, interface=BUS, member=member, signature="s", body=[argument]
        )
        reply = await asyncio.wait_for(self.bus.call(message), self.plain_timeout)
        assert reply is not None  # a method call expects a reply
        if reply.message_type == MessageType.ERROR:
            raise Failed(member, reply.error_name or "")
        return reply.body == [True]

    def _name_changed(self, message: Message) -> None:
        if (
            message.message_type == MessageType.SIGNAL
            and message.sender == BUS
            and message.member == "NameOwnerChanged"
            and message.signature == "sss"
            and message.body[0] == NAME
        ):
            self._present = bool(message.body[2])
            # Another bridge, or none: it knows nothing of the last one's, and may use its ids again.
            self._held.clear()
            self._ended.clear()
            self._followed = True
            if self._changed is not None:
                self._changed()

    @property
    def unclear(self) -> bool:
        return bool(self._unclear)

    def _learn(self, present: bool) -> None:
        """What a call to the bridge showed, if it is not known. An absence counts only while the
        bus would tell that the bridge started: else it would never be asked again."""
        if self._present is None and (present or self._followed):
            self._present = present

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
        except Exception as error:  # a closed or broken connection: dbus-fast raises several kinds
            raise Failed(member, type(error).__name__) from None
        assert reply is not None  # a method call expects a reply
        if reply.message_type == MessageType.ERROR:
            if reply.error_name in ABSENT:
                self._learn(False)
            raise Failed(member, reply.error_name or "")
        self._learn(True)
        return reply.body[0] if reply.body else None

    async def _within(self, seconds: float, member: str, *arguments: str) -> Any:
        try:
            return await asyncio.wait_for(self._call(member, *arguments), seconds)
        except TimeoutError:
            raise Unanswered(member) from None

    # Beginning.

    async def _begin(self, seconds: float, read: Reader, late: Late | None, *arguments: str) -> Hold:
        """`Begin`, its answer read by `read`. One that is given up on is seen to when it comes."""
        call = self._keep(self._call("Begin", OWNER, *arguments))
        self._unclear.add(call)
        try:
            hold = read(await asyncio.wait_for(asyncio.shield(call), seconds))
        except TimeoutError:
            self._keep(self._see_to(call, read, late))
            raise Unanswered("Begin") from None
        except asyncio.CancelledError:
            self._keep(self._see_to(call, read, late))
            raise
        except Failed as error:
            if error.name in REFUSED:
                self._unclear.discard(call)
            raise
        self._unclear.discard(call)
        return hold

    async def _see_to(self, call: asyncio.Task[Any], read: Reader, late: Late | None) -> None:
        """An answer nobody waits for any more."""
        try:
            hold = read(await call)
        except Failed as error:
            log.debug("a late answer of the bridge: %s", error)
            return
        self._unclear.discard(call)
        if hold.interruption_id in self._ended:
            return  # by `reconcile`, meanwhile
        self._held.add(hold.interruption_id)
        if late is not None:
            late(hold)
        else:
            await self.release(hold)

    async def _begin_with_options(
        self, reason: str, late: Late | None, wanted: Wanted, keep_display: bool
    ) -> Hold:
        for options in (KEEP_DISPLAY, RELEASE_AND_RESUME) if keep_display else (RELEASE_AND_RESUME,):
            try:
                return await self._begin(self.timeout, _hold, late, reason, options)
            except Failed as error:
                if error.name != INVALID_ARGS:
                    raise
            if not wanted():
                raise NotWanted
        return await self._begin(self.timeout, _hold, late, reason, RELEASE)

    async def _take(self, reason: str, late: Late | None, wanted: Wanted, keep_display: bool) -> Hold:
        try:
            return await self._begin_with_options(reason, late, wanted, keep_display)
        except Failed as error:
            if error.name != UNKNOWN_METHOD:
                raise
        if not wanted():
            raise NotWanted
        return await self._begin(self.plain_timeout, _plain_hold, late, reason)

    # The port.

    async def take(
        self,
        reason: str,
        late: Late | None = None,
        wanted: Wanted = lambda: True,
        keep_display: bool = False,
    ) -> Hold | None:
        async with self._lock:
            try:
                hold = await self._take(reason, late, wanted, keep_display)
            except NotWanted as error:
                log.debug("the sound output: %s", error)
                return None
            except Failed as error:
                if error.name in ABSENT:
                    log.debug("no bridge to ask for the sound output")
                else:
                    log.warning("the bridge did not give the sound output: %s", error)
                return None
            # Given out again by a bridge that restarted unseen (the bus does not always tell).
            self._ended.discard(hold.interruption_id)
            self._held.add(hold.interruption_id)
            return hold

    async def release(self, hold: Hold) -> None:
        # Not in turn: it must not wait for a `Begin` on its way, and `_end` ends nothing twice.
        if hold.interruption_id in self._held:
            self._held.discard(hold.interruption_id)
            await self._end(hold.interruption_id)

    async def reconcile(self, held: set[str]) -> None:
        async with self._lock:
            await self._end_all_but(held)

    # Ending.

    async def _end(self, interruption_id: str) -> None:
        if interruption_id in self._ended:
            return
        self._ended.add(interruption_id)
        try:
            await self._within(self.end_timeout, "End", interruption_id)
        except Failed as error:
            level = logging.DEBUG if error.name in ABSENT else logging.WARNING
            log.log(level, "the sound output was not given back to the bridge: %s", error)

    async def _end_all_but(self, held: Collection[str]) -> None:
        """End what `List` shows in this component's name, but for `held` and what is held here by
        then: an answer may come, late, while it is asked."""
        try:
            entries = json.loads(await self._within(self.plain_timeout, "List"))
        except (Failed, ValueError, TypeError) as error:
            log.debug("what the bridge holds is not known: %s", error)
            if isinstance(error, Failed) and error.name in REFUSED:
                self._unclear.clear()  # no bridge, or one without interruptions: it holds nothing
            else:
                self._unclear.add("List")
            return
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict) or entry.get("owner") != OWNER:
                continue
            interruption_id = entry.get("id")
            if (
                isinstance(interruption_id, str)
                and interruption_id not in held
                and interruption_id not in self._held
            ):
                await self._end(interruption_id)
        self._unclear.clear()


def _id(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise Failed("Begin", "answered without an id")
    return value


def _plain_hold(answer: object) -> Hold:
    return Hold(_id(answer), options=False, output="unknown", players=())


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
