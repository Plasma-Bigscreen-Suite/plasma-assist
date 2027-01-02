"""The updater's steps against a made-up world: a release page, downloads served from a folder, an
installer and activate.sh that act on a real data folder, systemctl, and a service that answers
get_state with the version of the release `current` pointed at when it was last restarted."""

import hashlib
import io
import os
import platform
import re
import tarfile
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from plasma_assist import update
from plasma_assist.update import UpdateError

PAGE = "https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/tag/"
DOWNLOAD = "https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/download/"


class World:
    def __init__(self, tmp_path: Path, installed: str = "0.1.0", latest: str = "v0.2.0") -> None:
        self.tmp = tmp_path
        self.data = tmp_path / "data"
        self.installed = installed
        self.page = PAGE + latest
        self.served = tmp_path / "served"
        self.served.mkdir()
        self.calls: list[list[str]] = []
        self.said: list[str] = []
        self.slept = 0.0
        self.states: list[str] = []  # what get_state reports before falling back to "idle"
        self.running: str | None = installed  # the version the service runs, None: stopped
        self.unhealthy: set[str] = set()  # versions that never answer after a restart
        self.restarts = 0
        self.reports: dict[str, str] = {}  # version -> the version it claims to be
        self.unit = True
        self.stage_fails: int = 0  # the installer's exit status
        self.make_release(installed)
        (self.data / "current").symlink_to(self.data / "releases" / installed)
        self.publish(latest.removeprefix("v"), latest)

    def make_release(self, version: str) -> Path:
        release = self.data / "releases" / version
        (release / "share" / "plasma-assist" / "packaging").mkdir(parents=True)
        (release / "share" / "plasma-assist" / "packaging" / "activate.sh").write_text("activate")
        return release

    def publish(self, version: str, tag: str, *, sums: tuple[str, ...] | None = None) -> None:
        wheel, overlay, source = update.assets(version)
        (self.served / wheel).write_bytes(b"wheel")
        if overlay:  # there is one for x86_64 only
            (self.served / overlay).write_bytes(b"overlay")
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            data = b"installer"
            info = tarfile.TarInfo(f"plasma-assist-{version}/packaging/install.sh")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        (self.served / source).write_bytes(buffer.getvalue())
        names = sums if sums is not None else tuple(filter(None, (wheel, overlay, source, "get.sh")))
        (self.served / "get.sh").write_bytes(b"get")
        lines = [f"{hashlib.sha256((self.served / name).read_bytes()).hexdigest()}  {name}" for name in names]
        (self.served / "SHA256SUMS").write_text("\n".join(lines) + "\n")
        self.tag = tag

    # The injected side effects.

    def latest(self) -> str:
        if self.page is None:
            raise OSError("offline")
        return self.page

    def fetch(self, url: str, path: Path) -> None:
        assert url.startswith(DOWNLOAD + self.tag + "/")
        name = url.rsplit("/", 1)[1]
        if not (self.served / name).exists():
            raise OSError(f"404 {name}")
        path.write_bytes((self.served / name).read_bytes())

    def runner(self, argv: list[str], **options) -> CompletedProcess:
        self.calls.append(argv)
        code = 0
        if argv[0] == "sh" and argv[1].endswith("install.sh"):
            assert Path(argv[1]).read_text() == "installer"
            assert argv[2] == "--wheel" and Path(argv[3]).exists()
            assert argv[4] == "--overlay"
            assert Path(argv[5]).is_file() if platform.machine() == "x86_64" else argv[5] == ""
            assert argv[6] == "--stage-only"
            version = Path(argv[1]).parents[1].name.removeprefix("plasma-assist-")
            if self.stage_fails:
                (self.data / "releases" / f"{version}.new").mkdir(parents=True)
                code = int(self.stage_fails)
                if code == update.NO_BUILD:  # as install.sh does
                    (self.data / "state").mkdir(exist_ok=True)
                    (self.data / "state" / "bad-versions").write_text(f"v{version} no-build\n")
            else:
                self.make_release(version)
        elif argv[0] == "sh" and argv[1].endswith("activate.sh"):
            assert Path(argv[1]).is_relative_to(Path(argv[2]))
            current = self.data / "current"
            current.unlink()
            current.symlink_to(argv[2])
        elif argv[:3] == ["systemctl", "--user", "cat"]:
            code = 0 if self.unit else 1
        elif argv[:3] == ["systemctl", "--user", "restart"]:
            self.running = Path(os.readlink(self.data / "current")).name
            self.restarts += 1
        return CompletedProcess(argv, code)

    def call(self, request: dict) -> dict | None:
        assert request == {"command": "get_state"}
        if self.running is None or (self.restarts and self.running in self.unhealthy):
            return None
        state = self.states.pop(0) if self.states else "idle"
        version = self.reports.get(self.running, self.running)
        return {"ok": True, "result": {"state": state, "version": version}}

    def sleep(self, seconds: float) -> None:
        self.slept += seconds

    def run(self, **options) -> str:
        return update.run(
            installed=self.installed,
            latest=self.latest,
            fetch=self.fetch,
            runner=self.runner,
            call=self.call,
            data=self.data,
            sleep=self.sleep,
            say=self.said.append,
            **options,
        )

    # Looking.

    def current(self) -> str:
        return Path(os.readlink(self.data / "current")).name

    def releases(self) -> list[str]:
        return sorted(path.name for path in (self.data / "releases").iterdir())

    def bad(self) -> str:
        path = self.data / "state" / "bad-versions"
        return path.read_text() if path.exists() else ""

    def leftovers(self) -> list[str]:
        return [path.name for path in self.data.iterdir() if path.name.startswith("update.")]


