"""What the settings window may ask of the service (`org.bigscreen.Assist.Local`, see dbus_api.py).

The service stays the only owner of the settings and the credentials: the window reads them here
and changes them here, and every value goes through the settings file's own rules
(`core.settings.changed`) or the credential rules (`core.credentials`). Every answer is a JSON
object, `{"ok": true, "result": ...}` or `{"ok": false, "error": {"code", "message"}}`, with the
error codes of the component contract.

The access token goes one way only: the window sends it, the service never returns it. Only
whether one is saved is reported. A saved token is used again only for the saved address, so it
never goes to an address typed later unless it is typed again with it.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from .core import credentials
from .core.credentials import Target
from .core.protocol import Refusal
from .core.settings import Settings
from .core.versions import unsolved
from .ports import HomeAssistant
from .service import Service

log = logging.getLogger(__name__)

MAX_ID = 128
MAX_NAME = 200


class CredentialStore(Protocol):
    def load(self) -> tuple[Target, str] | None: ...

    def save(self, url: str, token: str) -> None: ...

    def forget(self) -> None: ...


def ok(result: dict[str, Any]) -> str:
    return json.dumps({"ok": True, "result": result}, ensure_ascii=False)


def error(code: str, message: str) -> str:
    return json.dumps({"ok": False, "error": {"code": code, "message": message}}, ensure_ascii=False)


def explain(failure: Exception) -> str:
    """What a failed login to Home Assistant means, for the person at the television."""
    code = str(getattr(failure, "code", "unavailable"))
    detail = str(getattr(failure, "message", ""))
    if code == "auth-invalid":
        return "Home Assistant rejected the access token"
    if code == "insecure":
        return "http:// is allowed only for an address inside your home; use https://"
    if code == "timeout":
        return "Home Assistant did not answer in time"
    if "Certificate" in detail or "SSL" in detail:
        return "Home Assistant's certificate is not trusted (certificates are always checked)"
    if code == "unavailable":
        return "Home Assistant cannot be reached at that address"
    return f"Home Assistant refused: {code[:64]}"


def _text(value: object, limit: int) -> str | None:
    return value if isinstance(value, str) and 1 <= len(value) <= limit and value.isprintable() else None


class Local:
    def __init__(
        self,
        service: Service,
        ha: HomeAssistant,
        store: CredentialStore,
        *,
        check: Callable[[Target, str], Awaitable[str | None]],
        microphones: Callable[[], Awaitable[list[dict[str, str]]]],
    ) -> None:
        self.service = service
        self.ha = ha
        self.store = store
        self._check = check
        self._microphones = microphones
        # One credentials change or test at a time: each is a login to Home Assistant.
        self._credentials = asyncio.Lock()

    async def _answer(self, work: Awaitable[dict[str, Any]]) -> str:
        try:
            return ok(await work)
        except Refusal as refusal:
            return error(refusal.code, refusal.message)
        except Exception as failure:  # a bug: say which kind, never what it carried
            log.exception("a settings request failed")
            return error("internal", type(failure).__name__)

    @staticmethod
    def _decode(raw: str) -> object:
        try:
            return json.loads(raw)
        except ValueError:
            raise Refusal("invalid_request", "the request is not JSON") from None

    # Reading.

    async def get_settings(self) -> str:
        return await self._answer(self._settings())

    async def _settings(self) -> dict[str, Any]:
        saved = self.store.load()
        return {
            "settings": self.service.settings.to_mapping(),
            "defaults": Settings().to_mapping(),
            "state": self.service.get_state(),
            "home_assistant": {
                "address": saved[0].base if saved else None,
                "token_saved": saved is not None,
                "version": self.ha.version if self.ha.connected else None,
            },
            "testing_microphone": self.service.testing,
            "updates": await self._updates(),
        }

    async def _updates(self) -> dict[str, Any]:
        updates = self.service.updates
        try:
            automatic: bool | None = await updates.automatic()
        except OSError:
            automatic = None  # systemd did not answer: not known
        known = updates.status()
        installed = self.service.version
        known["problem"] = unsolved(known["problem"], installed)
        return {"installed": installed, **known, "automatic": automatic}

    async def pipelines(self) -> str:
        return await self._answer(self._pipelines())

    async def _pipelines(self) -> dict[str, Any]:
        if not self.ha.connected:
            raise Refusal("unavailable", "Home Assistant is not connected")
        try:
            found, preferred = await self.ha.pipelines()
        except Exception as failure:
            raise Refusal("unavailable", explain(failure)) from None
        listed = []
        for pipeline in found:
            pipeline_id = _text(pipeline.get("id"), MAX_ID)
            if pipeline_id is not None:
                name = _text(pipeline.get("name"), MAX_NAME) or pipeline_id
                listed.append({"id": pipeline_id, "name": name})
        return {"pipelines": listed, "preferred": _text(preferred, MAX_ID)}

    async def microphones(self) -> str:
        return await self._answer(self._list_microphones())

    async def _list_microphones(self) -> dict[str, Any]:
        return {"microphones": await self._microphones()}

    # Changing.

    async def configure(self, raw: str) -> str:
        async def work() -> dict[str, Any]:
            return {"settings": await self.service.configure(self._decode(raw))}

        return await self._answer(work())

    async def reset(self, raw: str) -> str:
        async def work() -> dict[str, Any]:
            return {"settings": await self.service.reset_settings(self._decode(raw))}

        return await self._answer(work())

    async def test_microphone(self, on: bool) -> str:
        async def work() -> dict[str, Any]:
            return self.service.test_microphone(on)

        return await self._answer(work())

    # Home Assistant.

    def _resolve(self, url: str, token: str) -> tuple[Target, str]:
        """The address and token to use: those typed, else the saved ones. The saved token only
        goes with the saved address."""
        saved = self.store.load()
        try:
            target = credentials.target(url) if url.strip() else (saved[0] if saved else None)
            if target is None:
                raise Refusal("invalid_request", "enter the Home Assistant address first")
            if token.strip():
                return target, credentials.token(token)
        except credentials.Invalid as invalid:
            raise Refusal("invalid_request", str(invalid)) from None
        if saved is None:
            raise Refusal("invalid_request", "enter the access token")
        if saved[0].base != target.base:
            raise Refusal("invalid_request", "enter the access token for this address")
        return target, saved[1]

    async def _login(self, target: Target, token: str) -> dict[str, Any]:
        try:
            version = await self._check(target, token)
        except Exception as failure:
            raise Refusal("unavailable", explain(failure)) from None
        result: dict[str, Any] = {"version": version}
        if target.plain:
            result["warning"] = credentials.PLAIN_WARNING
        return result

    async def test_connection(self, url: str, token: str) -> str:
        async def work() -> dict[str, Any]:
            async with self._credentials:
                return await self._login(*self._resolve(url, token))

        return await self._answer(work())

    async def save_credentials(self, url: str, token: str) -> str:
        """Log in with them, and save them only when Home Assistant accepts them (as setup does)."""

        async def work() -> dict[str, Any]:
            async with self._credentials:
                target, value = self._resolve(url, token)
                result = await self._login(target, value)
                self.store.save(target.base, value)
                log.info("the Home Assistant credentials were changed in the settings window")
                await self.ha.reload()
                return result

        return await self._answer(work())

    async def forget(self) -> str:
        async def work() -> dict[str, Any]:
            async with self._credentials:
                self.store.forget()
                log.info("the Home Assistant credentials were removed in the settings window")
                await self.ha.reload()
                return {}

        return await self._answer(work())

    # Updates.

    async def update_now(self) -> str:
        """Start one update run: it installs a newer release, or switches to the staged one, when
        the assistant is idle. Also with automatic updates off: the person asked for it."""

        async def work() -> dict[str, Any]:
            try:
                await self.service.updates.start(asked=True)
            except OSError as failure:
                raise Refusal("unavailable", f"the update could not be started ({failure})") from None
            log.info("an update was asked for in the settings window")
            return {}

        return await self._answer(work())

    async def set_automatic_updates(self, on: bool) -> str:
        async def work() -> dict[str, Any]:
            try:
                await self.service.updates.set_automatic(bool(on))
            except OSError as failure:
                raise Refusal("unavailable", f"automatic updates could not be changed ({failure})") from None
            log.info("automatic updates were turned %s in the settings window", "on" if on else "off")
            return {}

        return await self._answer(work())

    async def open_settings(self) -> None:
        await self.service.open_settings()
