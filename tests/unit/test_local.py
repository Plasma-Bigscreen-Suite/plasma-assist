"""org.bigscreen.Assist.Local's answers, against the service with fakes: the token goes in and never
comes out, credentials are saved only after Home Assistant accepted them."""

import json

import pytest

from plasma_assist.core import credentials
from plasma_assist.core.settings import Settings
from plasma_assist.local import Local, explain
from tests.fakes import Unreachable, World

TOKEN = "t" * 40
OTHER = "o" * 40


class MemoryCredentials:
    def __init__(self, url: str | None = None, token: str = TOKEN) -> None:
        self.saved = (credentials.target(url), token) if url else None
        self.forgotten = 0

    def load(self):
        return self.saved

    def save(self, url: str, token: str) -> None:
        self.saved = (credentials.target(url), token)

    def forget(self) -> None:
        self.forgotten += 1
        self.saved = None


class Checker:
    def __init__(self) -> None:
        self.logins: list[tuple[str, str]] = []
        self.failure: Exception | None = None

    async def __call__(self, target, token):
        self.logins.append((target.base, token))
        if self.failure:
            raise self.failure
        return "2025.12.0"


class Failure(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.message = message


async def microphones():
    return [{"name": "usb", "description": "USB microphone"}]


@pytest.fixture
async def world():
    w = World()
    await w.start()
    return w


def local(w: World, store: MemoryCredentials | None = None, checker: Checker | None = None) -> Local:
    return Local(
        w.service,
        w.ha,
        store or MemoryCredentials(),
        check=checker or Checker(),
        microphones=microphones,
    )


def answer(text: str) -> dict:
    return json.loads(text)


async def test_get_settings_never_holds_the_token(world):
    api = local(world, MemoryCredentials("https://ha.example:8123"))
    reply = answer(await api.get_settings())
    assert TOKEN not in json.dumps(reply)
    result = reply["result"]
    assert result["settings"] == Settings().to_mapping()
    assert result["defaults"] == Settings().to_mapping()
    assert result["state"]["component"] == "assist"
    assert result["home_assistant"] == {
        "address": "https://ha.example:8123",
        "token_saved": True,
        "version": "2025.12.0",
    }
    assert result["testing_microphone"] is False
    world.ha.connected = False
    result = answer(await local(world).get_settings())["result"]
    assert result["home_assistant"] == {"address": None, "token_saved": False, "version": None}


async def test_configure_and_reset(world):
    api = local(world)
    reply = answer(await api.configure('{"motion": "none"}'))
    assert reply == {"ok": True, "result": {"settings": {**Settings().to_mapping(), "motion": "none"}}}
    assert answer(await api.reset('["motion"]'))["result"]["settings"]["motion"] == "full"
    assert answer(await api.configure("{")) == {
        "ok": False,
        "error": {"code": "invalid_request", "message": "the request is not JSON"},
    }
    assert answer(await api.configure('{"motion": "fast"}'))["error"]["code"] == "invalid_request"


async def test_a_bug_is_internal_and_says_only_its_kind(world, monkeypatch):
    async def broken(values):
        raise KeyError("secret")

    monkeypatch.setattr(world.service, "configure", broken)
    reply = answer(await local(world).configure("{}"))
    assert reply == {"ok": False, "error": {"code": "internal", "message": "KeyError"}}


async def test_pipelines(world):
    world.ha.pipeline_list = [
        {"id": "p1", "name": "Home"},
        {"id": "p2"},
        {"id": 3, "name": "bad id"},
        {"id": "p\n", "name": "bad id"},
    ]
    reply = answer(await local(world).pipelines())
    assert reply["result"] == {
        "pipelines": [{"id": "p1", "name": "Home"}, {"id": "p2", "name": "p2"}],
        "preferred": "p1",
    }
    world.ha.refuse = "timeout"
    assert answer(await local(world).pipelines())["error"] == {
        "code": "unavailable",
        "message": "Home Assistant did not answer in time",
    }
    world.ha.connected = False
    assert answer(await local(world).pipelines())["error"]["message"] == "Home Assistant is not connected"


async def test_microphones_and_the_test(world):
    api = local(world)
    assert answer(await api.microphones())["result"] == {"microphones": await microphones()}
    assert answer(await api.test_microphone(True))["result"] == {"testing": True}
    assert answer(await api.test_microphone(False))["result"] == {"testing": False}
    world.service.settings = Settings(muted=True)
    assert answer(await api.test_microphone(True))["error"]["code"] == "unavailable"


async def test_save_logs_in_first_then_saves_and_reconnects(world):
    store, checker = MemoryCredentials(), Checker()
    api = local(world, store, checker)
    reply = answer(await api.save_credentials("https://ha.example:8123/", f" {TOKEN} "))
    assert reply == {"ok": True, "result": {"version": "2025.12.0"}}
    assert checker.logins == [("https://ha.example:8123", TOKEN)]
    assert store.saved[0].base == "https://ha.example:8123" and store.saved[1] == TOKEN
    assert world.ha.reloads == 1


async def test_a_rejected_token_is_not_saved(world):
    store, checker = MemoryCredentials(), Checker()
    checker.failure = Failure("auth-invalid")
    reply = answer(await local(world, store, checker).save_credentials("https://ha.example", TOKEN))
    assert reply["error"] == {"code": "unavailable", "message": "Home Assistant rejected the access token"}
    assert store.saved is None and world.ha.reloads == 0


async def test_plain_http_is_warned_about(world):
    reply = answer(await local(world).test_connection("http://192.168.1.2:8123", TOKEN))
    assert reply["result"]["warning"] == credentials.PLAIN_WARNING


async def test_the_saved_token_goes_only_to_the_saved_address(world):
    store, checker = MemoryCredentials("https://ha.example"), Checker()
    api = local(world, store, checker)
    # Nothing typed: the saved address and token.
    assert answer(await api.test_connection("", ""))["ok"]
    # The same address typed again: still the saved token.
    assert answer(await api.test_connection("https://ha.example/", ""))["ok"]
    # Another address without a token: refused, nothing sent anywhere.
    reply = answer(await api.test_connection("https://elsewhere.example", ""))
    assert reply["error"]["message"] == "enter the access token for this address"
    assert checker.logins == [("https://ha.example", TOKEN)] * 2
    # A new token for the saved address.
    assert answer(await api.save_credentials("", OTHER))["ok"]
    assert store.saved[1] == OTHER


@pytest.mark.parametrize(
    ("url", "token", "message"),
    [
        ("", "", "enter the Home Assistant address first"),
        ("https://ha.example", "", "enter the access token"),
        ("ftp://ha.example", TOKEN, "must start with https://"),
        ("https://ha.example", "short", "32 to 1024 characters"),
    ],
)
async def test_what_is_refused_before_any_login(world, url, token, message):
    checker = Checker()
    reply = answer(await local(world, checker=checker).test_connection(url, token))
    assert reply["error"]["code"] == "invalid_request"
    assert message in reply["error"]["message"]
    assert checker.logins == []


async def test_forget(world):
    store = MemoryCredentials("https://ha.example")
    reply = answer(await local(world, store).forget())
    assert reply == {"ok": True, "result": {}}
    assert store.saved is None and store.forgotten == 1 and world.ha.reloads == 1


async def test_open_settings(world):
    await local(world).open_settings()
    assert world.window.opens == 1


@pytest.mark.parametrize(
    ("failure", "text"),
    [
        (Failure("auth-invalid"), "rejected the access token"),
        (Failure("insecure"), "inside your home"),
        (Failure("timeout"), "did not answer in time"),
        (Failure("unavailable", "ClientConnectorCertificateError"), "certificate is not trusted"),
        (Failure("unavailable", "ClientConnectorError"), "cannot be reached"),
        (Unreachable("pipeline-not-found"), "refused: pipeline-not-found"),
        (ValueError(), "cannot be reached"),
    ],
)
def test_explain(failure, text):
    assert text in explain(failure)


async def test_get_settings_says_how_updates_stand(world):
    result = answer(await local(world).get_settings())["result"]
    assert result["updates"] == {
        "installed": world.service.version,
        "staged": None,
        "checked": None,
        "result": None,
        "message": None,
        "problem": None,
        "automatic": True,
    }
    world.updates.staged = {"version": "9.0.0", "reason": "busy"}
    world.updates.automatic_on = False
    result = answer(await local(world).get_settings())["result"]
    assert result["updates"]["staged"] == {"version": "9.0.0", "reason": "busy"}
    assert result["updates"]["automatic"] is False
    # systemd not answering: automatic updates are not known.
    world.updates.broken = True
    world.updates.automatic_on = True
    result = answer(await local(world).get_settings())["result"]
    assert result["updates"]["automatic"] is None


async def test_get_settings_says_which_release_was_not_installed(world):
    problem = {"version": "9999.0.0", "kind": "programs", "details": "no compiler"}
    world.updates.problem = problem
    result = answer(await local(world).get_settings())["result"]
    assert result["updates"]["problem"] == problem
    # Installed by hand since: the record does not know, and it is no problem any more.
    world.updates.problem = {**problem, "version": world.service.version}
    result = answer(await local(world).get_settings())["result"]
    assert result["updates"]["problem"] is None


async def test_update_now_starts_the_update_unit(world):
    api = local(world)
    assert answer(await api.update_now()) == {"ok": True, "result": {}}
    assert world.updates.starts == 1
    # Even with automatic updates off: the person asked for it.
    world.updates.automatic_on = False
    assert answer(await api.update_now())["ok"] is True
    assert world.updates.starts == 2
    world.updates.broken = True
    reply = answer(await api.update_now())
    assert reply["error"]["code"] == "unavailable"
    assert world.updates.starts == 2


async def test_automatic_updates_on_and_off(world):
    api = local(world)
    assert answer(await api.set_automatic_updates(False))["ok"] is True
    assert world.updates.switches == [False]
    assert answer(await api.set_automatic_updates(True))["ok"] is True
    assert world.updates.switches == [False, True]
    world.updates.broken = True
    reply = answer(await api.set_automatic_updates(False))
    assert reply["error"]["code"] == "unavailable"