@pytest.fixture(autouse=True)
def x86_64(monkeypatch):
    monkeypatch.setattr("platform.machine", lambda: "x86_64")


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_a_newer_release_is_staged_switched_to_and_checked(world):
    assert world.run() == "updated"
    assert world.current() == "0.2.0"
    assert world.running == "0.2.0"
    assert world.releases() == ["0.1.0", "0.2.0"]
    assert world.calls[1] == ["systemctl", "--user", "cat", "plasma-assist.service"]
    assert world.calls[2][1] == str(world.data / "releases/0.2.0/share/plasma-assist/packaging/activate.sh")
    assert world.calls[3] == ["systemctl", "--user", "restart", "plasma-assist.service"]
    assert "Updated Plasma Assist from 0.1.0 to 0.2.0." in world.said
    assert not world.leftovers()


def test_offline(world):
    world.page = None
    with pytest.raises(UpdateError, match="cannot reach the release page"):
        world.run()
    assert world.current() == "0.1.0" and not world.calls


def test_a_redirect_that_is_not_a_tag(world):
    world.page = "https://github.com/login"
    with pytest.raises(UpdateError, match="did not lead to a release"):
        world.run()
    assert not world.calls


@pytest.mark.parametrize("latest", ["v0.1.0", "v0.0.9", "0.1.0-rc.1"])
def test_the_same_or_an_older_version_is_never_installed(tmp_path, latest):
    world = World(tmp_path, latest=latest)
    assert world.run() == "current"
    assert not world.calls and world.current() == "0.1.0"
    assert world.said == ["Plasma Assist 0.1.0 is the latest release."]


def test_a_checksum_mismatch_stages_nothing(world):
    (world.served / update.assets("0.2.0")[0]).write_bytes(b"tampered")
    with pytest.raises(UpdateError, match="does not match"):
        world.run()
    assert not world.calls and world.releases() == ["0.1.0"] and not world.leftovers()


def test_every_file_must_be_in_the_checksums(world):
    wheel, overlay, _ = update.assets("0.2.0")
    world.publish("0.2.0", "v0.2.0", sums=(wheel, overlay))
    with pytest.raises(UpdateError, match=re.escape("does not list plasma-assist-0.2.0-source.tar.gz")):
        world.run()
    assert not world.calls


@pytest.mark.parametrize("missing", ["SHA256SUMS", 0, 1, 2])
def test_a_missing_asset(world, missing):
    name = missing if isinstance(missing, str) else update.assets("0.2.0")[missing]
    (world.served / name).unlink()
    with pytest.raises(UpdateError, match=f"cannot download {name}"):
        world.run()
    assert not world.calls and not world.leftovers()


