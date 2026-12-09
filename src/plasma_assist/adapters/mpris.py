"""The media players of the session, through MPRIS on the session bus: paused while the assistant
listens and answers, and played again afterwards.

Only a player that plays and says it can pause is paused. Only what was paused here is played
again, and only if the same program (unique bus name) still owns the player's name and it does not
play: Paused, or Stopped, because some players report a pause as Stopped (Music Assistant reports
a paused Sendspin player as idle, and Play carries on from there). A player the person started
again, or closed, meanwhile is theirs; one the person stopped is played again too, as the bus
cannot tell it from a paused one that says Stopped. What was paused is also written down, so a
service that dies mid-turn plays them again when it starts (`recover`). A player that refuses or
does not answer is skipped, with one warning a turn; nothing here raises, and a resume always ends
with the record cleared.

The processes of the players paused are known too (`processes`), so their streams are not ducked."""

import asyncio
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus

log = logging.getLogger(__name__)

PREFIX = "org.mpris.MediaPlayer2."
PATH = "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPERTIES = "org.freedesktop.DBus.Properties"
BUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
NO_OWNER = "org.freedesktop.DBus.Error.NameHasNoOwner"
# How long one player may take to answer one call, in seconds.
CALL_TIMEOUT = 2.0


class Failed(Exception):
    def __init__(self, name: str, text: str) -> None:
        super().__init__(f"{name}: {text}")
        self.name = name


@dataclass(frozen=True)
class _Paused:
    name: str  # org.mpris.MediaPlayer2.*
    owner: str  # the unique name of the program that owned it when it was paused


class MediaPlayers:
    def __init__(self, bus: MessageBus, record: Path | None = None, timeout: float = CALL_TIMEOUT) -> None:
        self.bus = bus
        self.timeout = timeout
        self._paused: list[_Paused] = []
        self._processes: set[int] = set()
        self._warned = False
        runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        self.record = record or Path(runtime) / "plasma-assist" / "paused.json"

    # The record.

    def _write(self) -> None:
        self.record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.record.write_text(json.dumps([vars(item) for item in self._paused]))

    def _forget(self) -> None:
        self.record.unlink(missing_ok=True)

    def _read(self) -> list[_Paused]:
        try:
            items = json.loads(self.record.read_text())
            found = [_Paused(item["name"], item["owner"]) for item in items]
        except (OSError, ValueError, TypeError, KeyError):
            return []
        valid = all(
            isinstance(item.name, str)
            and item.name.startswith(PREFIX)
            and isinstance(item.owner, str)
            and item.owner.startswith(":")
            for item in found
        )
        return found if valid else []

    # The bus.

    async def _call(self, destination: str, path: str, interface: str, member: str, *args: str) -> list[Any]:
        message = Message(
            destination=destination,
            path=path,
            interface=interface,
            member=member,
            signature="s" * len(args),
            body=list(args),
        )
        try:
            reply = await asyncio.wait_for(self.bus.call(message), self.timeout)
        except TimeoutError:
            raise Failed(destination, f"{member} was not answered") from None
        except Exception as error:  # a closed or broken connection: dbus-next raises several kinds
            raise Failed(destination, f"{member}: {type(error).__name__}") from None
        assert reply is not None  # a method call expects a reply
        if reply.message_type == MessageType.ERROR:
            raise Failed(reply.error_name or "", f"{member} refused by {destination}")
        return reply.body

    async def _property(self, owner: str, name: str) -> Any:
        (value,) = await self._call(owner, PATH, PROPERTIES, "Get", PLAYER, name)
        return value.value

    async def _owner(self, name: str) -> str:
        (owner,) = await self._call(BUS, BUS_PATH, BUS, "GetNameOwner", name)
        return owner

    async def _process(self, owner: str) -> int | None:
        try:
            (process,) = await self._call(BUS, BUS_PATH, BUS, "GetConnectionUnixProcessID", owner)
        except Failed as error:
            log.debug("the process of %s is not known: %s", owner, error)
            return None
        return process if type(process) is int else None

    def _warn(self, error: Failed) -> None:
        if self._warned:
            log.debug("media player: %s", error)
            return
        self._warned = True
        log.warning("a media player could not be paused or played again: %s", error)

    # The port.

    async def pause(self) -> None:
        self._warned = False
        if self._paused:
            return
        try:
            (names,) = await self._call(BUS, BUS_PATH, BUS, "ListNames")
        except Failed as error:
            self._warn(error)
            return
        for name in sorted(name for name in names if name.startswith(PREFIX)):
            try:
                owner = await self._owner(name)
                if owner == self.bus.unique_name:
                    continue
                if await self._property(owner, "PlaybackStatus") != "Playing":
                    continue
                if await self._property(owner, "CanPause") is not True:
                    continue
                await self._call(owner, PATH, PLAYER, "Pause")
            except Failed as error:
                if error.name != NO_OWNER:  # gone since it was listed: nothing to pause
                    self._warn(error)
                continue
            self._paused.append(_Paused(name, owner))
            # Written down at once: a service that dies while the next player is asked (which may
            # take CALL_TIMEOUT for each call) still plays this one again when it starts.
            await asyncio.to_thread(self._write)
            process = await self._process(owner)
            if process is not None:
                self._processes.add(process)

    def processes(self) -> set[int]:
        return set(self._processes)

    async def resume(self) -> None:
        self._processes.clear()
        while self._paused:
            # Forgotten only once handled, so a resume that is interrupted can be done again.
            item = self._paused[0]
            try:
                same = await self._owner(item.name) == item.owner
                if same and await self._property(item.owner, "PlaybackStatus") != "Playing":
                    await self._call(item.owner, PATH, PLAYER, "Play")
            except Failed as error:
                if error.name != NO_OWNER:  # closed meanwhile: nothing to play
                    self._warn(error)
            except Exception as error:  # an answer of a shape no player should give
                self._warn(Failed(item.name, type(error).__name__))
            self._paused.pop(0)
        await asyncio.to_thread(self._forget)

    async def recover(self) -> None:
        if not self._paused:
            self._paused = await asyncio.to_thread(self._read)
        await self.resume()
