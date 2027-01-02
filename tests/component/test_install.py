"""get.sh, install.sh, activate.sh and uninstall.sh, run in a throwaway home. Every outside tool
(python3, uv, systemctl, cmake, curl, the desktop database tools) is a recording stand-in; PATH
holds only those and a fixed list of basic tools, so nothing on the computer is reached."""

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
STUB = ROOT / "tests" / "fixtures" / "install" / "stub-tool.sh"
VERSION = "0.1.0"
STUBBED = (
    "python3", "uv", "systemctl", "cmake", "c++", "make", "dnf", "nproc", "uname", "curl",
    "update-desktop-database", "xdg-mime",
)  # fmt: skip
BASIC = (
    "sh", "sed", "grep", "head", "basename", "dirname", "readlink", "ln", "mv", "cp", "rm", "mkdir", "rmdir",
    "mktemp", "tar", "gzip", "chmod", "cat", "printf", "echo", "env", "true", "touch", "tail",
    "find", "awk", "od", "tr", "nice", "sleep", "ls", "date",
)  # fmt: skip
LOCKS = ROOT / "src" / "plasma_assist" / "requirements"
LOCKED = "--require-hashes --only-binary :all: -r"
PACKAGE = "--no-deps --no-index --no-build-isolation"
UNITS = ("plasma-assist.service", "plasma-assist-update.service", "plasma-assist-update.timer")