def test_a_source_without_an_installer(world):
    _, _, source = update.assets("0.2.0")
    with tarfile.open(world.served / source, "w:gz") as archive:
        info = tarfile.TarInfo("plasma-assist-0.2.0/README.md")
        archive.addfile(info, io.BytesIO(b""))
    lines = (world.served / "SHA256SUMS").read_text().splitlines()
    digest = hashlib.sha256((world.served / source).read_bytes()).hexdigest()
    lines = [f"{digest}  {source}" if line.endswith(source) else line for line in lines]
    (world.served / "SHA256SUMS").write_text("\n".join(lines))
    with pytest.raises(UpdateError, match=re.escape("has no packaging/install.sh")):
        world.run()
    assert not world.calls


def test_a_failed_stage_leaves_current_alone(world):
    world.stage_fails = True
    with pytest.raises(UpdateError, match=re.escape("installer of 0.2.0 failed")):
        world.run()
    assert world.current() == "0.1.0" and world.releases() == ["0.1.0"]
    assert len(world.calls) == 1 and not world.leftovers()


def test_a_release_without_a_build_for_this_computer_says_so_and_is_not_downloaded_again(world, monkeypatch):
    monkeypatch.setattr("platform.machine", lambda: "armv7l")
    monkeypatch.setattr("platform.architecture", lambda: ("32bit", "ELF"))
    world.stage_fails = update.NO_BUILD
    with pytest.raises(UpdateError) as error:
        world.run()
    message = str(error.value)
    assert message.startswith("Plasma Assist 0.2.0 has no build for this computer (armv7l 32bit, Python 3.")
    assert "staying on 0.1.0" in message and "needs a 64-bit Intel or AMD, ARM or RISC-V system" in message
    assert status(world)["message"] == message
    assert world.current() == "0.1.0" and world.releases() == ["0.1.0"] and not world.leftovers()
    # The next nights: no download, no failure, and what it says stays the same.
    world.calls.clear()
    assert world.run() == "skipped-bad"
    assert world.calls == [] and status(world)["message"] == message
    # The next release is tried.
    world.stage_fails = 0
    world.page = PAGE + "v0.3.0"
    world.publish("0.3.0", "v0.3.0")
    assert world.run() == "updated"


def test_never_idle_defers_and_the_next_run_reuses_the_staged_release(world):
    world.states = ["listening"] * 1000
    assert world.run(idle_wait=60) == "deferred"
    assert world.current() == "0.1.0" and world.releases() == ["0.1.0", "0.2.0"]
    assert world.slept == 60
    assert any("busy" in line for line in world.said)
    world.states = ["responding"]
    world.calls.clear()
    assert world.run() == "updated"
    assert not any(call[1].endswith("install.sh") for call in world.calls if call[0] == "sh")
    assert "Plasma Assist 0.2.0 is already staged." in world.said
    assert world.current() == "0.2.0"


def test_a_busy_service_is_waited_for(world):
    world.states = ["listening", "listening", "processing"]
    assert world.run() == "updated"
    assert world.slept == 2 * update.POLL


def test_unhealthy_after_the_switch_rolls_back_and_is_remembered(world):
    world.unhealthy = {"0.2.0"}
    with pytest.raises(UpdateError, match=re.escape("v0.2.0 was unhealthy; switched back to 0.1.0") + "$"):
        world.run(health_wait=5)
    assert world.current() == "0.1.0" and world.running == "0.1.0"
    assert world.releases() == ["0.1.0"]
    assert world.bad() == "v0.2.0\n"
    rollback = [call for call in world.calls if call[0] == "sh"][-1]
    assert rollback == ["sh", str(world.data / "releases/0.1.0/share/plasma-assist/packaging/activate.sh"),
                        str(world.data / "releases/0.1.0")]  # fmt: skip
    world.calls.clear()
    assert world.run() == "skipped-bad"
    assert not world.calls
    assert "Plasma Assist v0.2.0 failed here before; staying on 0.1.0." in world.said


def test_the_wrong_version_after_the_restart_rolls_back(world):
    world.reports = {"0.2.0": "0.1.0"}
    with pytest.raises(UpdateError, match="unhealthy"):
        world.run(health_wait=3)
    assert world.current() == "0.1.0" and world.bad() == "v0.2.0\n"
    assert world.slept == 3


