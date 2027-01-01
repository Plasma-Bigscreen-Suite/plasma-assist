"""The media players of the session, through MPRIS on the session bus: paused while the assistant
listens and answers, and played again afterwards.

Only a player that plays and says it can pause is paused. Only what was paused here and left
untouched since is played again: the same program (unique bus name) still owns the player's name,
it reports the status it reported once paused, and it has the same track. That status is Paused,
or Stopped, because some players report a pause so (Music Assistant reports a paused Sendspin
player as idle, and Play carries on from there). A player the person started again, stopped,
closed or gave another track meanwhile is theirs. One whose status after the pause is not known
(it did not say in SETTLE seconds, or an earlier release wrote the record) is played again unless
it plays; a track that is not known is not compared.

What was paused is also written down, so a service that dies mid-turn plays them again when it
starts (`recover`). A player that refuses or does not answer is skipped, with one warning a turn;
nothing here raises, and a resume always ends with the record cleared.

The processes of the players paused are known too (`processes`), so their streams are not ducked."""

import asyncio
import hashlib
import json
import logging
import os
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from dbus_fast import Message, MessageType
from dbus_fast.aio import MessageBus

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
# How long the players paused may take, all together, to report that they no longer play, and how
# often they are asked.
SETTLE = 1.0
SETTLE_EVERY = 0.05
PAUSED = ("Paused", "Stopped")
# What tells one track from another, the best first, and the track id that means there is none.
TRACK = ("mpris:trackid", "xesam:url", "xesam:title")
NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"


class Failed(Exception):
    def __init__(self, name: str, text: str) -> None:
        super().__init__(f"{name}: {text}")
        self.name = name


@dataclass(frozen=True)
class _Paused:
    name: str  # org.mpris.MediaPlayer2.*
    owner: str  # the unique name of the program that owned it when it was paused
    # What it reported once paused (one of PAUSED), and a digest of what told its track from
    # another then (what was playing is not written down); None: not known.
    status: str | None = None
    track: str | None = None


class MediaPlayers:
    def __init__(self, bus: MessageBus, record: Path | None = None, timeout: float = CALL_TIMEOUT) -> None:
        self.bus = bus
        self.timeout = timeout
        self.settle = SETTLE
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
            found = [
                _Paused(item["name"], item["owner"], item.get("status"), item.get("track")) for item in items
            ]
        except (OSError, ValueError, TypeError, KeyError):
            return []
        valid = all(
            isinstance(item.name, str)
            and item.name.startswith(PREFIX)
            and isinstance(item.owner, str)
            and item.owner.startswith(":")
            and item.status in (None, *PAUSED)
            and isinstance(item.track, str | None)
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
        except Exception as error:  # a closed or broken connection: dbus-fast raises several kinds
            raise Failed(destination, f"{member}: {type(error).__name__}") from None
        assert reply is not None  # a method call expects a reply
        if reply.message_type == MessageType.ERROR:
            raise Failed(reply.error_name or "", f"{member} refused by {destination}")
        return reply.body

    async def _property(self, owner: str, name: str) -> Any:
        (value,) = await self._call(owner, PATH, PROPERTIES, "Get", PLAYER, name)
        return value.value

    async def _track(self, owner: str) -> str | None:
        """A digest of what tells the player's track from another; None when it is not known."""
        try:
            metadata = await self._property(owner, "Metadata")
            found = [metadata[key].value for key in TRACK if key in metadata]
        except Exception as error:  # refused, not answered, or not metadata at all
            log.debug("the track of %s is not known: %s", owner, type(error).__name__)
            return None
        usable = (value for value in found if isinstance(value, str) and value not in ("", NO_TRACK))
        return hashlib.sha256(next(usable, "").encode()).hexdigest()

    async def _settle(self, index: int) -> None:
        """Note what a player reports now that it was paused, which may take a moment."""
        item = self._paused[index]
        try:
            while True:
                status = await self._property(item.owner, "PlaybackStatus")
                if status in PAUSED:
                    break
                await asyncio.sleep(SETTLE_EVERY)
        except Exception as error:  # refused, not answered, or an odd answer
            log.debug("what %s reports once paused is not known: %s", item.name, type(error).__name__)
            return
        # At once: the status counts even if the track does not come in time.
        item = self._paused[index] = replace(item, status=status)
        self._paused[index] = replace(item, track=await self._track(item.owner))

    async def _untouched(self, item: _Paused) -> bool:
        """Whether the player is as it was left here, as far as it is known."""
        if await self._owner(item.name) != item.owner:
            return False
        status = await self._property(item.owner, "PlaybackStatus")
        if item.status is None:
            return status != "Playing"
        if status != item.status:
            return False
        return item.track is None or await self._track(item.owner) in (item.track, None)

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
            except Exception as error:  # an answer of a shape no player should give
                self._warn(Failed(name, type(error).__name__))
                continue
            self._paused.append(_Paused(name, owner))
            # Written down at once: a service that dies while the next player is asked (which may
            # take CALL_TIMEOUT for each call) still plays this one again when it starts.
            await asyncio.to_thread(self._write)
            process = await self._process(owner)
            if process is not None:
                self._processes.add(process)
        if self._paused:
            settling = [asyncio.create_task(self._settle(index)) for index in range(len(self._paused))]
            try:
                await asyncio.wait(settling, timeout=self.settle)
            finally:
                for task in settling:
                    task.cancel()
            await asyncio.to_thread(self._write)

    def processes(self) -> set[int]:
        return set(self._processes)

    async def resume(self) -> None:
        self._processes.clear()
        while self._paused:
            # Forgotten only once handled, so a resume that is interrupted can be done again.
            item = self._paused[0]
            try:
                if await self._untouched(item):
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
