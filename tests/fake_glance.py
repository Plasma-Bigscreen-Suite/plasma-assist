"""A fake Glance on the private session bus: org.bigscreen.Glance with `Execute` (get_state, open,
dismiss) and `StateChanged`, written from contracts.md sections 1 and 2 and Glance's own state
output (plasma-glance src/core/engine.cpp: `active.overlay_id`, and `experience` while an
experience is shown fullscreen). `open` takes `presentation`, fullscreen by default, and refuses
one the experience does not have as Glance does (src/core/request.cpp, checkPresentation);
`legacy` is a Glance from before `presentation`, which refuses the field as unknown. It shows
one thing at a time; `back()` is Glance's own Back."""

import json
from typing import Any

from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method, signal

NAME = "org.bigscreen.Glance"
PATH = "/org/bigscreen/Glance"
# The presentations of each experience, as plasma-glance docs/commands.md lists them.
PRESENTATIONS = {
    "camera": ("passive", "interactive", "fullscreen"),
    "cameras": ("passive", "interactive", "fullscreen"),
    "tv-controls": ("interactive", "fullscreen"),
    "image": ("passive", "interactive", "fullscreen"),
    "video": ("passive", "interactive", "fullscreen"),
    "timer": ("interactive", "fullscreen"),
    "weather": ("interactive", "fullscreen"),
}
EXPERIENCES = tuple(PRESENTATIONS)


class FakeGlance(ServiceInterface):
    def __init__(self, experiences: tuple[str, ...] = EXPERIENCES) -> None:
        super().__init__(NAME)
        self.experiences = list(experiences)
        self.requests: list[dict[str, Any]] = []
        self.active: dict[str, Any] | None = None
        self.raw_reply: str | None = None  # answer every request with this text instead
        self.legacy = False
        self._ids = 0
        self.bus: MessageBus | None = None

    @method()
    def Execute(self, request: "s") -> "s":
        decoded = json.loads(request)
        self.requests.append(decoded)
        if self.raw_reply is not None:
            return self.raw_reply
        command = decoded["command"]
        if command == "get_state":
            return self._ok(decoded, self.state())
        if command == "open":
            if decoded["experience"] not in self.experiences:
                return self._error(decoded, "not_found", "no such experience")
            if self.legacy and "presentation" in decoded:
                return self._error(decoded, "invalid_request", "presentation is not a known field")
            presentation = decoded.get("presentation", "fullscreen")
            if presentation not in PRESENTATIONS[decoded["experience"]]:
                return self._error(
                    decoded, "invalid_request", "presentation is not supported by this experience"
                )
            self._ids += 1
            self.active = {
                "overlay_id": f"glance-{self._ids}",
                "content_type": "experience",
                "presentation": presentation,
                "experience": decoded["experience"],
                "params": decoded.get("params", {}),
            }
            self.StateChanged()
            return self._ok(decoded, {"overlay_id": self.active["overlay_id"]})
        if command == "dismiss":
            if self.active and self.active["overlay_id"] == decoded.get("overlay_id"):
                self.back()
            return self._ok(decoded, {})
        return self._error(decoded, "unsupported", "unknown command")

    @signal()
    def StateChanged(self):
        return None

    def state(self) -> dict[str, Any]:
        active = None
        if self.active:
            active = {key: value for key, value in self.active.items() if key not in ("experience", "params")}
        fullscreen = self.active is not None and self.active["presentation"] == "fullscreen"
        return {
            "protocol": 1,
            "component": "glance",
            "state": self.active["presentation"] if self.active else "idle",
            "capabilities": ["show", "open", "expand", "minimize", "dismiss", "toggle", "get_state"],
            "active": active,
            "queued": 0,
            "experience": self.active["experience"] if fullscreen else None,
            "experiences": [
                {"id": name, "presentations": list(PRESENTATIONS[name]), "params": []}
                for name in self.experiences
            ],
        }

    def back(self) -> None:
        self.active = None
        self.StateChanged()

    @staticmethod
    def _ok(request: dict[str, Any], result: dict[str, Any]) -> str:
        return json.dumps({"id": request["id"], "ok": True, "result": result})

    @staticmethod
    def _error(request: dict[str, Any], code: str, message: str) -> str:
        return json.dumps({"id": request["id"], "ok": False, "error": {"code": code, "message": message}})

    async def start(self) -> "FakeGlance":
        self.bus = await MessageBus().connect()
        self.bus.export(PATH, self)
        await self.bus.request_name(NAME)
        return self

    def stop(self) -> None:
        assert self.bus is not None
        self.bus.disconnect()
