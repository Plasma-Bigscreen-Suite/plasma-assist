"""The plasma-assist command against a fake service on the private bus, and setup against the fake
Home Assistant. The command runs its own event loop, so the fakes run on a loop in a thread."""

import asyncio
import io
import json
import os
import stat
import threading
from pathlib import Path

import pytest
from dbus_fast.aio import MessageBus

from plasma_assist import __version__, cli, update
from plasma_assist.adapters import files, github, recognisers
from plasma_assist.adapters.dbus_api import AssistObject, LocalObject, serve
from plasma_assist.core.protocol import Refusal
from tests.fake_ha import Behaviour, FakeHomeAssistant

TOKEN = "eyJhbGciOiJIUzI1NiJ9." + "s" * 100


@pytest.fixture(scope="module")
def loop():
    """An event loop in a thread, for the fakes."""
    running = asyncio.new_event_loop()
    thread = threading.Thread(target=running.run_forever, daemon=True)
    thread.start()
    yield running
    running.call_soon_threadsafe(running.stop)
    thread.join()


def on(loop, coroutine):
    return asyncio.run_coroutine_threadsafe(coroutine, loop).result(10)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return tmp_path


@pytest.fixture
def service(loop):
    """A stand-in for the service: records each request, answers with `reply`."""

    class Service:
        def __init__(self) -> None:
            self.requests: list[dict] = []
            self.reply = {"ok": True, "result": {"state": "idle"}}

        async def execute(self, raw: str) -> str:
            request = json.loads(raw)
            self.requests.append(request)
            return json.dumps({"id": request["id"], **self.reply})

    fake = Service()

    async def start():
        bus = await MessageBus().connect()
        await serve(bus, AssistObject("9.9.9", fake.execute))
        return bus

    bus = on(loop, start())
    yield fake

    async def close():
        bus.disconnect()
        await bus.wait_for_disconnect()

    on(loop, close())


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["activate"], {"command": "activate", "source": "cli"}),
        (["toggle"], {"command": "toggle", "source": "cli"}),
        (["cancel"], {"command": "cancel"}),
        (["back"], {"command": "back"}),
        (["expand"], {"command": "expand"}),
        (["state"], {"command": "get_state"}),
        (["mute"], {"command": "set_muted", "muted": True}),
        (["unmute"], {"command": "set_muted", "muted": False}),
        (["wake-word", "on"], {"command": "set_wake_word", "enabled": True}),
        (["wake-word", "off"], {"command": "set_wake_word", "enabled": False}),
        (
            ["wake-word", "on", "--mode", "home_assistant"],
            {"command": "set_wake_word", "enabled": True, "mode": "home_assistant"},
        ),
        (["open-url", "plasma-assist://activate"], {"command": "activate"}),
        (["open-url", "plasma-assist://wake-word/off"], {"command": "set_wake_word", "enabled": False}),
    ],
)
def test_requests(service, argv, expected, capsys):
    assert cli.main(argv) == 0
    (request,) = service.requests
    request_id = request.pop("id")
    assert len(request_id) == 32
    assert request == expected
    assert json.loads(capsys.readouterr().out) == {"state": "idle"}


def test_fresh_ids(service):
    cli.main(["cancel"])
    cli.main(["cancel"])
    assert service.requests[0]["id"] != service.requests[1]["id"]


def test_refusal_exits_1(service, capsys):
    service.reply = {"ok": False, "error": {"code": "unavailable", "message": "no microphone"}}
    assert cli.main(["activate"]) == 1
    assert capsys.readouterr().err == "unavailable: no microphone\n"


def test_bad_link_is_a_usage_error(service, capsys):
    assert cli.main(["open-url", "plasma-assist://activate?source=remote"]) == 2
    assert service.requests == []
    assert "query" in capsys.readouterr().err


def test_usage_errors():
    for argv in ([], ["fly"], ["wake-word"], ["wake-word", "on", "--mode", "off"]):
        with pytest.raises(SystemExit) as exit:
            cli.main(argv)
        assert exit.value.code == 2


def test_not_running(capsys):
    assert cli.main(["state"]) == 3
    assert "not running" in capsys.readouterr().err


def test_version(capsys):
    assert cli.main(["version"]) == 0
    assert capsys.readouterr().out.strip() == __version__


