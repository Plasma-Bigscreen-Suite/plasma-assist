"""A release's compiled programs that are not made for this system are never run: not by the installer,
not by the updater, not when going back to the release before, and not by the service.

The stand-in is a real compiled program of the computer the tests run on, which writes down every
start; the system it is installed on is made out to be another one (what fits.awk compares with). So it
would run if anything tried, as under an emulator or a compatibility layer. (Away from Linux, where
nothing can be compiled for it, it is a program of another computer, and only the decisions are seen.)"""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from plasma_assist import update
from plasma_assist.adapters import fits
from plasma_assist.adapters.overlay import OverlayProcess
from plasma_assist.adapters.window import SettingsProcess
from plasma_assist.update import UpdateError
from tests.component.test_install import ROOT, VERSION, Home
from tests.elf import ARM64, GLIBC, MUSL, X86, elf

LINUX = sys.platform == "linux"
HERE = {"x86_64": X86, "aarch64": ARM64}.get(platform.machine(), ARM64) if LINUX else X86
OTHER = ARM64 if HERE == X86 else X86
RECORDS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main(int argc, char **argv) {
    FILE *log = fopen(getenv("STUB_LOG"), "a");
    fprintf(log, "RAN %s %s\n", strrchr(argv[0], '/') + 1, argc > 1 ? argv[1] : "");
    return fclose(log);
}
"""
# Why the program does not fit: what this system is, its library folders, and the words for it.
REASONS = {
    "processor": (OTHER, GLIBC, None, "and this system runs "),
    "C library": (HERE, MUSL, None, "it is for glibc and this system has musl"),
    "library": (HERE, GLIBC, "", "libc.so.6 is not installed"),
    "its own": (HERE, GLIBC, "", ""),
    # Nothing in the file says so: what it was built with does.
    "older Qt": (None, None, None, "they were built with Qt 6.12.0 and this system has 6.9.1"),
    "older LayerShellQt": (None, None, None, "built with LayerShellQt 6.8.4 and this system has 6.6.5"),
}


@pytest.fixture(scope="session")
def foreign(tmp_path_factory) -> bytes:
    if not LINUX:
        return elf(X86, interpreter=GLIBC, requires={"libc.so.6": ["GLIBC_2.34"]})
    folder = tmp_path_factory.mktemp("recorder")
    (folder / "recorder.c").write_text(RECORDS)
    subprocess.run(["cc", "-o", folder / "recorder", folder / "recorder.c"], check=True)
    return (folder / "recorder").read_bytes()


class Television(Home):
    def __init__(self, tmp_path: Path, foreign: bytes) -> None:
        super().__init__(tmp_path)
        self.foreign = foreign

    def is_another_system(self, why: str = "processor") -> str:
        """From now on; returns the words for why the programs do not fit."""
        machine, loader, libraries, words = REASONS[why]
        if why.startswith("older"):
            # On this computer's own system, which the program would start on.
            if not LINUX:
                self.is_another_system("its own")
            self.has_libraries(*(("6.9.1", "6.8.4") if why == "older Qt" else ("6.12.1", "6.6.5")))
            return words
        own = self.tmp / "own"
        own.write_bytes(elf(machine, interpreter=loader))
        if loader == GLIBC and why in ("library", "its own"):
            # The loader is there; the libraries are not.
            self.env["AMBIENT_ROOT"] = str(self.tmp / "root")
            for name in (GLIBC, "/lib/ld-linux-aarch64.so.1"):
                path = self.tmp / "root" / name[1:]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(elf(machine))
        if libraries is not None:
            folder = self.tmp / f"libraries-of-{why}"
            self.env["BIGSCREEN_SUITE_LIBDIRS"] = str(folder)
            if why == "its own":
                folder.mkdir()
                (folder / "libc.so.6").write_bytes(elf(machine, defines=("GLIBC_2.34",)))
        awk = self.stubs / "awk"
        awk.write_text(
            f'#!/bin/sh\n[ "$1" = -f ] || exec {shutil.which("awk")} "$@"\n'
            f'rules=$2\nshift 2\nexec {shutil.which("awk")} -f "$rules" {own} "$@"\n'
        )
        awk.chmod(0o755)
        return words

    def has_libraries(self, qt: str, layer_shell: str) -> None:
        """What the loader's cache names."""
        root, listing = self.tmp / "libraries", ""
        (root / "etc").mkdir(parents=True)
        (root / "etc/ld.so.cache").touch()
        for name, version in (("libQt6Core.so.6", qt), ("libLayerShellQtInterface.so.6", layer_shell)):
            (root / f"{name}{version[1:]}").touch()
            (root / name).symlink_to(f"{name}{version[1:]}")
            listing += f"\\t{name} (libc6,x86-64) => {root / name}\\n"
        (self.stubs / "ldconfig").write_text(f"#!/bin/sh\nprintf '{listing}'\n")
        (self.stubs / "ldconfig").chmod(0o755)
        self.env["PLASMA_ASSIST_ROOT"] = str(root)

    def prebuilt(self) -> Path:
        folder = self.tmp / "prebuilt" / "bin"
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("plasma-assist-overlay", "plasma-assist-settings"):
            (folder / name).write_bytes(self.foreign)
            (folder / name).chmod(0o755)
        archive = self.tmp / "prebuilt.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(folder, "./bin")
            (self.tmp / "about").write_text("version 0.1.0\nqt 6.12.0\nlayer-shell-qt 6.8.4\narch x86_64\n")
            tar.add(self.tmp / "about", "./BUILD-INFO")
        return archive

    def put(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        return self.run("packaging/install.sh", "--overlay", str(self.prebuilt()), *args, **env)

    def no_tools(self) -> None:
        (self.stubs / "cmake").unlink()

    def ran(self) -> list[str]:
        return [call for call in self.calls() if call.startswith("RAN")]

    def program(self, version: str = VERSION) -> bytes:
        return (self.release(version) / "bin/plasma-assist-overlay").read_bytes()


@pytest.fixture
def tv(tmp_path, foreign):
    return Television(tmp_path, foreign)


@pytest.mark.skipif(not LINUX, reason="nothing can be compiled for it here")
def test_the_stand_in_tells_when_it_is_run(tv):
    """Else the tests below prove nothing: where it fits, the installer starts it."""
    tv.has_libraries("6.12.0", "6.8.4")
    result = tv.put()
    assert result.returncode == 0, result.stderr
    assert tv.ran() == ["RAN plasma-assist-overlay --self-test", "RAN plasma-assist-settings --self-test"]
    assert tv.program() == tv.foreign


@pytest.mark.parametrize("why", [why for why in REASONS if why != "its own"])
def test_an_installation_builds_the_programs_instead(tv, why):
    words = tv.is_another_system(why)
    result = tv.put()
    assert result.returncode == 0, result.stderr
    assert words in result.stdout and "Built the overlay for this computer" in result.stdout
    assert b"built-overlay" in tv.program()
    assert words in (tv.release() / "share/plasma-assist/BUILT_HERE").read_text()
    # Installing the same again finds what was built, and looks at the release's programs no more.
    before = tv.program()
    again = tv.put()
    assert again.returncode == 0 and "already installed" in again.stdout
    assert tv.program() == before and tv.ran() == []


@pytest.mark.parametrize("why", [why for why in REASONS if why != "its own"])
def test_an_installation_without_tools_has_the_service_and_says_what_is_missing(tv, why):
    words = tv.is_another_system(why)
    tv.no_tools()
    for _ in range(2):
        result = tv.put()
        assert result.returncode == 0, result.stderr
        assert words in result.stdout
        assert "cmake and a C++ compiler are needed" in result.stdout
        assert "as root: dnf install cmake gcc-c++ make qt6-qtbase-devel" in result.stdout
        assert "works by voice without visuals" in result.stdout
        assert not (tv.release() / "bin").exists() and not tv.settings_desktop.exists()
        assert words in (tv.release() / "share/plasma-assist/NO_OVERLAY").read_text()
        assert tv.calls()[-1] == "systemctl --user restart plasma-assist.service"
    assert tv.ran() == []


def test_without_the_tools_to_look_it_counts_as_not_fitting(tv):
    (tv.basic / "od").unlink()
    result = tv.put()
    assert result.returncode == 0, result.stderr
    assert "cannot be checked without awk and od" in result.stdout
    assert b"built-overlay" in tv.program() and tv.ran() == []


def test_a_program_of_another_system_that_was_installed_is_replaced(tv):
    """An emulator was there when an earlier release's installer tried it, by running it."""
    tv.install()
    for name in ("plasma-assist-overlay", "plasma-assist-settings"):
        (tv.release() / "bin" / name).write_bytes(tv.foreign)
        (tv.release() / "bin" / name).chmod(0o755)
    tv.is_another_system()
    result = tv.put()
    assert result.returncode == 0 and "installing that again" in result.stdout, result.stderr
    assert b"built-overlay" in tv.program() and tv.ran() == []


# The updater, with the release's own installer.


class Updates:
    """The installed release's updater: releases from a folder, the real install.sh and activate.sh."""

    def __init__(self, tv: Television) -> None:
        self.tv = tv
        self.said: list[str] = []
        self.broken: set[str] = set()

    def publish(self, version: str) -> None:
        wheel, _, source = update.assets(version)
        overlay = f"plasma-assist-{version}-x86_64.tar.gz"
        self.served = self.tv.tmp / f"served-{version}"
        self.served.mkdir()
        (self.served / wheel).write_text("wheel")
        shutil.copy(self.tv.prebuilt(), self.served / overlay)
        with tarfile.open(self.served / source, "w:gz") as tar:
            for name in ("packaging", "overlay/CMakeLists.txt", "get.sh", "src/plasma_assist/requirements"):
                tar.add(ROOT / name, f"plasma-assist-{version}/{name}")
        sums = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in self.served.iterdir()]
        (self.served / "SHA256SUMS").write_text("".join(sums))
        self.version = version

    def call(self, request: dict) -> dict | None:
        version = Path(os.readlink(self.tv.data / "current")).name
        return (
            None if version in self.broken else {"ok": True, "result": {"state": "idle", "version": version}}
        )

    def run(self, **options) -> str:
        def runner(argv, env=None, **kwargs):
            told = {k: v for k, v in (env or {}).items() if k.startswith("PLASMA_ASSIST_")}
            return subprocess.run(argv, env={**self.tv.env, **told}, check=False, **kwargs)

        return update.run(
            installed=Path(os.readlink(self.tv.data / "current")).name,
            latest=lambda: f"https://github.com/{update.REPOSITORY}/releases/tag/v{self.version}",
            fetch=lambda url, path: shutil.copy(self.served / url.rsplit("/", 1)[1], path) and None,
            runner=runner,
            call=self.call,
            data=self.tv.data,
            sleep=lambda seconds: None,
            say=self.said.append,
            **options,
        )


