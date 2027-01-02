"""What runs the services: systemd as always, the suite's command on a system without it, or nothing, and
then the installer says so. The suite is a recording stand-in that answers like `bigscreen-suite service`."""

import hashlib
import json
import os
import shutil
from subprocess import CompletedProcess, TimeoutExpired

import pytest

from plasma_assist import update
from plasma_assist.adapters import suite
from plasma_assist.update import UpdateError
from tests.component.test_install import ROOT, UNITS, VERSION, Home
from tests.component.test_update import World

SERVICE, TIMER = "plasma-assist.service", "plasma-assist-update.timer"
# `status` exits with what the file `code` says; the verb in `refused` fails.
SUITE = """#!/bin/sh
here=$(dirname "$0")/suite
echo "bigscreen-suite $*" >>"$STUB_LOG"
[ ! -f "$here/hangs" ] || exec sleep 30
[ "$1" = service ] || exit 2
[ "$2" != "$(cat "$here/refused" 2>/dev/null)" ] || exit 1
[ "$2" = status ] || exit 0
cat "$here/answer"
exit "$(cat "$here/code")"
"""


class Television(Home):
    def no_systemd(self, *, tool: bool = False) -> None:
        """Without systemctl, or with one that reaches no manager."""
        (self.stubs / "systemctl").unlink()
        if tool:
            (self.stubs / "systemctl").write_text('#!/bin/sh\necho "systemctl $*" >>"$STUB_LOG"\nexit 1\n')
            (self.stubs / "systemctl").chmod(0o755)

    def suite(self, code: int = 4, *, enabled: bool = False, backend: str = "xdg-supervisor") -> None:
        folder = self.launcher.parent / "suite"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "code").write_text(str(code))
        load = "not-found" if code == 4 else "loaded"
        active = "active" if code == 0 else "inactive"
        answer = {"name": SERVICE, "load": load, "active": active, "enabled": enabled, "backend": backend}
        (folder / "answer").write_text(json.dumps(answer))
        command = self.launcher.with_name("bigscreen-suite")
        command.write_text(SUITE)
        command.chmod(0o755)

    def suite_does(self, name: str, value: str = "") -> None:
        (self.launcher.parent / "suite" / name).write_text(value)

    def asked(self) -> list[str]:
        """What the suite was asked to do, without the questions."""
        words = [call.removeprefix("bigscreen-suite service ") for call in self.calls() if "-suite " in call]
        return [word for word in words if not word.startswith("status")]

    def described(self) -> dict:
        return json.loads((self.data / "services.json").read_text())

    def nothing_of_systemd(self) -> None:
        assert not any((self.units / unit).exists() for unit in UNITS) and not self.dbus.exists()
        assert not [call for call in self.calls() if call.startswith("systemctl") and "show-env" not in call]


@pytest.fixture
def tv(tmp_path):
    return Television(tmp_path)


def test_with_systemd_everything_is_as_it_was(tv):
    """Also beside a suite. The files' checksums are those of release 0.10.2."""
    tv.suite()
    tv.install()
    assert not (tv.data / "services.json").exists() and tv.asked() == []
    files = {path.name: path for path in [*(tv.units / unit for unit in UNITS), tv.dbus]}
    assert {name: hashlib.sha256(path.read_bytes()).hexdigest()[:16] for name, path in files.items()} == {
        "plasma-assist.service": "7db8969599411613",
        "plasma-assist-update.service": "7e4f9d29533f0785",
        "plasma-assist-update.timer": "e8768b9d49954ddd",
        "org.bigscreen.Assist.service": "3799921fe7022d37",
    }
    calls = [call for call in tv.calls() if call.startswith("systemctl") and "show-env" not in call]
    assert calls == [
        "systemctl --user daemon-reload",
        "systemctl --user enable --now plasma-assist-update.timer",
        "systemctl --user enable plasma-assist.service",
        "systemctl --user restart plasma-assist.service",
    ]


@pytest.mark.parametrize("tool", [False, True])
def test_without_systemd_the_suite_runs_them(tv, tool):
    tv.no_systemd(tool=tool)
    tv.suite()
    result = tv.install()
    tv.nothing_of_systemd()
    assert tv.asked() == [f"enable {TIMER}", f"enable {SERVICE}", f"restart {SERVICE}"]
    assert "bigscreen-suite service auto-update plasma-assist-update.timer off" in result.stdout
    told = tv.described()
    assert (told["schema"], told["backend"]) == (1, "suite")
    service, nightly = told["services"]
    assert service["program"] == [f"{tv.data}/current/venv/bin/plasma-assist-voice"]
    assert service["environment"] == {
        "PLASMA_ASSIST_OVERLAY": f"{tv.data}/current/bin/plasma-assist-overlay",
        "PLASMA_ASSIST_SETTINGS": f"{tv.data}/current/bin/plasma-assist-settings",
    }
    assert nightly["program"] == [f"{tv.data}/current/venv/bin/plasma-assist", "update"]
    assert nightly["schedule"]["at"] == "04:40"