# Setup.


@pytest.fixture
def ha(loop):
    server = FakeHomeAssistant(Behaviour(token=TOKEN))
    on(loop, server.start())
    yield server
    on(loop, server.stop())


def test_setup_with_the_token_on_stdin(ha, home, service, capsys):
    stdin = io.StringIO(f"{ha.url}\n{TOKEN}\n")
    assert cli.setup(None, False, stdin) == 0
    path = home / "config" / "plasma-assist" / "credentials.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert json.loads(path.read_text())["token"] == TOKEN
    out, err = capsys.readouterr()
    assert "Connected to Home Assistant 2026.12.0" in out
    assert "not encrypted" in err  # http on 127.0.0.1 is allowed, with the warning
    assert TOKEN not in out + err
    assert [request["command"] for request in service.requests] == ["get_state"]


def test_setup_from_main_reads_stdin(ha, home, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{TOKEN}\n"))
    assert cli.main(["setup", "--url", ha.url]) == 0  # no service running: still saved
    assert (home / "config" / "plasma-assist" / "credentials.json").exists()


def test_setup_on_a_terminal_asks_without_echo(ha, home, monkeypatch):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    asked = []
    monkeypatch.setattr("getpass.getpass", lambda prompt: asked.append(prompt) or TOKEN)
    assert cli.setup(ha.url, False, Terminal("")) == 0
    assert asked and "hidden" in asked[0]


def test_setup_with_a_rejected_token_writes_nothing(ha, home, capsys):
    assert cli.setup(ha.url, False, io.StringIO("w" * 64 + "\n")) == 1
    assert not (home / "config" / "plasma-assist" / "credentials.json").exists()
    out, err = capsys.readouterr()
    assert "auth-invalid" in err
    assert "w" * 64 not in out + err


@pytest.mark.parametrize(
    ("url", "token", "message"),
    [
        ("http://8.8.8.8:8123", TOKEN, "inside your home"),
        ("https://127.0.0.1:1", TOKEN, "unavailable"),
        ("ftp://homeassistant.local", TOKEN, "http"),
        ("https://homeassistant.local", "short", "characters"),
    ],
)
def test_setup_refusals(home, url, token, message, capsys):
    assert cli.setup(url, False, io.StringIO(token + "\n")) == 1
    assert not (home / "config" / "plasma-assist").exists()
    err = capsys.readouterr().err
    assert message in err
    assert TOKEN not in err


def test_setup_with_captions(ha, home, monkeypatch, capsys):
    calls = []

    class Done:
        returncode = 0

    def download(model, directory, *, progress):
        progress(50, 100)
        calls.append(("download", model.name, directory))
        return directory / model.name

    monkeypatch.setattr("subprocess.run", lambda argv, check: calls.append(argv[1:]) or Done())
    monkeypatch.setattr(recognisers, "download", download)
    assert cli.setup(ha.url, True, io.StringIO(TOKEN + "\n")) == 0
    lock = Path(cli.__file__).parent / "requirements" / "partials.txt"
    assert lock.read_text().count("\nsherpa-onnx==") == 1
    assert calls == [
        ["-m", "pip", "install", "--quiet", "--require-hashes", "--only-binary", ":all:", "-r", str(lock)],
        ("download", recognisers.CAPTIONS.name, home / "data" / "plasma-assist" / "models"),
    ]
    assert files.ExtrasFile().read() == ["partials"]
    assert " 50%" in capsys.readouterr().out


def test_captions_failures(home, monkeypatch, capsys):
    class Failed:
        returncode = 1

    monkeypatch.setattr("subprocess.run", lambda argv, check: Failed())
    assert cli.install_captions() == 1

    class Done:
        returncode = 0

    def broken(model, directory, *, progress):
        raise recognisers.DownloadError("the archive's SHA-256 does not match")

    monkeypatch.setattr("subprocess.run", lambda argv, check: Done())
    monkeypatch.setattr(recognisers, "download", broken)
    assert cli.install_captions() == 1
    assert "SHA-256" in capsys.readouterr().err


# The service's entry point.


def test_voice_refuses_loose_credentials(home):
    store = files.CredentialsFile()
    store.save("https://ha.example.org", TOKEN)
    store.path.chmod(0o644)
    assert cli.voice() == 78


@pytest.fixture
def settings_service(loop):
    """A stand-in service with the local interface: OpenSettings opens, or is refused."""

    class Local:
        def __init__(self) -> None:
            self.opened = 0
            self.refusal: Refusal | None = None

        async def open_settings(self) -> None:
            if self.refusal:
                raise self.refusal
            self.opened += 1

    fake = Local()

    async def start():
        bus = await MessageBus().connect()
        local = LocalObject()
        local.local = fake
        await serve(bus, AssistObject("9.9.9", lambda raw: None), local)
        return bus

    bus = on(loop, start())
    yield fake
    on(loop, asyncio.sleep(0))
    bus.disconnect()


def test_settings_opens_the_window(settings_service, capsys):
    assert cli.main(["settings"]) == 0
    assert settings_service.opened == 1
    settings_service.refusal = Refusal("locked", "the session is locked")
    assert cli.main(["settings"]) == 1
    assert "plasma-assist: the session is locked" in capsys.readouterr().err


def test_settings_without_the_service(capsys):
    assert cli.main(["settings"]) == 3
    assert "not running" in capsys.readouterr().err


def test_settings_program(tmp_path, monkeypatch):
    monkeypatch.setenv("PLASMA_ASSIST_SETTINGS", "/opt/settings")
    assert cli.settings_program() == "/opt/settings"
    monkeypatch.delenv("PLASMA_ASSIST_SETTINGS")
    monkeypatch.setattr("sys.prefix", str(tmp_path / "venv"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert cli.settings_program() == "plasma-assist-settings"


def test_overlay_program(tmp_path, monkeypatch):
    monkeypatch.setenv("PLASMA_ASSIST_OVERLAY", "/opt/overlay")
    assert cli.overlay_program() == "/opt/overlay"
    monkeypatch.delenv("PLASMA_ASSIST_OVERLAY")
    monkeypatch.setattr("sys.prefix", str(tmp_path / "venv"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert cli.overlay_program() == "plasma-assist-overlay"
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "plasma-assist-overlay").write_text("")
    assert cli.overlay_program() == str(tmp_path / "bin" / "plasma-assist-overlay")


# Update.


def test_ask(service):
    reply = cli.ask({"command": "get_state"})
    assert reply is not None and reply.pop("id")
    assert reply == {"ok": True, "result": {"state": "idle"}}
    assert service.requests[0]["command"] == "get_state"


def test_ask_without_the_service():
    assert cli.ask({"command": "get_state"}) is None


def test_update_when_offline(home, monkeypatch, capsys):
    def offline(url):
        assert url == "https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/latest"
        raise OSError("offline")

    monkeypatch.setattr(github, "latest", offline)
    assert cli.main(["update"]) == 1
    assert "cannot reach the release page" in capsys.readouterr().err


def test_update_when_current(home, monkeypatch, capsys):
    page = f"https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/tag/v{__version__}"
    monkeypatch.setattr(github, "latest", lambda url: page)
    assert cli.main(["update"]) == 0
    assert "is the latest release" in capsys.readouterr().out


def test_the_run_of_the_update_unit_is_the_nightly_one(monkeypatch):
    monkeypatch.delenv("SYSTEMD_EXEC_PID", raising=False)
    assert cli.nightly() is False
    # A terminal has systemd's variable from what it was started by.
    monkeypatch.setenv("SYSTEMD_EXEC_PID", "1")
    assert cli.nightly() is False
    monkeypatch.setenv("SYSTEMD_EXEC_PID", str(os.getpid()))
    assert cli.nightly() is True
    # The suite's job.
    monkeypatch.delenv("SYSTEMD_EXEC_PID")
    monkeypatch.setenv("PLASMA_ASSIST_NIGHTLY", "1")
    assert cli.nightly() is True


def test_update_runs_tools_through_subprocess(home, monkeypatch):
    """The command hands the updater subprocess.run (without check) and the data folder."""
    seen = {}

    def run(**options):
        seen["result"] = options["runner"](["true"], capture_output=True)
        seen["data"] = options["data"]
        return "current"

    monkeypatch.setattr(update, "run", run)
    assert cli.main(["update"]) == 0
    assert seen["result"].returncode == 0
    assert seen["data"] == home / "data" / "plasma-assist"