@pytest.fixture(params=["x86_64", "aarch64"])
def updates(tv, request, monkeypatch):
    """On x86_64 the updater downloads the release's programs, as every updater before it did everywhere;
    elsewhere it does not."""
    monkeypatch.setattr("platform.machine", lambda: request.param)
    tv.install()
    made = Updates(tv)
    made.publish("0.2.0")
    return made


@pytest.mark.parametrize("nightly", [False, True])
def test_an_update_builds_the_programs_instead(tv, updates, nightly):
    words = tv.is_another_system()
    assert updates.run(nightly=nightly) == "updated"
    assert b"built-overlay" in tv.program("0.2.0") and tv.ran() == []
    message = update.status(tv.data)["message"]
    assert message.startswith("Updated Plasma Assist from 0.1.0 to 0.2.0. Its overlay was built here (")
    if platform.machine() == "x86_64":
        assert words in message
    assert updates.run() == "current" and "was built here" in update.status(tv.data)["message"]


def test_an_update_of_one_that_works_by_voice_only_says_what_is_missing(tv, updates):
    """Nothing is lost, so it is installed."""
    tv.is_another_system()
    tv.no_tools()
    shutil.rmtree(tv.release() / "bin")
    assert updates.run() == "updated"
    assert "It works by voice without visuals (" in update.status(tv.data)["message"]
    assert not (tv.release("0.2.0") / "bin").exists() and tv.ran() == []