def test_the_description_says_what_the_units_say():
    """Two descriptions of one thing."""
    told = json.loads((ROOT / "packaging/services.json.in").read_text())["services"]
    for service in told:
        unit = (ROOT / f"packaging/systemd/{service['name']}.service").read_text()
        text = " ".join(service["program"]).replace("@DATA@", "%h/.local/share/plasma-assist")
        assert f"ExecStart={text}\n" in unit
        for name, value in service["environment"].items():
            value = value.replace("@DATA@", "%h/.local/share/plasma-assist")
            assert name == "PLASMA_ASSIST_NIGHTLY" or f"Environment={name}={value}\n" in unit


def test_no_auto_update_and_no_start(tv):
    tv.no_systemd()
    tv.suite()
    tv.install("--no-auto-update")
    assert tv.asked() == [f"disable {TIMER}", f"enable {SERVICE}", f"restart {SERVICE}"]
    tv.log.unlink()
    result = tv.install("--no-start")
    assert tv.asked() == [] and "bigscreen-suite service start plasma-assist.service" in result.stdout


def test_a_switched_off_update_stays_off(tv):
    tv.no_systemd()
    tv.suite()
    tv.install()
    for enabled in (False, True):
        tv.suite(0, enabled=enabled)
        tv.log.unlink()
        result = tv.install()
        assert (f"enable {TIMER}" in tv.asked()) is enabled
        assert ("switched off and stays off" in result.stdout) is not enabled


@pytest.mark.parametrize("suite", ["missing", "older", "none", "hangs"])
def test_with_nothing_to_run_them_it_says_so(tv, suite):
    tv.no_systemd()
    if suite != "missing":
        tv.suite(2 if suite == "older" else 4, backend="none" if suite == "none" else "xdg-supervisor")
    if suite == "hangs":
        tv.suite_does("hangs")
    result = tv.install(PLASMA_ASSIST_SUITE_SECONDS="1")
    assert "installed WITHOUT its services" in result.stdout and "Started." not in result.stdout
    assert "plasma-bigscreen-suite/releases/latest/download/get.sh" in result.stdout
    assert f"{tv.data}/current/venv/bin/plasma-assist-voice" in result.stdout
    assert tv.described()["backend"] == "none" and tv.asked() == []
    tv.nothing_of_systemd()
    # The suite came later.
    tv.suite()
    (tv.launcher.parent / "suite/hangs").unlink(missing_ok=True)
    tv.install()
    assert tv.described()["backend"] == "suite" and f"restart {SERVICE}" in tv.asked()


@pytest.mark.parametrize("backend", ["xdg-supervisor", "dinit-user", "runit-user", "none", "systemd-user"])
def test_what_the_suite_names_is_used_and_it_starts_them_itself(tv, backend):
    tv.suite()
    result = tv.install(BIGSCREEN_SERVICE_BACKEND=backend)
    assert tv.asked() == [] and "WITHOUT" not in result.stdout
    assert not any("restart" in call for call in tv.calls())
    if backend == "systemd-user":
        assert all((tv.units / unit).is_file() for unit in UNITS) and not (tv.data / "services.json").exists()
    else:
        assert tv.described()["backend"] == ("none" if backend == "none" else "suite")
        tv.nothing_of_systemd()


@pytest.mark.parametrize("backend", ["xdg-supervisor", "dinit-user", "systemd-user", ""])
def test_a_switched_off_update_stays_off_when_the_suite_installs(tv, backend):
    """Where systemd runs them the suite does not name it. Elsewhere the timer is the suite's own, and
    nothing is asked of it here."""
    named = {"BIGSCREEN_SERVICE_BACKEND": backend} if backend else {}
    tv.suite(0, enabled=False, backend=backend or "systemd-user")
    tv.install(**named)
    tv.log.unlink()
    for version in (VERSION, "0.2.0"):  # once more, and an upgrade
        wheel = tv.tmp / f"plasma_assist-{version}-py3-none-any.whl"
        wheel.touch()
        tv.install("--wheel", str(wheel), STUB_TIMER="disabled", **named)
        assert os.readlink(tv.data / "current") == str(tv.release(version))
    assert tv.asked() == []
    changes = [call for call in tv.calls() if call.startswith("systemctl") and "is-enabled" not in call]
    assert not [call for call in changes if TIMER in call]


