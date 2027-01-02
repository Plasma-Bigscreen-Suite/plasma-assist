"""The update unit and its timer, through the systemd user manager's D-Bus API (no systemctl
process): start one update run, and turn automatic updates on or off (the timer enabled or not)."""

from pathlib import Path
from typing import Any

from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusError

from .. import update

NAME = "org.freedesktop.systemd1"
PATH = "/org/freedesktop/systemd1"
MANAGER = "org.freedesktop.systemd1.Manager"
SERVICE = "plasma-assist-update.service"
TIMER = "plasma-assist-update.timer"


class UpdateUnit:
    def __init__(self, bus: MessageBus, data: Path) -> None:
        self._bus = bus
        self._data = data

    def status(self) -> dict[str, Any]:
        return update.status(self._data)

    async def _manager(self) -> Any:
        introspection = await self._bus.introspect(NAME, PATH)
        return self._bus.get_proxy_object(NAME, PATH, introspection).get_interface(MANAGER)

    async def _call(self, name: str, *arguments: Any) -> Any:
        try:
            manager = await self._manager()
            return await getattr(manager, f"call_{name}")(*arguments)
        except DBusError as error:
            raise OSError(f"systemd: {error.type}") from None

    async def start(self, *, asked: bool = False) -> None:
        if asked:
            update.forget_failed_build(self._data)
        await self._call("start_unit", SERVICE, "replace")

    async def automatic(self) -> bool:
        return await self._call("get_unit_file_state", TIMER) == "enabled"

    async def set_automatic(self, on: bool) -> None:
        if on:
            await self._call("enable_unit_files", [TIMER], False, True)
            await self._call("start_unit", TIMER, "replace")
        else:
            await self._call("disable_unit_files", [TIMER], False)
            await self._call("stop_unit", TIMER, "replace")