def test_an_update_that_is_undone_runs_neither_of_them(tv, updates):
    tv.is_another_system()
    updates.broken = {"0.2.0"}
    with pytest.raises(UpdateError, match=r"switched back to 0\.1\.0"):
        updates.run(health_wait=1)
    assert os.readlink(tv.data / "current") == str(tv.release())
    assert (tv.release() / "bin/plasma-assist-overlay").is_file() and tv.ran() == []


@pytest.mark.parametrize("nightly", [False, True])
def test_an_update_without_tools_keeps_the_release_whose_overlay_works(tv, updates, nightly):
    tv.is_another_system()
    tv.no_tools()
    tv.log.unlink()
    for _ in range(2):
        with pytest.raises(
            UpdateError, match=r"0\.2\.0 cannot be installed here; staying on 0\.1\.0: "
        ) as error:
            updates.run(nightly=nightly)
        assert "cmake and a C++ compiler are needed" in str(error.value)
        assert "install the tools once: as root: dnf install cmake gcc-c++" in str(error.value)
        assert update.status(tv.data)["message"] == str(error.value)
    assert os.readlink(tv.data / "current") == str(tv.release())
    assert [path.name for path in (tv.data / "releases").iterdir()] == [VERSION]
    assert not list(tv.data.glob("install.*")) and tv.ran() == []
    # Found out before anything was fetched for it.
    assert not any(call.startswith("uv") for call in tv.calls())
    # With the tools there, the next night has it.
    tv.stub("cmake")
    assert updates.run(nightly=True) == "updated"
    assert b"built-overlay" in tv.program("0.2.0")