def test_activation_refuses_a_release_that_only_systemd_can_run(tv, tmp_path):
    tv.no_systemd()
    tv.suite()
    tv.install()
    earlier = tv.release("0.0.9")
    shutil.copytree(tv.release(), earlier, symlinks=True)
    for name in ("services.json.in", "services.sh"):
        (earlier / "share/plasma-assist/packaging" / name).unlink()
    result = tv.run("packaging/activate.sh", str(earlier))
    assert result.returncode == 1 and "0.0.9 runs under systemd only" in result.stderr
    assert os.readlink(tv.data / "current") == str(tv.release())
    tv.nothing_of_systemd()


@pytest.mark.parametrize("wish", ["", "dinit-user"])
def test_an_installation_of_systemd_is_not_taken_from_it_by_accident(tv, wish):
    tv.install()
    before = {unit: (tv.units / unit).read_bytes() for unit in UNITS}
    env = {"BIGSCREEN_SERVICE_BACKEND": "xdg-supervisor", "BIGSCREEN_SUITE_SERVICE_BACKEND": wish}
    result = tv.run("packaging/install.sh", "--overlay", str(tv.overlay()), **env)
    assert result.returncode == 1 and "Nothing was changed" in result.stderr
    assert {unit: (tv.units / unit).read_bytes() for unit in UNITS} == before


def test_an_installation_of_systemd_in_a_shell_without_it(tv):
    """A container that shares the home, say."""
    tv.install()
    tv.no_systemd()
    tv.suite()
    result = tv.run("packaging/install.sh", "--overlay", str(tv.overlay()))
    assert result.returncode == 1 and "there is no systemctl here" in result.stderr
    assert all((tv.units / unit).is_file() for unit in UNITS) and tv.asked() == []


@pytest.mark.parametrize("wish", ["auto", "dinit-user"])
@pytest.mark.parametrize("answers", [True, False])
def test_it_leaves_systemd_when_it_is_told_to(tv, wish, answers):
    tv.install()
    wants = tv.units / "graphical-session.target.wants"
    wants.mkdir()
    (wants / SERVICE).symlink_to(tv.units / SERVICE)
    if not answers:
        tv.no_systemd()
    tv.log.unlink()
    tv.install(BIGSCREEN_SERVICE_BACKEND="dinit-user", BIGSCREEN_SUITE_SERVICE_BACKEND=wish)
    stopped = [call for call in tv.calls() if "disable --now" in call]
    assert stopped == (
        [f"systemctl --user disable --now {unit}" for unit in (TIMER, SERVICE)] if answers else []
    )
    assert not wants.exists() and not any((tv.units / unit).exists() for unit in UNITS)
    assert tv.described()["backend"] == "suite"


def test_a_unit_that_cannot_be_disabled_keeps_the_installation(tv):
    tv.install()
    systemctl = tv.stubs / "systemctl"
    systemctl.write_text('#!/bin/sh\ncase "$*" in *disable*) exit 1 ;; esac\nexit 0\n')
    env = {"BIGSCREEN_SERVICE_BACKEND": "runit-user", "BIGSCREEN_SUITE_SERVICE_BACKEND": "auto"}
    result = tv.run("packaging/install.sh", "--overlay", str(tv.overlay()), **env)
    assert result.returncode != 0 and "nothing was switched" in result.stderr
    assert all((tv.units / unit).is_file() for unit in UNITS) and not (tv.data / "services.json").exists()


@pytest.mark.parametrize("backend", ["suite", "none", "none and the suite took over"])
def test_activation_by_the_updater_keeps_what_runs_them(tv, tmp_path, backend):
    tv.no_systemd()
    if backend == "suite":
        tv.suite()
    tv.install()
    if backend.endswith("over"):
        tv.suite(0)
    wheel = tmp_path / "plasma_assist-0.2.0-py3-none-any.whl"
    wheel.touch()
    tv.install("--stage-only", "--wheel", str(wheel))
    release = tv.release("0.2.0")
    tv.log.unlink()
    script = release / "share/plasma-assist/packaging/activate.sh"
    shutil.copy(script, tmp_path / "activate.sh")
    result = tv.run(str(script), str(release))
    assert result.returncode == 0, result.stderr
    assert os.readlink(tv.data / "current") == str(release)
    assert tv.described()["backend"] == ("none" if backend == "none" else "suite")
    tv.nothing_of_systemd()


def test_uninstalling(tv):
    tv.no_systemd()
    tv.suite()
    tv.install()
    tv.suite(0)
    tv.suite_does("refused", "disable")
    result = tv.run("packaging/uninstall.sh")
    assert result.returncode == 1 and f"Could not stop {TIMER}" in result.stderr and tv.data.is_dir()
    tv.suite_does("refused")
    tv.log.unlink()
    result = tv.run("packaging/uninstall.sh")
    assert result.returncode == 0, result.stderr
    assert tv.asked() == [f"disable {TIMER}", f"disable {SERVICE}"] and not tv.data.exists()
    tv.nothing_of_systemd()