def test_a_failing_rollback_says_so_and_leaves_the_old_release_active(world):
    world.unhealthy = {"0.2.0", "0.1.0"}
    with pytest.raises(UpdateError, match="which did not report healthy either"):
        world.run(health_wait=2)
    assert world.current() == "0.1.0" and world.bad() == "v0.2.0\n"


def test_a_failed_activation_rolls_back(world):
    original = world.runner

    def runner(argv, **options):
        if argv[0] == "sh" and "0.2.0" in argv[1] and argv[1].endswith("activate.sh"):
            world.calls.append(argv)
            return CompletedProcess(argv, 1)
        return original(argv, **options)

    world.runner = runner
    with pytest.raises(UpdateError, match="unhealthy"):
        world.run()
    assert world.current() == "0.1.0"


def test_a_stopped_service_counts_as_idle_and_is_not_started(world):
    world.running = None
    assert world.run() == "updated"
    assert world.current() == "0.2.0" and world.running is None
    assert not any(call[:3] == ["systemctl", "--user", "restart"] for call in world.calls)
    assert world.slept == 0


def test_no_unit_is_an_error_before_switching(world):
    world.unit = False
    with pytest.raises(UpdateError, match="not installed as a user unit"):
        world.run()
    assert world.current() == "0.1.0"
    assert not any(call[0] == "sh" and call[1].endswith("activate.sh") for call in world.calls)


def test_the_bad_list_is_kept_with_other_versions(world):
    (world.data / "state").mkdir()
    (world.data / "state" / "bad-versions").write_text("v0.1.5\n")
    assert world.run() == "updated"
    assert world.bad() == "v0.1.5\n"


# What the last run did, for the settings window and for the runs after it.

NOW = 1_765_000_000.0


def test_a_recorded_build_failure_is_about_one_release(world):
    (world.data / "state").mkdir()
    (world.data / "state/build-failed").write_text("0.1.9\nno compiler")
    assert world.run(nightly=True) == "updated"
    (world.data / "state/build-failed").write_text("0.3.0")
    world.installed = "0.2.0"
    world.page = PAGE + "v0.3.0"
    assert world.run(nightly=True) == "skipped-bad"
    assert status(world)["message"].endswith("staying on 0.2.0: building its programs failed.")


def status(world) -> dict:
    return update.status(world.data)


def test_nothing_known_before_the_first_run(world):
    assert status(world) == dict.fromkeys(("staged", "checked", "result", "message", "problem"))
    (world.data / "state").mkdir()
    (world.data / "state" / "update.json").write_text("{not json")
    assert status(world)["staged"] is None
    (world.data / "state" / "update.json").write_text("[]")
    assert status(world)["result"] is None


def test_a_deferred_release_is_remembered_until_it_is_switched_to(world):
    world.states = ["listening"] * 1000
    assert world.run(idle_wait=10, clock=lambda: NOW) == "deferred"
    assert status(world) == {
        "staged": {"version": "0.2.0", "reason": "busy"},
        "checked": "2025-12-06T05:46:40+00:00",
        "result": "deferred",
        "message": "The assistant was busy; 0.2.0 is staged and is switched to on the next run.",
        "problem": None,
    }
    world.states = []
    assert world.run(clock=lambda: NOW + 60) == "updated"
    assert status(world)["staged"] is None
    assert status(world)["result"] == "updated"
    assert status(world)["checked"] == "2025-12-06T05:47:40+00:00"


def test_offline_a_staged_release_is_still_switched_to(world):
    world.states = ["listening"] * 1000
    world.run(idle_wait=0)
    world.page = None
    world.states = []
    assert world.run() == "updated"
    assert world.current() == "0.2.0"
    assert "Cannot reach the release page; switching to the staged 0.2.0." in world.said
    assert status(world)["staged"] is None


def test_offline_with_nothing_staged_is_recorded(world):
    world.page = None
    with pytest.raises(UpdateError):
        world.run()
    assert status(world)["result"] == "failed"
    assert status(world)["message"] == "cannot reach the release page (OSError)"
    assert status(world)["staged"] is None