def test_a_build_that_fails_is_tried_once_by_night(tv, updates, monkeypatch):
    tv.is_another_system()
    tv.env["STUB_BUILD_EXIT"] = "1"
    with pytest.raises(UpdateError, match="the build failed or took too long"):
        updates.run(nightly=True)
    builds = [call for call in tv.calls() if call.startswith("cmake --build")]
    assert len(builds) == 1 and builds[0].endswith(" -j 4")  # half of 8
    assert os.readlink(tv.data / "current") == str(tv.release())
    assert (tv.data / "state/build-failed").read_text().startswith("0.2.0\nthe build failed")
    # The next nights: no download, no build, no failure, and it still says why.
    tv.log.unlink()
    assert updates.run(nightly=True) == "skipped-bad"
    assert "staying on 0.1.0: the build failed" in update.status(tv.data)["message"]
    assert tv.calls() == []
    # An updater from before this release asks its installer every night: that does not build it either.
    monkeypatch.setattr(update, "failed_build", lambda data, version: "")
    with pytest.raises(UpdateError, match="building them failed here before"):
        updates.run(nightly=True)
    assert not any(call.startswith("cmake") for call in tv.calls())
    monkeypatch.undo()
    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    # When the person asks, it is built again; and by night, when a newer release is there.
    with pytest.raises(UpdateError, match="the build failed"):
        updates.run()
    del tv.env["STUB_BUILD_EXIT"]
    updates.publish("0.3.0")
    assert updates.run(nightly=True) == "updated"
    assert not (tv.data / "state/build-failed").exists() and tv.ran() == []


def test_a_build_by_an_update_that_takes_too_long_is_ended(tv, updates):
    tv.is_another_system()
    tv.env |= {"STUB_BUILD_SECONDS": "60", "PLASMA_ASSIST_BUILD_SECONDS": "1"}
    with pytest.raises(UpdateError, match="the build failed or took too long"):
        updates.run(nightly=True)
    assert os.readlink(tv.data / "current") == str(tv.release())


