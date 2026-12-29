"""A stand-in media player: the MPRIS `Player` interface on its own connection to the private
session bus, as Sendspin, Stremio, Chromium or mpv put it there. dbus-next reads the D-Bus types
from the annotations, which are strings such as "s": hence the lint exceptions for this file."""

import asyncio
import time
from collections.abc import Callable

from dbus_next.aio import MessageBus
from dbus_next.errors import DBusError
from dbus_next.service import PropertyAccess, ServiceInterface, dbus_property, method

PREFIX = "org.mpris.MediaPlayer2."
PATH = "/org/mpris/MediaPlayer2"


class StandInPlayer(ServiceInterface):
    def __init__(
        self, status: str = "Playing", can_pause: bool = True, stopped_when_paused: bool = False
    ) -> None:
        super().__init__("org.mpris.MediaPlayer2.Player")
        self.status = status
        # Sendspin under Music Assistant reports a paused player as Stopped.
        self.paused_status = "Stopped" if stopped_when_paused else "Paused"
        self.can_pause = can_pause
        # Each call and the wall-clock time it came at, for comparing with other programs' logs.
        self.calls: list[tuple[str, float]] = []
        self.refuse = False
        # When set, a call is answered only once this event is set (a player that hangs).
        self.hold: asyncio.Event | None = None
        # Called after Pause and Play: a player that closes its sound stream when paused.
        self.on_pause: Callable[[], None] | None = None
        self.on_play: Callable[[], None] | None = None

    @property
    def called(self) -> list[str]:
        return [name for name, _ in self.calls]

    async def _answer(self, name: str) -> None:
        self.calls.append((name, time.time()))
        if self.hold is not None:
            await self.hold.wait()
        if self.refuse:
            raise DBusError("org.mpris.MediaPlayer2.Error.Failed", f"{name} refused")

    @method()
    async def Pause(self):  # no arguments, so no annotation (it would be read as a D-Bus type)
        await self._answer("Pause")
        self.status = self.paused_status
        if self.on_pause is not None:
            self.on_pause()

    @method()
    async def Play(self):
        await self._answer("Play")
        self.status = "Playing"
        if self.on_play is not None:
            self.on_play()

    @method()
    async def Next(self):
        await self._answer("Next")

    @dbus_property(access=PropertyAccess.READ)
    def PlaybackStatus(self) -> "s":
        return self.status

    @dbus_property(access=PropertyAccess.READ)
    def CanPause(self) -> "b":
        return self.can_pause


async def serve(suffix: str, bus: MessageBus | None = None, **state) -> tuple[MessageBus, StandInPlayer]:
    """A player named org.mpris.MediaPlayer2.`suffix`, on a new connection unless `bus` is given."""
    bus = bus or await MessageBus().connect()
    player = StandInPlayer(**state)
    bus.export(PATH, player)
    await bus.request_name(PREFIX + suffix)
    return bus, player