class Home:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.home = tmp_path / "home"
        self.stubs = tmp_path / "stubs"
        self.basic = tmp_path / "basic"
        self.log = tmp_path / "calls.log"
        for folder in (self.home, self.stubs, self.basic):
            folder.mkdir()
        for tool in STUBBED:
            self.stub(tool)
        for tool in BASIC:
            found = shutil.which(tool)
            if found:
                (self.basic / tool).symlink_to(found)
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{self.stubs}:{self.basic}",
            "STUB_LOG": str(self.log),
            "STUB_REAL_PYTHON": sys.executable,
            "TMPDIR": str(tmp_path),
        }
        self.data = self.home / ".local" / "share" / "plasma-assist"
        self.config = self.home / ".config" / "plasma-assist"
        self.units = self.home / ".config" / "systemd" / "user"
        self.launcher = self.home / ".local" / "bin" / "plasma-assist"
        self.dbus = self.home / ".local" / "share" / "dbus-1" / "services" / "org.bigscreen.Assist.service"
        self.desktop = self.home / ".local" / "share" / "applications" / "plasma-assist.desktop"
        self.settings_desktop = self.desktop.with_name("plasma-assist-settings.desktop")

    def stub(self, tool: str) -> None:
        path = self.stubs / tool
        shutil.copy(STUB, path)
        path.chmod(0o755)

    def overlay(self, name: str = "overlay.tar.gz", settings: bool = False) -> Path:
        """An overlay tarball as the release builds it: bin/plasma-assist-overlay and BUILD-INFO
        (and bin/plasma-assist-settings, the settings window, since it has one)."""
        tree = self.tmp / "overlay-tree"
        (tree / "bin").mkdir(parents=True, exist_ok=True)
        for program in (
            ("plasma-assist-overlay", "plasma-assist-settings") if settings else ("plasma-assist-overlay",)
        ):
            shutil.copy(STUB, tree / "bin" / program)
            (tree / "bin" / program).chmod(0o755)
        (tree / "BUILD-INFO").write_text(f"version {VERSION}\n")
        archive = self.tmp / name
        with tarfile.open(archive, "w:gz") as tar:
            for item in ("bin", "BUILD-INFO"):
                tar.add(tree / item, arcname=f"./{item}")
        return archive

    def run(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["sh", str(ROOT / script), *args],
            env={**self.env, **env},
            capture_output=True,
            text=True,
            check=False,
        )

    def install(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        result = self.run("packaging/install.sh", "--overlay", str(self.overlay()), *args, **env)
        assert result.returncode == 0, result.stdout + result.stderr
        return result

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def release(self, version: str = VERSION) -> Path:
        return self.data / "releases" / version


@pytest.fixture
def home(tmp_path):
    return Home(tmp_path)


def tree(folder: Path) -> set[str]:
    return {str(path.relative_to(folder)) for path in folder.rglob("*") if "packaging/" not in str(path)}


def test_fresh_install_lays_out_the_tree_and_enables_the_timer(home):
    result = home.install()
    release = home.release()
    assert os.readlink(home.data / "current") == str(release)
    assert tree(home.data) == {
        "current",
        "requirements.json",
        "releases",
        f"releases/{VERSION}",
        f"releases/{VERSION}/BUILD-INFO",
        f"releases/{VERSION}/bin",
        f"releases/{VERSION}/bin/plasma-assist-overlay",
        f"releases/{VERSION}/venv",
        f"releases/{VERSION}/venv/bin",
        f"releases/{VERSION}/venv/bin/pip",
        f"releases/{VERSION}/venv/bin/python",
        f"releases/{VERSION}/venv/bin/python3",
        f"releases/{VERSION}/venv/bin/plasma-assist",
        f"releases/{VERSION}/share",
        f"releases/{VERSION}/share/plasma-assist",
        f"releases/{VERSION}/share/plasma-assist/get.sh",
        f"releases/{VERSION}/share/plasma-assist/packaging",
    }
    assert (release / "share/plasma-assist/get.sh").read_text() == (ROOT / "get.sh").read_text()
    assert (release / "share/plasma-assist/packaging/activate.sh").is_file()
    for unit in UNITS:
        assert (home.units / unit).read_text() == (ROOT / "packaging/systemd" / unit).read_text()
    assert home.dbus.read_text() == (ROOT / "packaging/dbus/org.bigscreen.Assist.service").read_text()
    assert f"Exec={home.launcher} open-url %u" in home.desktop.read_text()
    assert home.launcher.read_text() == f'#!/bin/sh\nexec "{home.data}/current/venv/bin/plasma-assist" "$@"\n'
    assert os.access(home.launcher, os.X_OK)
    calls = home.calls()
    assert "plasma-assist-overlay --self-test" in calls
    assert calls.index("systemctl --user daemon-reload") < calls.index(
        "systemctl --user enable --now plasma-assist-update.timer"
    )
    assert calls[-2:] == [
        "systemctl --user enable plasma-assist.service",
        "systemctl --user restart plasma-assist.service",
    ]
    assert f"update-desktop-database {home.desktop.parent}" in calls
    assert "xdg-mime default plasma-assist.desktop x-scheme-handler/plasma-assist" in calls
    assert "systemctl --user disable --now plasma-assist-update.timer" in result.stdout
    assert "plasma-assist setup" in result.stdout
    assert not any("cmake" in call or "sudo" in call for call in calls)


def test_the_venv_comes_from_uv_when_there_is_one(home):
    home.install()
    venv = home.release() / "venv"
    calls = home.calls()
    assert f"uv venv --quiet --python python3 {home.release()}.new/venv" in calls
    install = f"uv pip install --quiet --python {home.release()}.new/venv/bin/python"
    assert [call for call in calls if call.startswith("uv pip")] == [
        f"{install} {LOCKED} {LOCKS}/tv.txt",
        f"{install} {LOCKED} {LOCKS}/build.txt",
        f"{install} {PACKAGE} {ROOT}",
        f"{install} {LOCKED} {LOCKS}/wakeword.txt",
    ]
    assert not any(call.startswith("python3 -m venv") for call in calls)
    assert venv.is_dir()


def test_uv_in_the_home_is_found_too(home):
    (home.stubs / "uv").unlink()
    (home.home / ".local" / "bin").mkdir(parents=True)
    shutil.copy(STUB, home.home / ".local" / "bin" / "uv")
    home.install()
    assert any(call.startswith("uv venv") for call in home.calls())


def test_without_uv_the_venv_comes_from_python(home):
    (home.stubs / "uv").unlink()
    home.install()
    calls = home.calls()
    assert f"python3 -m venv {home.release()}.new/venv" in calls
    assert [call for call in calls if call.startswith("pip")] == [
        f"pip install --quiet {LOCKED} {LOCKS}/tv.txt",
        f"pip install --quiet {LOCKED} {LOCKS}/build.txt",
        f"pip install --quiet {PACKAGE} {ROOT}",
        f"pip install --quiet {LOCKED} {LOCKS}/wakeword.txt",
    ]


def test_a_wheel_names_the_version_and_is_what_gets_installed(home, tmp_path):
    wheel = tmp_path / "plasma_assist-2.3.4-py3-none-any.whl"
    wheel.write_text("wheel")
    home.install("--wheel", str(wheel))
    assert os.readlink(home.data / "current") == str(home.release("2.3.4"))
    assert any(call.endswith(f" {PACKAGE} {wheel}") for call in home.calls())
    # A wheel is built already: no build backend on a television.
    assert not any(call.endswith("/build.txt") for call in home.calls())


def test_no_auto_update_leaves_the_timer_off(home):
    result = home.install("--no-auto-update")
    calls = home.calls()
    assert "systemctl --user disable --now plasma-assist-update.timer" in calls
    assert "systemctl --user enable --now plasma-assist-update.timer" not in calls
    assert "systemctl --user restart plasma-assist.service" in calls
    assert "by itself" not in result.stdout


def test_no_start_starts_nothing(home):
    result = home.install("--no-start")
    assert not any("enable" in call or "restart" in call for call in home.calls())
    assert "systemctl --user enable --now plasma-assist" in result.stdout


def test_stage_only_changes_neither_current_nor_units(home, tmp_path):
    home.install()
    units = {unit: (home.units / unit).read_text() for unit in UNITS}
    (home.units / UNITS[0]).write_text("edited by the test\n")
    home.log.unlink()
    wheel = tmp_path / "plasma_assist-0.2.0-py3-none-any.whl"
    wheel.write_text("wheel")
    result = home.install("--wheel", str(wheel), "--stage-only")
    assert os.readlink(home.data / "current") == str(home.release())
    assert (home.release("0.2.0") / "venv").is_dir()
    assert "nothing was switched" in result.stdout
    assert (home.units / UNITS[0]).read_text() == "edited by the test\n"
    assert {unit: (home.units / unit).read_text() for unit in UNITS[1:]} == {u: units[u] for u in UNITS[1:]}
    assert not any(call.startswith("systemctl") for call in home.calls())


def test_extras_carry_over(home):
    home.config.mkdir(parents=True)
    (home.config / "extras").write_text("partials\nwakeword\nNot An Extra\ntv\nbuild\nunknown\n")
    home.install()
    locks = [call.rsplit("/", 1)[1] for call in home.calls() if f" {LOCKED} " in call]
    assert locks == ["tv.txt", "build.txt", "wakeword.txt", "partials.txt"]
    assert "python -I -m plasma_assist.loads wakeword partials" in home.calls()


IN_USE = {
    "nothing": (None, []),
    "wake word off": ('{"wake_word_enabled": false}', []),
    "wake word in Home Assistant": ('{"wake_word_enabled": true, "wake_word_mode": "home_assistant"}', []),
    "unreadable settings": ("{", []),
    "odd settings": ("[]", []),
    "wake word": ('{"wake_word_enabled": true}', ["wakeword"]),
    "wake word here": ('{"wake_word_enabled": true, "wake_word_mode": "local"}', ["wakeword"]),
}


@pytest.mark.parametrize("settings", IN_USE)
def test_a_part_that_could_not_be_fetched_stops_the_install_only_when_it_is_in_use(home, settings):
    text, used = IN_USE[settings]
    home.config.mkdir(parents=True)
    if text is not None:
        (home.config / "settings.json").write_text(text)
    result = home.run("packaging/install.sh", "--overlay", str(home.overlay()), STUB_EXTRAS_FAIL="1")
    if used:
        assert result.returncode == 1
        assert "wakeword, which is in use, could not be installed; nothing was switched" in result.stderr
        assert list((home.data / "releases").iterdir()) == [] and not (home.data / "current").exists()
        assert not (home.data / "state").exists()  # the next night it is tried again
        return
    assert result.returncode == 0, result.stderr
    assert "the optional part wakeword could not be installed; the button still works" in result.stderr
    assert "run the installer again" in result.stderr
    assert os.readlink(home.data / "current") == str(home.release())
    assert not (home.release() / "unavailable").exists() and not (home.release() / "said").exists()


def test_captions_that_were_set_up_stop_the_update_when_they_cannot_be_fetched(home):
    home.config.mkdir(parents=True)
    (home.config / "extras").write_text("partials\n")
    result = home.run("packaging/install.sh", "--stage-only", STUB_PIP_FAIL="partials.txt")
    assert result.returncode == 1
    assert "partials, which is in use, could not be installed" in result.stderr
    assert list((home.data / "releases").iterdir()) == []


@pytest.mark.parametrize("tool", ["uv", "pip"])
def test_a_part_without_a_build_for_this_computer_stops_nothing(home, tool):
    if tool == "pip":
        (home.stubs / "uv").unlink()
    home.config.mkdir(parents=True)
    (home.config / "settings.json").write_text('{"wake_word_enabled": true}')
    lacking = {"STUB_NO_BUILD": "wakeword.txt", "STUB_NOT_LOADING": "wakeword"}
    result = home.install(**lacking)
    assert "The optional part wakeword has no build for this computer" in result.stderr
    assert (home.release() / "unavailable").read_text() == "wakeword\n"
    # Known: installing the same release again would change nothing.
    home.log.unlink()
    assert "already installed" in home.install(**lacking).stdout
    assert not any(" install " in call for call in home.calls())


@pytest.mark.parametrize("tool", ["uv", "pip"])
def test_without_the_network_nothing_is_taken_for_a_missing_build(home, tool):
    """pip's words are the same for both."""
    if tool == "pip":
        (home.stubs / "uv").unlink()
    home.config.mkdir(parents=True)
    (home.config / "settings.json").write_text('{"wake_word_enabled": true}')
    for lock in ("tv.txt", "wakeword.txt"):
        result = home.run("packaging/install.sh", "--stage-only", STUB_NO_BUILD=lock, STUB_OFFLINE="1")
        assert result.returncode == 1 and "no build" not in result.stderr
        assert not (home.data / "state").exists()


def test_a_part_that_installs_and_does_not_load_is_left_out_with_the_reason(home):
    home.config.mkdir(parents=True)
    (home.config / "settings.json").write_text('{"wake_word_enabled": true}')
    result = home.install(STUB_NOT_LOADING="wakeword")
    assert "wakeword is not available here" in result.stdout
    assert (home.release() / "unavailable").read_text() == "wakeword\n"


def test_running_it_again_repairs_a_missing_part(home):
    home.install(STUB_EXTRAS_FAIL="1")
    home.log.unlink()
    result = home.install(STUB_NOT_LOADING="wakeword")
    assert f"The installed {VERSION} lacks an optional part; installing it again." in result.stdout
    assert any(call.endswith("/wakeword.txt") for call in home.calls())
    assert "already installed" in home.install().stdout


@pytest.mark.parametrize("tool", ["uv", "pip"])
def test_a_computer_without_a_build_of_the_libraries_is_told_once(home, tmp_path, tool):
    if tool == "pip":
        (home.stubs / "uv").unlink()
    home.install()
    wheel = tmp_path / "plasma_assist-0.2.0-py3-none-any.whl"
    wheel.write_text("wheel")
    argv = ("packaging/install.sh", "--wheel", str(wheel))
    result = home.run(*argv, "--stage-only", STUB_NO_BUILD="tv.txt")
    assert result.returncode == 3
    assert "0.2.0 has no build for this computer" in result.stderr
    assert "needs a 64-bit Intel or AMD, ARM or RISC-V system" in result.stderr
    assert os.readlink(home.data / "current") == str(home.release())
    assert [path.name for path in (home.data / "releases").iterdir()] == [VERSION]
    # The nightly update, also an earlier release's, leaves it out from now on.
    bad = home.data / "state" / "bad-versions"
    assert bad.read_text() == "v0.2.0 no-build\n"
    # A person who runs it by hand is told, and nothing is noted.
    assert home.run(*argv, STUB_NO_BUILD="tv.txt").returncode == 3
    assert bad.read_text() == "v0.2.0 no-build\n"


def test_a_release_this_python_cannot_load_is_not_switched_to(home, tmp_path):
    home.install()
    home.log.unlink()
    wheel = tmp_path / "plasma_assist-0.2.0-py3-none-any.whl"
    wheel.write_text("wheel")
    result = home.run("packaging/install.sh", "--wheel", str(wheel), STUB_LOADS_EXIT="1")
    assert result.returncode == 1
    assert "0.2.0 does not load on this Python; nothing was switched" in result.stderr
    assert os.readlink(home.data / "current") == str(home.release())
    assert [path.name for path in (home.data / "releases").iterdir()] == [VERSION]
    assert not any(call.startswith("systemctl") for call in home.calls())


def test_an_installed_release_that_no_longer_loads_is_installed_again(home):
    """After a system update that brought another Python. `loads` fails for the installed one only."""
    home.install()
    python = home.release() / "venv" / "bin" / "python"
    python.write_text("#!/bin/sh\nexit 1\n")
    # As long as the new one cannot be made, the old one stays as it is.
    assert home.run("packaging/install.sh", STUB_PIP_FAIL="1").returncode == 1
    assert python.read_text() == "#!/bin/sh\nexit 1\n"
    result = home.install()
    assert f"The installed {VERSION} does not load on this Python" in result.stdout
    assert "already installed" not in result.stdout
    assert "interpreter" in python.read_text()
    assert os.readlink(home.data / "current") == str(home.release())
    assert [path.name for path in (home.data / "releases").iterdir()] == [VERSION]
    assert "already installed" in home.install().stdout


@pytest.mark.parametrize("fails", ["1", "tv.txt", f"/{ROOT.name}"])
def test_when_the_package_fails_nothing_is_installed(home, fails):
    result = home.run("packaging/install.sh", STUB_PIP_FAIL=fails)
    assert result.returncode == 1
    assert "could not be installed" in result.stderr
    assert list((home.data / "releases").iterdir()) == []
    assert not (home.data / "current").exists()


def test_an_old_python_is_refused(home):
    result = home.run("packaging/install.sh", STUB_PYTHON_EXIT="1")
    assert result.returncode == 1
    assert "3.12" in result.stderr
    assert not home.data.exists()


def test_without_python_nothing_happens(home):
    (home.stubs / "python3").unlink()
    result = home.run("packaging/install.sh")
    assert result.returncode == 1 and "needs python3" in result.stderr


def test_an_overlay_that_does_not_say_what_it_was_built_with(home, tmp_path):
    """Its files were compared, and it starts."""
    archive = tmp_path / "plain.tar.gz"
    home.overlay()
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(home.tmp / "overlay-tree/bin", arcname="./bin")
    result = home.run("packaging/install.sh", "--overlay", str(archive))
    assert result.returncode == 0, result.stdout + result.stderr
    assert (home.release() / "bin/plasma-assist-overlay").is_file()


def test_a_failed_self_test_builds_the_overlay(home):
    result = home.install(STUB_SELF_TEST_EXIT="1")
    calls = home.calls()
    configure = next(call for call in calls if call.startswith("cmake -S"))
    assert configure.startswith(f"cmake -S {ROOT}/overlay -B ")
    assert "-DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DASSIST_NEEDS_SHADER=ON" in configure
    assert configure.endswith(" -DASSIST_VERSION=0.1.0")
    # Beside the release: what does not start never gets into it.
    [installed] = [call for call in calls if call.startswith("cmake --install ")]
    assert f" --prefix {home.data}/install." in installed
    assert f"cmake --build {installed.split()[2]} -j 8" in calls  # a person waits: all processors
    assert "built-overlay --self-test" in calls
    assert "Built the overlay for this computer" in result.stdout
    assert "built-overlay" in (home.release() / "bin" / "plasma-assist-overlay").read_text()
    assert not list(home.data.glob("install.*"))


def test_without_an_overlay_tarball_it_is_built(home):
    result = home.run("packaging/install.sh")
    assert result.returncode == 0
    assert "no overlay in this install" in result.stdout
    assert (home.release() / "bin" / "plasma-assist-overlay").is_file()


def test_a_failed_self_test_and_no_cmake_installs_voice_only(home):
    (home.stubs / "cmake").unlink()
    result = home.install(STUB_SELF_TEST_EXIT="1")
    assert not (home.release() / "bin").exists()
    assert (
        "The overlay could not be installed (the release's overlay does not start here, and " in result.stdout
    )
    assert "The assistant works by voice without visuals." in result.stdout
    assert "systemctl --user restart plasma-assist.service" in home.calls()


@pytest.mark.parametrize("tool", ["cmake", "c++", "make"])
def test_running_it_again_with_the_tools_there_restores_the_overlay(home, tool):
    """As `bigscreen-suite doctor` advises for a television that lost it."""
    (home.stubs / tool).unlink()
    result = home.install(STUB_SELF_TEST_EXIT="1")
    assert (
        "as root: dnf install cmake gcc-c++ make" in result.stdout
        and "run this installer again" in result.stdout
    )
    assert not (home.release() / "bin").exists()
    home.stub(tool)
    home.log.unlink()
    result = home.install(STUB_SELF_TEST_EXIT="1")
    assert "Its overlay is missing or does not run here; installing that again." in result.stdout
    assert "built-overlay" in (home.release() / "bin/plasma-assist-overlay").read_text()
    about = home.release() / "share/plasma-assist"
    assert (about / "BUILT_HERE").is_file() and not (about / "NO_OVERLAY").exists()
    # The rest of the release stays as it is, and the service is started with the overlay.
    assert not any(call.startswith("uv") for call in home.calls())
    assert home.calls()[-1] == "systemctl --user restart plasma-assist.service"


def test_running_it_again_brings_the_releases_own_overlay_and_settings_window(home):
    home.install()
    shutil.rmtree(home.release() / "bin")
    result = home.run("packaging/install.sh", "--overlay", str(home.overlay(settings=True)))
    assert result.returncode == 0, result.stderr
    assert (home.release() / "bin/plasma-assist-settings").is_file() and home.settings_desktop.is_file()
    assert not any(call.startswith("cmake") for call in home.calls())


def test_a_new_environment_keeps_the_overlay_that_was_built_here(home):
    """A system update replaced Python, and the tools are gone: the overlay still runs."""
    home.install(STUB_SELF_TEST_EXIT="1")
    (home.stubs / "cmake").unlink()
    (home.release() / "venv/bin/python").write_text("#!/bin/sh\nexit 1\n")
    result = home.install(STUB_SELF_TEST_EXIT="1")
    assert "does not load on this Python; installing it again" in result.stdout
    assert "built-overlay" in (home.release() / "bin/plasma-assist-overlay").read_text()
    assert (home.release() / "share/plasma-assist/BUILT_HERE").is_file()


@pytest.mark.parametrize("tools", [True, False])
def test_a_release_without_an_overlay_never_replaces_one_that_has_it(home, tmp_path, tools):
    home.install(STUB_SELF_TEST_EXIT="1")  # built here: it starts
    if not tools:
        (home.stubs / "cmake").unlink()
    wheel = tmp_path / "plasma_assist-0.2.0-py3-none-any.whl"
    wheel.write_text("wheel")
    home.log.unlink()
    argv = ("packaging/install.sh", "--wheel", str(wheel), "--overlay", str(home.overlay()))
    result = home.run(*argv, STUB_SELF_TEST_EXIT="1", STUB_BUILD_EXIT="1")
    assert result.returncode == 4
    assert "0.2.0 cannot be installed: the release's overlay does not start here, and " in result.stderr
    assert "so 0.1.0 stays; nothing was switched" in result.stderr and "dnf install cmake" in result.stderr
    assert os.readlink(home.data / "current") == str(home.release())
    assert [path.name for path in (home.data / "releases").iterdir()] == [VERSION]
    assert not any(call.startswith("systemctl") for call in home.calls())
    # A television whose overlay does not run any more loses nothing.
    (home.release() / "bin/plasma-assist-overlay").write_text("#!/bin/sh\nexit 1\n")
    result = home.run(*argv, STUB_SELF_TEST_EXIT="1", STUB_BUILD_EXIT="1")
    assert result.returncode == 0, result.stderr
    assert "works by voice without visuals" in result.stdout
    assert os.readlink(home.data / "current") == str(home.release("0.2.0"))


def test_a_release_whose_settings_window_does_not_start_never_replaces_one_whose_does(home, tmp_path):
    assert home.run("packaging/install.sh", "--overlay", str(home.overlay(settings=True))).returncode == 0
    (home.release() / "bin/plasma-assist-settings").write_text("#!/bin/sh\nexit 0\n")
    wheel = tmp_path / "plasma_assist-0.2.0-py3-none-any.whl"
    wheel.write_text("wheel")
    report = tmp_path / "report"
    result = home.run(
        "packaging/install.sh", "--wheel", str(wheel), "--overlay", str(home.overlay(settings=True)),
        "--stage-only", STUB_SETTINGS_SELF_TEST_EXIT="1", PLASMA_ASSIST_REPORT=str(report),
    )  # fmt: skip
    assert result.returncode == 4
    assert report.read_text().startswith("its settings window does not start here")
    assert [path.name for path in (home.data / "releases").iterdir()] == [VERSION]


@pytest.mark.parametrize("state", ["disabled", "masked"])
def test_a_switched_off_update_timer_stays_off(home, state):
    home.install()
    home.log.unlink()
    result = home.install(STUB_TIMER=state)
    assert not any("timer" in call and "is-enabled" not in call for call in home.calls())
    assert "switched off and stays off" in result.stdout
    assert "systemctl --user enable --now plasma-assist-update.timer" in result.stdout
    assert home.calls()[-1] == "systemctl --user restart plasma-assist.service"


def test_what_to_install_is_worded_for_the_system_that_is_here(home):
    (home.stubs / "cmake").unlink()
    (home.stubs / "dnf").unlink()
    for tool, words in {
        "": "install these with your system's package manager, or build them from source:\n    CMake:\n",
        "nix": "nix profile install nixpkgs#cmake nixpkgs#gcc",
        "emerge": "as root: emerge --ask dev-build/cmake",
        "xbps-install": "as root: xbps-install -S cmake",
        "pacman": "as root: pacman -S --needed cmake gcc",
        "apt": "as root: apt install cmake g++ make qt6-base-dev",
        "apk": "as root: apk add cmake g++",
        "zypper": "as root: zypper install cmake gcc-c++",
        "transactional-update": "as root: transactional-update pkg install cmake",
        "ostree": "add these packages to your image definition, rebuild the image and switch to it: cmake",
        "rpm-ostree": "as root: rpm-ostree install cmake",
        "nixos-rebuild": "then run nixos-rebuild switch: cmake",
    }.items():
        if tool == "ostree":
            (home.tmp / "run").mkdir()
            (home.tmp / "run/ostree-booted").touch()
        elif tool:
            home.stub(tool)
        assert f"{words}" in home.install(STUB_SELF_TEST_EXIT="1", PLASMA_ASSIST_ROOT=str(home.tmp)).stdout


@pytest.mark.parametrize(
    ("tool", "package"),
    {
        "apt": "qt6-shadertools-dev",
        "dnf": "qt6-qtshadertools-devel",
        "zypper": "qt6-shadertools-devel",
        "apk": "qt6-qtshadertools-dev",
        "pacman": "qt6-shadertools",
        "xbps-install": "qt6-shadertools-devel",
        "emerge": "dev-qt/qtshadertools",
        "nix": "nixpkgs#kdePackages.qtshadertools",
    }.items(),
)
def test_what_to_install_has_what_the_edge_glow_is_drawn_with(home, tool, package):
    """Else an overlay that is built here looks simpler than the release's."""
    (home.stubs / "cmake").unlink()
    (home.stubs / "dnf").unlink()
    home.stub(tool)
    said = home.install(STUB_SELF_TEST_EXIT="1").stdout
    assert f" {package} " in next(line for line in said.splitlines() if "layer" in line)


def test_a_missing_development_package_is_found_out_before_anything_is_fetched(home):
    result = home.install(STUB_SELF_TEST_EXIT="1", STUB_CMAKE_EXIT="1")
    assert "development packages of Qt, its shader tools and LayerShellQt installed?" in result.stdout
    assert "as root: dnf install cmake" in result.stdout
    calls = [call.split()[0] for call in home.calls()]
    assert calls.index("cmake") < calls.index("uv")


def test_a_failed_build_installs_voice_only(home):
    result = home.install(STUB_SELF_TEST_EXIT="1", STUB_CMAKE_EXIT="1")
    assert not (home.release() / "bin").exists()
    assert "works by voice without visuals" in result.stdout
    assert not any(call.startswith("cmake --build") for call in home.calls())


def test_the_scripts_name_the_release_not_the_staging_folder(home):
    home.install()
    release = home.release()
    for name in ("plasma-assist", "pip", "python"):
        assert f"# interpreter: {release}/venv/bin/python\n" in (release / "venv/bin" / name).read_text()
    assert ".new" not in "".join(
        path.read_text() for path in (release / "venv/bin").iterdir() if not path.is_symlink()
    )
    assert os.readlink(release / "venv/bin/python3") == "/nonexistent/python3"


def test_a_new_configuration_folder_is_private(home):
    home.install()
    assert home.config.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("contents", [(), ("settings.json",)])
def test_an_open_configuration_folder_without_credentials_is_made_private(home, contents):
    home.config.mkdir(parents=True)
    home.config.chmod(0o775)
    for name in contents:
        (home.config / name).write_text("{}")
    home.install()
    assert home.config.stat().st_mode & 0o777 == 0o700


def test_an_open_configuration_folder_with_credentials_is_left_for_the_service_to_refuse(home):
    home.config.mkdir(parents=True)
    home.config.chmod(0o755)
    (home.config / "credentials.json").write_text("{}")
    (home.config / "credentials.json").chmod(0o644)
    result = home.install()
    assert home.config.stat().st_mode & 0o777 == 0o755
    assert (home.config / "credentials.json").stat().st_mode & 0o777 == 0o644
    assert "can be read by other users" in result.stderr


def test_running_it_again_reports_already_installed_and_keeps_the_settings(home):
    home.install()
    home.config.mkdir(parents=True, exist_ok=True)
    (home.config / "settings.json").write_text('{"wake_word": "local"}')
    (home.config / "credentials.json").write_text('{"token": "secret"}')
    (home.config / "credentials.json").chmod(0o600)
    home.log.unlink()
    result = home.install()
    assert "already installed" in result.stdout
    assert not any(call.startswith("uv") for call in home.calls())
    assert "systemctl --user restart plasma-assist.service" in home.calls()
    assert (home.config / "settings.json").read_text() == '{"wake_word": "local"}'
    assert (home.config / "credentials.json").read_text() == '{"token": "secret"}'
    assert (home.config / "credentials.json").stat().st_mode & 0o777 == 0o600


def test_a_release_that_is_not_current_is_replaced(home, tmp_path):
    wheel = tmp_path / "plasma_assist-0.2.0-py3-none-any.whl"
    wheel.write_text("wheel")
    home.install("--wheel", str(wheel), "--stage-only")
    (home.release("0.2.0") / "leftover").write_text("old")
    home.install("--wheel", str(wheel))
    assert not (home.release("0.2.0") / "leftover").exists()
    assert os.readlink(home.data / "current") == str(home.release("0.2.0"))


def test_activation_keeps_the_previous_release_and_removes_older_ones(home, tmp_path):
    for version in ("0.2.0", "0.3.0", "0.4.0"):
        wheel = tmp_path / f"plasma_assist-{version}-py3-none-any.whl"
        wheel.write_text("wheel")
        home.install("--wheel", str(wheel))
    (home.data / "releases" / "0.5.0.new").mkdir()
    assert sorted(path.name for path in (home.data / "releases").iterdir()) == ["0.3.0", "0.4.0", "0.5.0.new"]
    result = home.run("packaging/activate.sh", str(home.release("0.3.0")))
    assert result.returncode == 0, result.stderr
    assert "0.3.0 is the active release" in result.stdout
    assert os.readlink(home.data / "current") == str(home.release("0.3.0"))
    assert sorted(path.name for path in (home.data / "releases").iterdir()) == ["0.3.0", "0.4.0", "0.5.0.new"]
    assert not (home.data / "current.new").exists()
    # Made active again: the one to go back to stays.
    assert home.run("packaging/activate.sh", str(home.release("0.3.0"))).returncode == 0
    assert sorted(path.name for path in (home.data / "releases").iterdir()) == ["0.3.0", "0.4.0", "0.5.0.new"]


def test_what_a_release_needs_is_told_to_the_suite_and_goes_with_it(home, tmp_path):
    home.install()
    told = home.data / "requirements.json"
    assert told.read_text() == (ROOT / "packaging/requirements.json").read_text()
    # A release from before it, as one is gone back to: it has none, so there is none.
    earlier = home.data / "releases" / "0.0.9"
    shutil.copytree(home.release(), earlier, symlinks=True)
    (earlier / "share/plasma-assist/packaging/requirements.json").unlink()
    assert home.run("packaging/activate.sh", str(earlier)).returncode == 0
    assert not told.exists()


def test_activation_refuses_what_is_not_a_release(home, tmp_path):
    assert home.run("packaging/activate.sh").returncode == 2
    result = home.run("packaging/activate.sh", str(tmp_path / "missing"))
    assert result.returncode == 1 and "No release" in result.stderr
    result = home.run("packaging/activate.sh", str(tmp_path))
    assert result.returncode == 1 and "Not an installed release" in result.stderr
    assert not home.data.exists()


def test_another_data_folder_is_written_into_the_units(home, tmp_path):
    data_home = tmp_path / "data-home"
    home.install(XDG_DATA_HOME=str(data_home))
    unit = (home.units / "plasma-assist.service").read_text()
    assert f"ExecStart={data_home}/plasma-assist/current/venv/bin/plasma-assist-voice" in unit
    assert "%h/.local/share" not in unit
    assert (data_home / "dbus-1" / "services" / "org.bigscreen.Assist.service").is_file()
    assert os.readlink(data_home / "plasma-assist" / "current") == str(
        data_home / "plasma-assist/releases/0.1.0"
    )


def test_activation_refuses_a_data_folder_it_cannot_write_into_units(home, tmp_path):
    home.install()
    result = home.run("packaging/activate.sh", str(home.release()), XDG_DATA_HOME=str(tmp_path / "a|b"))
    assert result.returncode == 1 and "Cannot install under" in result.stderr


def test_without_the_desktop_tools_activation_still_works(home):
    (home.stubs / "update-desktop-database").unlink()
    (home.stubs / "xdg-mime").unlink()
    home.install()
    assert home.desktop.is_file()


@pytest.mark.parametrize("args", [["--wheel"], ["--overlay"], ["--fly"]])
def test_bad_options(home, args):
    assert home.run("packaging/install.sh", *args).returncode == 2
    assert not home.calls()


def test_help(home):
    result = home.run("packaging/install.sh", "--help")
    assert result.returncode == 0 and "--no-auto-update" in result.stdout
    assert not home.calls()


def test_uninstall_removes_everything_but_the_settings(home):
    home.install()
    (home.config / "settings.json").parent.mkdir(parents=True, exist_ok=True)
    (home.config / "settings.json").write_text("{}")
    state = home.home / ".local" / "state" / "plasma-assist"
    state.mkdir(parents=True)
    (state / "ducked.json").write_text("[]")
    home.log.unlink()
    result = home.run("packaging/install.sh", "--uninstall")
    assert result.returncode == 0, result.stderr
    assert not home.data.exists()
    assert not state.exists()
    for path in (home.launcher, home.dbus, home.desktop, *(home.units / unit for unit in UNITS)):
        assert not path.exists(), path
    assert (home.config / "settings.json").read_text() == "{}"
    assert f"kept in {home.config}" in result.stdout
    calls = home.calls()
    assert calls[:2] == [
        "systemctl --user disable --now plasma-assist-update.timer",
        "systemctl --user disable --now plasma-assist.service",
    ]
    assert "systemctl --user daemon-reload" in calls


@pytest.mark.parametrize("unit", ["plasma-assist-update.timer", "plasma-assist.service"])
def test_uninstall_keeps_installed_files_when_stopping_a_unit_fails(home, unit):
    home.install()
    systemctl = home.stubs / "systemctl"
    original = systemctl.read_text()
    systemctl.write_text('#!/bin/sh\ncase "$*" in *"' + unit + '"*) exit 1 ;; esac\nexit 0\n')
    result = home.run("packaging/uninstall.sh")
    assert result.returncode != 0
    assert unit in result.stderr
    assert home.data.is_dir() and home.launcher.is_file() and home.dbus.is_file()
    assert all((home.units / name).is_file() for name in UNITS)
    systemctl.write_text(original)
    assert home.run("packaging/uninstall.sh").returncode == 0
    assert not home.data.exists() and not home.launcher.exists()


def test_the_settings_window_gets_a_launcher_entry(home):
    result = home.run("packaging/install.sh", "--overlay", str(home.overlay(settings=True)))
    assert result.returncode == 0, result.stderr
    assert "plasma-assist-settings --self-test" in home.calls()
    entry = home.settings_desktop.read_text().splitlines()
    assert {"Name=Assist Settings", f"Exec={home.launcher} settings", "Categories=Settings;"} <= set(entry)
    assert any(line.startswith("Icon=") for line in entry)
    home.log.unlink()
    assert home.run("packaging/uninstall.sh").returncode == 0
    assert not home.settings_desktop.exists()


def test_a_settings_window_that_does_not_run_is_left_out(home):
    result = home.run(
        "packaging/install.sh",
        "--overlay",
        str(home.overlay(settings=True)),
        STUB_SETTINGS_SELF_TEST_EXIT="1",
    )
    assert result.returncode == 0, result.stderr
    assert "The settings window does not run here" in result.stdout
    assert (home.release() / "bin" / "plasma-assist-overlay").is_file()
    assert not (home.release() / "bin" / "plasma-assist-settings").exists()
    assert not home.settings_desktop.exists()


def test_a_release_without_the_settings_window_removes_its_entry(home):
    home.settings_desktop.parent.mkdir(parents=True, exist_ok=True)
    home.settings_desktop.write_text("old")
    home.install()
    assert not home.settings_desktop.exists()


def test_uninstall_of_nothing_says_so_quietly(home):
    result = home.run("packaging/uninstall.sh")
    assert result.returncode == 0
    assert "removed" in result.stdout and "kept" not in result.stdout


def test_scripts_never_call_sudo():
    for script in ("get.sh", "packaging/install.sh", "packaging/activate.sh", "packaging/uninstall.sh"):
        assert "sudo" not in (ROOT / script).read_text(), script


def test_units_use_current_and_never_a_version():
    service = (ROOT / "packaging/systemd/plasma-assist.service").read_text()
    for line in (
        "Type=dbus",
        "BusName=org.bigscreen.Assist",
        "ExecStart=%h/.local/share/plasma-assist/current/venv/bin/plasma-assist-voice",
        "Environment=PLASMA_ASSIST_OVERLAY=%h/.local/share/plasma-assist/current/bin/plasma-assist-overlay",
        "Environment=PLASMA_ASSIST_SETTINGS=%h/.local/share/plasma-assist/current/bin/plasma-assist-settings",
        "Restart=on-failure",
        "RestartPreventExitStatus=78",
        "NoNewPrivileges=true",
        "WantedBy=graphical-session.target plasma-workspace.target",
        # Stopped before PipeWire, so a turn's ducked volumes can be put back at shutdown.
        "After=pipewire.service wireplumber.service",
    ):
        assert line in service.splitlines(), line
    timer = (ROOT / "packaging/systemd/plasma-assist-update.timer").read_text().splitlines()
    assert {"OnCalendar=*-*-* 04:40:00", "RandomizedDelaySec=30min", "Persistent=true"} <= set(timer)
    # Every start of the session too: a release staged at night while the assistant was busy is
    # switched to then.
    assert "OnStartupSec=2min" in timer
    dbus = (ROOT / "packaging/dbus/org.bigscreen.Assist.service").read_text().splitlines()
    assert {"Name=org.bigscreen.Assist", "Exec=/bin/false", "SystemdService=plasma-assist.service"} <= set(
        dbus
    )


# get.sh: the one-line install


class Release:
    """A stand-in for GitHub: the stub curl serves a release made up in a folder."""

    def __init__(self, home: Home, tmp_path: Path, tag: str = "v9.9.9") -> None:
        self.home = home
        self.version = tag[1:]
        self.served = tmp_path / "served"
        self.served.mkdir()
        source = tmp_path / "source" / f"plasma-assist-{self.version}"
        (source / "packaging").mkdir(parents=True)
        (source / "packaging" / "install.sh").write_text(
            'echo "install.sh $*" >> "$STUB_LOG"\nexit "${STUB_INSTALL_EXIT:-0}"\n'
        )
        self.wheel = f"plasma_assist-{self.version}-py3-none-any.whl"
        self.overlay = f"plasma-assist-{self.version}-x86_64.tar.gz"
        self.source = f"plasma-assist-{self.version}-source.tar.gz"
        with tarfile.open(self.served / self.source, "w:gz") as archive:
            archive.add(source, arcname=source.name)
        (self.served / self.wheel).write_text("wheel")
        shutil.copy(home.overlay(), self.served / self.overlay)
        (self.served / "get.sh").write_text("not downloaded")
        self.sums()
        self.env = {"STUB_SERVED": str(self.served), "STUB_LATEST": tag}

    def sums(self, *names: str) -> None:
        names = names or ("get.sh", self.wheel, self.overlay, self.source)
        lines = [f"{hashlib.sha256((self.served / n).read_bytes()).hexdigest()}  {n}\n" for n in names]
        (self.served / "SHA256SUMS").write_text("".join(lines))

    def run(self, *args: str, script: str = "get.sh", **env: str) -> subprocess.CompletedProcess:
        return self.home.run(script, *args, **{**self.env, **env})

    def installs(self) -> list[str]:
        return [call for call in self.home.calls() if call.startswith("install.sh")]


def test_get_installs_the_latest_release(home, tmp_path):
    release = Release(home, tmp_path)
    result = release.run()
    assert result.returncode == 0, result.stderr
    [install] = release.installs()
    assert install.startswith("install.sh --wheel ")
    assert f"/{release.wheel} --overlay " in install and install.endswith(f"/{release.overlay}")
    calls = home.calls()
    base = "https://github.com/Plasma-Bigscreen-Suite/plasma-assist"
    assert f"curl -fsSL -o /dev/null -w %{{url_effective}} {base}/releases/latest" in calls
    for asset in ("SHA256SUMS", release.wheel, release.overlay, release.source):
        assert any(call.endswith(f"{base}/releases/download/v9.9.9/{asset}") for call in calls), asset
    assert not list(tmp_path.glob("plasma-assist.*"))


def test_get_downloads_no_programs_where_the_release_has_none(home, tmp_path):
    release = Release(home, tmp_path)
    assert release.run(STUB_MACHINE="aarch64").returncode == 0
    [install] = release.installs()
    assert install.endswith(f"/{release.wheel} --overlay ")
    assert not any(release.overlay in call for call in home.calls())


def test_get_uses_the_archive_the_suite_chose(home, tmp_path):
    release = Release(home, tmp_path)
    chosen = tmp_path / "chosen" / "plasma-assist-9.9.9-aarch64-glibc.tar.gz"
    chosen.parent.mkdir()
    chosen.write_bytes(b"chosen")
    # Checked again, against what the release says of a file of this name.
    result = release.run(BIGSCREEN_ARTIFACT=str(chosen))
    assert result.returncode == 1 and "do not cover all of the files" in result.stderr
    shutil.copy(chosen, release.served)
    release.sums(release.wheel, release.source, chosen.name)
    assert release.run(BIGSCREEN_ARTIFACT=str(chosen)).returncode == 0
    [install] = release.installs()
    assert install.endswith(f"/{chosen.name}")
    assert not any(chosen.name in call for call in home.calls() if call.startswith("curl"))
    chosen.write_bytes(b"changed")
    result = release.run(BIGSCREEN_ARTIFACT=str(chosen))
    assert result.returncode == 1 and "do not match" in result.stderr


@pytest.mark.parametrize("name", ["SHA256SUMS", "wheel", "source", "plasma-assist-9.9.8-x86_64.tar.gz"])
def test_get_takes_nothing_but_the_archive_from_the_suite(home, tmp_path, name):
    """Else its checksums could come from there too, and what is checked with them."""
    release = Release(home, tmp_path)
    mine = tmp_path / "mine" / {"wheel": release.wheel, "source": release.source}.get(name, name)
    mine.parent.mkdir()
    (release.served / release.wheel).write_text("tampered")
    release.sums()
    shutil.copy(release.served / "SHA256SUMS", mine)
    result = release.run(BIGSCREEN_ARTIFACT=str(mine))
    assert result.returncode == 1
    assert f"is not an overlay archive of release v9.9.9: {mine}" in result.stderr
    assert not release.installs() and not list(tmp_path.glob("plasma-assist.*"))
    # The checksums are always the release's.
    release.run(BIGSCREEN_ARTIFACT=str(release.served / release.overlay))
    assert any(call.endswith("/v9.9.9/SHA256SUMS") for call in home.calls())


def test_get_passes_its_options_on_and_takes_a_chosen_version(home, tmp_path):
    release = Release(home, tmp_path, tag="v1.2.3")
    result = release.run("--no-auto-update", STUB_LATEST="", PLASMA_ASSIST_VERSION="v1.2.3")
    assert result.returncode == 0, result.stderr
    [install] = release.installs()
    assert install.endswith(" --no-auto-update")
    assert not any("releases/latest" in call for call in home.calls())


def test_get_stops_on_a_checksum_mismatch_and_installs_nothing(home, tmp_path):
    release = Release(home, tmp_path)
    (release.served / release.wheel).write_text("tampered")
    result = release.run()
    assert result.returncode == 1
    assert "do not match" in result.stderr
    assert not release.installs()
    assert not home.data.exists()


def test_get_needs_all_three_files_in_the_checksums(home, tmp_path):
    release = Release(home, tmp_path)
    release.sums(release.wheel, release.source)
    result = release.run()
    assert result.returncode == 1 and "all of the files" in result.stderr
    assert not release.installs()


@pytest.mark.parametrize("missing", ["SHA256SUMS", "wheel", "overlay", "source"])
def test_get_stops_when_an_asset_is_missing(home, tmp_path, missing):
    release = Release(home, tmp_path)
    name = {
        "SHA256SUMS": "SHA256SUMS",
        "wheel": release.wheel,
        "overlay": release.overlay,
        "source": release.source,
    }
    (release.served / name[missing]).unlink()
    result = release.run()
    assert result.returncode == 1 and f"Cannot download {name[missing]}" in result.stderr
    assert not release.installs()


def test_get_stops_when_there_is_no_release(home, tmp_path):
    release = Release(home, tmp_path)
    result = release.run(STUB_LATEST="")
    assert result.returncode == 1 and "latest release" in result.stderr
    result = release.run(STUB_LATEST="", PLASMA_ASSIST_VERSION="v1;rm")
    assert result.returncode == 1 and "Not a release" in result.stderr
    assert not release.installs()


def test_get_reports_a_failed_install(home, tmp_path):
    release = Release(home, tmp_path)
    assert release.run(STUB_INSTALL_EXIT="1").returncode == 1


def test_get_needs_its_tools(home, tmp_path):
    release = Release(home, tmp_path)
    (home.stubs / "python3").unlink()
    result = release.run()
    assert result.returncode == 1 and "needs python3" in result.stderr


def test_get_checks_with_python_alone_and_runs_nothing_of_the_folder_it_is_in(home, tmp_path):
    """Read from standard input, as `curl ... | sh` does, in a folder (of downloads, say) with files
    named like the modules it uses."""
    release = Release(home, tmp_path)
    assert not (home.basic / "sha256sum").exists()
    planted = tmp_path / "planted"
    planted.mkdir()
    for module in ("hashlib", "os"):
        (planted / f"{module}.py").write_text(f"open({str(tmp_path / 'ran')!r}, 'w')\n")
    with (ROOT / "get.sh").open() as script:
        result = subprocess.run(
            ["sh"], stdin=script, cwd=planted, env={**home.env, **release.env},
            capture_output=True, text=True, check=False,
        )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert len(release.installs()) == 1
    assert not (tmp_path / "ran").exists()


def test_every_python_step_of_the_installers_is_isolated():
    for script in ("get.sh", "packaging/install.sh"):
        for line in (ROOT / script).read_text().splitlines():
            if "python3 -" in line and "-m venv" not in line:
                assert "python3 -I " in line, line


def test_get_refuses_an_address_that_is_not_the_repository(home, tmp_path):
    """The stand-in for GitHub answers only for the repository, so the tests above prove which
    address get.sh asks."""
    release = Release(home, tmp_path)
    stray = tmp_path / "stray.sh"
    stray.write_text((ROOT / "get.sh").read_text().replace("Plasma-Bigscreen-Suite/", "someone-else/"))
    result = subprocess.run(
        ["sh", str(stray)], env={**home.env, **release.env}, capture_output=True, text=True, check=False
    )
    assert result.returncode == 1 and "latest release" in result.stderr


def test_a_half_downloaded_get_sh_runs_nothing(home, tmp_path):
    release = Release(home, tmp_path)
    text = (ROOT / "get.sh").read_bytes()
    last = text.rindex(b'main "$@"')
    for offset in (0, 200, 600, len(text) // 2, last - 40, last - 1, last):
        partial = tmp_path / f"partial-{offset}.sh"
        partial.write_bytes(text[:offset])
        subprocess.run(
            ["sh", str(partial)], env={**home.env, **release.env}, capture_output=True, check=False
        )
        assert not home.calls(), offset
        assert not list(tmp_path.glob("plasma-assist.*")), offset