def test_an_earlier_releases_updater_is_known_by_the_program_systemd_started(tv, updates):
    """It passes nothing on, and would have the same release built four times a night."""
    tv.is_another_system()
    (tv.data / "state").mkdir(exist_ok=True)
    (tv.data / "state/build-failed").write_text("0.2.0\nthe build failed.\n")
    cmdline = tv.tmp / "proc-root/proc/77/cmdline"
    cmdline.parent.mkdir(parents=True)
    wheel = tv.tmp / "plasma_assist-0.2.0-py3-none-any.whl"
    wheel.write_text("wheel")
    builds = {}
    for name, command in {
        "updater": b"/home/tv/python3\0/home/tv/venv/bin/plasma-assist\0update\0",
        "terminal": b"/usr/bin/konsole\0",
    }.items():
        cmdline.write_bytes(command)
        tv.log.unlink()
        result = tv.put("--wheel", str(wheel), "--stage-only", SYSTEMD_EXEC_PID="77",
                        PLASMA_ASSIST_ROOT=str(tv.tmp / "proc-root"))  # fmt: skip
        builds[name] = (result.returncode, any(call.startswith("cmake") for call in tv.calls()))
    assert builds == {"updater": (1, False), "terminal": (0, True)}


# The service.


@pytest.fixture
def installed(tv, monkeypatch):
    """The program inside an installed release, and this process in that release's environment."""
    release = tv.release()
    (release / "bin").mkdir(parents=True)
    shutil.copytree(ROOT / "packaging", release / "share/plasma-assist/packaging")
    monkeypatch.setattr(sys, "prefix", str(release / "venv"))
    for name in ("plasma-assist-overlay", "plasma-assist-settings"):
        (release / "bin" / name).write_bytes(tv.foreign)
        (release / "bin" / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tv.stubs}:{tv.basic}")
    monkeypatch.setenv("STUB_LOG", str(tv.log))
    return tv


LOOK = {"colors": ["#ffffff"], "intensity": 1.0, "text_scale": 1.0, "motion": "full", "overscan": 0.0}


async def test_the_service_starts_neither_program_of_another_system(installed, caplog):
    installed.is_another_system()
    overlay = OverlayProcess(str(installed.release() / "bin/plasma-assist-overlay"))
    await overlay.start(LOOK)
    await overlay._task
    assert "the overlay is not started (plasma-assist-overlay: it is for " in caplog.text
    window = SettingsProcess(str(installed.release() / "bin/plasma-assist-settings"), on_raise=lambda: None)
    with pytest.raises(OSError, match="and this system runs "):
        await window.open()
    assert installed.ran() == [] and not window.running
    await overlay.stop()


async def test_what_cannot_be_compared(installed, monkeypatch, tmp_path):
    program = str(installed.release() / "bin/plasma-assist-overlay")
    assert await fits.problem(str(tmp_path / "nowhere")) is None  # starting it says so
    assert not fits.compiled(str(tmp_path / "nowhere"))
    (tmp_path / "script").write_text("#!/bin/sh\n")
    (tmp_path / "script").chmod(0o755)
    assert await fits.problem(str(tmp_path / "script")) is None
    installed.is_another_system()
    awk = installed.stubs / "awk"
    awk.write_text("#!/bin/sh\nexit 2\n")
    assert await fits.problem(program) == "it cannot be checked"
    awk.write_text("#!/bin/sh\nexit 0\n")
    assert await fits.problem(program) is None
    awk.write_text("#!/bin/sh\nexec sleep 30\n")
    monkeypatch.setattr(fits, "TIMEOUT", 0.2)
    assert await fits.problem(program) == "checking it took too long"
    (installed.basic / "od").unlink()
    assert await fits.problem(program) == "it cannot be checked without awk and od"
    # A checkout has no rules beside its environment.
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "checkout/.venv"))
    assert await fits.problem(program) is None
