"""The release's files on Fedora 45 on aarch64 (run.sh): the service runs, the overlay and the settings
window are built there, and the kernel saw no attempt to start the release's x86_64 programs. The tests
build on each other, in this order."""

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tests.platforms.television import PREBUILT, Television

TRAP_LOG = Path(os.environ.get("TRAP_LOG", "/nonexistent"))
pytestmark = pytest.mark.skipif(not TRAP_LOG.is_file(), reason="run.sh prepares the system for it")


@pytest.fixture(scope="module")
def tv(tmp_path_factory):
    made = Television(tmp_path_factory.mktemp("television"))
    yield made
    made.close()


@pytest.fixture(autouse=True)
def nothing_was_started():
    TRAP_LOG.write_text("")
    yield
    assert TRAP_LOG.read_text() == ""


def unpacked(folder: Path) -> Path:
    shutil.unpack_archive(PREBUILT, folder)
    return folder / "bin/plasma-assist-overlay"


def test_the_kernel_tells_when_an_x86_64_program_is_started(tmp_path):
    """Else the other tests prove nothing."""
    program = unpacked(tmp_path)
    assert subprocess.run([program, "--self-test"], check=False, capture_output=True).returncode == 126
    assert TRAP_LOG.read_text() == f"{program} --self-test\n"
    TRAP_LOG.write_text("")


def test_an_installation_with_nothing_to_build_with(tv):
    tv.publish_this("99.0.0")
    for _ in range(2):
        code, output = tv.install("99.0.0")
        assert code == 0, output
        assert "it is for x86_64 and this system runs aarch64" in output
        assert "The assistant works by voice without visuals" in output
        assert not (tv.data / "current/bin").exists()
        assert tv.runs("99.0.0"), tv.log()
    Path(os.environ["SAID"]).write_text(output)


def test_without_shader_tools_none_is_built_that_looks_simpler(tv):
    """Everything else the line names is there."""
    tv.publish_this("99.0.0")
    code, output = tv.install("99.0.0")
    assert code == 0 and "Qt's shader tools" in output, output
    assert "the build could not be configured" in output and "Building the overlay" not in output
    assert re.search(r"as root: dnf install .* qt6-qtshadertools-devel ", output), output
    assert tv.runs("99.0.0") and not (tv.data / "current/bin").exists(), tv.log()
    assert tv.state()["unavailable"] == {"overlay": "it is not installed"}


def test_installing_again_builds_the_overlay_that_is_missing(tv):
    tv.publish_this("99.0.0")
    tv.without_cmake()
    code, output = tv.install("99.0.0")
    assert code == 0 and "cmake and a C++ compiler are needed" in output, output
    assert tv.runs("99.0.0") and not (tv.data / "current/bin").exists(), tv.log()
    tv.with_cmake()
    code, output = tv.install("99.0.0")
    assert code == 0 and "Built the overlay for this computer" in output, output
    tv.works("99.0.0")
    assert tv.program("plasma-assist-settings").is_file()
    built = tv.program().stat().st_mtime_ns
    code, output = tv.install("99.0.0")
    assert code == 0 and "already installed" in output and "Building" not in output, output
    assert tv.program().stat().st_mtime_ns == built
    tv.works("99.0.0")


def test_an_update_by_night_builds_them(tv):
    tv.publish_this("99.1.0")
    code, output = tv.nightly("99.1.0")
    assert code == 0 and "Its overlay was built here" in output, output
    assert tv.current() == "99.1.0"
    tv.works("99.1.0")


def test_an_update_without_a_compiler_keeps_what_works(tv):
    tv.publish_this("99.2.0")
    tv.without_cmake()
    pid = tv.pid()
    for night in range(2):
        code, output = tv.nightly("99.2.0")
        assert code == 0, output  # else systemd repeats it within minutes
        assert "99.2.0 cannot be installed here; staying on 99.1.0" in output
        assert re.search(r"install the tools once: as root: dnf install cmake gcc-c\+\+ make", output), output
        assert ("Downloading" in output) is (night == 0), output
    code, output = tv.update("99.2.0")
    assert code == 1 and "Downloading" in output, output
    assert (tv.current(), tv.pid()) == ("99.1.0", pid)
    tv.works("99.1.0")
    tv.with_cmake()


def test_a_build_that_fails_is_made_once(tv):
    tv.publish_this("99.3.0", **{"overlay/src/main.cpp": lambda text: text + "\n#error drill\n"})
    code, output = tv.nightly("99.3.0")
    assert code == 0 and "the build failed" in output and "#error drill" in output, output
    code, output = tv.nightly("99.3.0")
    assert code == 0 and "the build failed" in output and "Downloading" not in output, output
    tv.works("99.1.0")


def test_a_release_that_does_not_start_is_undone(tv):
    def stops(text: str) -> str:
        return text.replace("    store = files.SettingsFile()\n", '    raise RuntimeError("drill")\n', 1)

    tv.publish_this("99.4.0", **{"src/plasma_assist/cli.py": stops})
    code, output = tv.nightly("99.4.0")
    assert code == 1 and "v99.4.0 was unhealthy; switched back to 99.1.0" in output, output
    tv.works("99.1.0")


def test_the_service_does_not_start_one_that_was_installed(tv, tmp_path):
    """By an earlier release, while there was an emulator."""
    tv.program().unlink()
    shutil.copy(unpacked(tmp_path), tv.program())
    tv.run("systemctl", "--user", "restart", "plasma-assist.service")
    assert tv.runs("99.1.0"), tv.log()
    deadline = time.monotonic() + 60
    while "the overlay is not started" not in tv.log() and time.monotonic() < deadline:
        time.sleep(0.5)
    assert "the overlay is not started (plasma-assist-overlay: it is for x86_64" in tv.log()
    # Installing again repairs it.
    tv.publish_this("99.1.1")
    code, output = tv.install("99.1.1")
    assert code == 0 and "Built the overlay" in output, output
    tv.works("99.1.1")


def test_going_back_to_a_release_with_programs_of_another_processor(tv):
    """The one before has what the test before put there, and starts what is in its bin/."""
    before = tv.data / "releases/99.1.0"
    assert not (before / "bin").exists()
    assert (before / "bin.unfit/plasma-assist-overlay").is_file()
    (before / "bin.unfit").rename(before / "bin")
    code, output = tv.run(
        "sh", str(tv.data / "current/share/plasma-assist/packaging/activate.sh"), str(before)
    )
    assert code == 0 and "99.1.0 is switched off: they do not fit this system" in output, output
    tv.run("systemctl", "--user", "restart", "plasma-assist.service")
    assert tv.runs("99.1.0"), tv.log()
    assert tv.state()["unavailable"] == {"overlay": "it is not installed"}


def test_uninstalling_keeps_the_settings(tv):
    tv.uninstall()