def test_a_staged_release_that_could_not_be_switched_to_waits(world):
    world.unit = False
    with pytest.raises(UpdateError):
        world.run()
    assert status(world)["staged"] == {"version": "0.2.0", "reason": "failed"}
    assert status(world)["result"] == "failed"


def test_a_bad_or_older_staged_release_is_not_waiting(world):
    world.unhealthy = {"0.2.0"}
    with pytest.raises(UpdateError):
        world.run(health_wait=1)
    assert status(world)["staged"] is None
    assert world.run() == "skipped-bad"
    assert status(world)["result"] == "skipped-bad" and status(world)["staged"] is None
    # Offline, the bad one is not switched to either.
    world.page = None
    with pytest.raises(UpdateError, match="cannot reach"):
        world.run()


def test_current_is_recorded(tmp_path):
    world = World(tmp_path, latest="v0.1.0")
    assert world.run() == "current"
    assert status(world)["result"] == "current"
    assert status(world)["message"] == "Plasma Assist 0.1.0 is the latest release."


# A release that was found and not installed, for the warning in the settings window.

AGAIN = ". It is tried again at the next check, or when you choose Update now."


def spoil(world, kind: str) -> None:
    if kind == "download":
        (world.served / update.assets("0.2.0")[0]).unlink()
    elif kind == "verification":
        (world.served / update.assets("0.2.0")[0]).write_bytes(b"tampered")
    elif kind == "services":
        world.unit = False
    elif kind == "unhealthy":
        world.unhealthy = {"0.2.0"}
    else:
        world.stage_fails = {"install": 1, "no-build": update.NO_BUILD}[kind]


@pytest.mark.parametrize(
    ("kind", "details"),
    [
        ("download", "cannot download plasma_assist-0.2.0-py3-none-any.whl (OSError)" + AGAIN),
        (
            "verification",
            "plasma_assist-0.2.0-py3-none-any.whl does not match the release's SHA256SUMS" + AGAIN,
        ),
        ("install", "the installer of 0.2.0 failed; nothing was switched" + AGAIN),
        ("services", "plasma-assist.service is not installed as a user unit; nothing was switched" + AGAIN),
        ("no-build", ""),  # update.no_build, which names this computer
        (
            "unhealthy",
            "v0.2.0 was unhealthy; switched back to 0.1.0. It is not tried again; "
            "a later release is installed by itself.",
        ),
    ],
)
def test_a_release_that_was_not_installed_is_a_problem_until_an_update_succeeds(world, kind, details):
    spoil(world, kind)
    with pytest.raises(UpdateError):
        world.run(health_wait=1)
    details = details or update.no_build("0.2.0", "0.1.0")
    problem = {"version": "0.2.0", "kind": kind, "details": details}
    assert status(world)["problem"] == problem
    # The next check finds the same.
    if kind in ("no-build", "unhealthy"):
        assert world.run(nightly=True) == "skipped-bad"
    else:
        with pytest.raises(UpdateError):
            world.run(nightly=True)
    assert status(world)["problem"] == problem
    # Offline nothing was tried: it is still what went wrong last.
    page, world.page = world.page, None
    world.unit = True
    if kind != "services":  # that one is staged, and switched to
        with pytest.raises(UpdateError, match="cannot reach"):
            world.run()
        assert status(world)["problem"] == problem
    # A later release that installs ends it.
    world.stage_fails = 0
    world.page = page.replace("v0.2.0", "v0.3.0")
    world.publish("0.3.0", "v0.3.0")
    assert world.run() == "updated"
    assert status(world)["problem"] is None


def test_offline_alone_is_no_problem(world):
    world.page = None
    with pytest.raises(UpdateError):
        world.run()
    assert status(world)["problem"] is None


def test_a_release_the_person_put_on_the_list_is_no_problem(world):
    spoil(world, "download")
    with pytest.raises(UpdateError):
        world.run()
    (world.data / "state/bad-versions").write_text("v0.2.0\n")
    assert world.run() == "skipped-bad"
    assert status(world)["problem"] is None


def test_a_release_that_waits_is_no_problem(world):
    spoil(world, "install")
    with pytest.raises(UpdateError):
        world.run()
    world.stage_fails = 0
    world.states = ["listening"] * 1000
    assert world.run(idle_wait=0) == "deferred"
    assert status(world)["problem"] is None