def test_uninstalling_by_the_suite_which_stopped_them(tv):
    tv.no_systemd()
    tv.suite()
    tv.install()
    tv.log.unlink()
    result = tv.run("packaging/uninstall.sh", BIGSCREEN_SERVICE_BACKEND="xdg-supervisor")
    assert result.returncode == 0 and tv.calls() == ["update-desktop-database " + str(tv.desktop.parent)]


# The updater.


class Suite(World):
    """The world of test_update.py without systemd; `answer`: how the suite's `status` ends."""

    def __init__(self, folder, backend: str, answer: object) -> None:
        super().__init__(folder)
        self.answer = answer
        (self.data / "services.json").write_text(json.dumps({"schema": 1, "backend": backend}))

    def runner(self, argv, **options):
        assert argv[0] != "systemctl"
        if argv[:2] != [update.suite_command(), "service"]:
            return super().runner(argv, **options)
        assert options["timeout"] == update.SUITE_WAIT
        self.calls.append(argv)
        if argv[2] == "status":
            if isinstance(self.answer, BaseException):
                raise self.answer
            return CompletedProcess(argv, self.answer)
        assert argv[2:] == ["restart", SERVICE]
        self.running = self.current()
        self.restarts += 1
        return CompletedProcess(argv, 0)


@pytest.fixture(autouse=True)
def x86_64(monkeypatch):
    monkeypatch.setattr("platform.machine", lambda: "x86_64")


@pytest.mark.parametrize("backend", ["suite", "none"])
@pytest.mark.parametrize("answer", [0, 3])
def test_an_update_asks_the_suite_to_restart(tmp_path, backend, answer):
    world = Suite(tmp_path, backend, answer)
    assert world.run() == "updated"
    assert (world.running, world.restarts) == ("0.2.0", 1)


def test_an_unhealthy_release_is_undone_through_the_suite(tmp_path):
    world = Suite(tmp_path, "suite", 0)
    world.unhealthy = {"0.2.0"}
    with pytest.raises(UpdateError, match=r"switched back to 0\.1\.0$"):
        world.run()
    assert (world.current(), world.running, world.restarts) == ("0.1.0", "0.1.0", 2)


@pytest.mark.parametrize("answer", [4, FileNotFoundError(), TimeoutExpired("suite", 60)])
def test_an_update_with_nothing_to_restart_it(tmp_path, answer):
    world = Suite(tmp_path, "none", answer)
    assert world.run() == "updated"
    assert (world.current(), world.restarts) == ("0.2.0", 0)
    assert "It runs when the assistant is started again." in world.said[-1]


def test_a_suite_that_does_not_answer_switches_nothing(tmp_path):
    world = Suite(tmp_path, "suite", FileNotFoundError())
    with pytest.raises(UpdateError, match="bigscreen-suite does not answer"):
        world.run()
    assert world.current() == "0.1.0"


# The service.


@pytest.fixture
def updates(tv, monkeypatch):
    tv.suite(0, enabled=True)
    monkeypatch.setenv("STUB_LOG", str(tv.log))
    return suite.SuiteUpdates(tv.data, str(tv.launcher.with_name("bigscreen-suite")))


async def test_the_settings_window_reaches_the_suite(tv, updates):
    failed = tv.data / "state" / "build-failed"
    failed.parent.mkdir(parents=True)
    failed.write_text(f"{VERSION}\nno compiler\n")
    await updates.start()
    assert failed.exists()
    await updates.start(asked=True)
    assert not failed.exists() and updates.status()["staged"] is None
    await updates.set_automatic(False)
    await updates.set_automatic(True)
    start = "start plasma-assist-update.service"
    assert tv.asked() == [start, start, f"auto-update {TIMER} off", f"auto-update {TIMER} on"]


@pytest.mark.parametrize(("code", "enabled"), [(0, True), (3, False)])
async def test_automatic_is_the_timer_enabled(tv, updates, code, enabled):
    tv.suite(code, enabled=enabled)
    assert await updates.automatic() is enabled


async def test_what_the_suite_cannot_do_is_an_os_error(tv, updates, monkeypatch):
    tv.suite(4)
    with pytest.raises(OSError, match="does not know plasma-assist-update"):
        await updates.automatic()
    tv.suite(0)
    (tv.launcher.parent / "suite/answer").write_text("what?")
    with pytest.raises(OSError, match="does not know"):
        await updates.automatic()
    tv.suite_does("refused", "start")
    with pytest.raises(OSError, match="service start: exit status 1"):
        await updates.start()
    tv.suite_does("hangs")
    monkeypatch.setattr(suite, "TIMEOUT", 0.2)
    with pytest.raises(OSError, match="took too long"):
        await updates.start()
    with pytest.raises(OSError):
        await suite.SuiteUpdates(tv.data, "/nowhere/bigscreen-suite").start()
