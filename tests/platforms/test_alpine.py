"""The release's files on Alpine Linux (run.sh): musl and busybox, and no systemd. The overlay is built
there and the suite, when it is there, runs the services. The tests build on each other, in this order."""

import contextlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.platforms.television import INPUTS
from tests.platforms.television import Television as Base

SUITE = sorted(INPUTS.glob("suite/bigscreen-suite-*.pyz"))
SERVICE, TIMER = "plasma-assist.service", "plasma-assist-update.timer"
pytestmark = pytest.mark.skipif(
    not (SUITE and os.environ.get("PLATFORM") == "alpine"), reason="run.sh prepares the system for it"
)


class Television(Base):
    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        tools, runtime = folder / "tools", Path(self.env["XDG_RUNTIME_DIR"])
        (tools / "systemctl").unlink()
        # What the suite takes for a Plasma session; the programs draw on no screen at all.
        (tools / "plasmashell").write_text("#!/bin/sh\nexit 0\n")
        (tools / "plasmashell").chmod(0o755)
        for name in ("wayland-0", "pipewire-0"):
            (runtime / name).touch()
        self.env["WAYLAND_DISPLAY"] = "wayland-0"
        self.suite = self.home / ".local/bin/bigscreen-suite"
        self.own = self.home / ".local/share/bigscreen-suite"

    def get_suite(self) -> None:
        """Its release, where its installer puts it."""
        release = self.own / "releases/test"
        release.mkdir(parents=True)
        shutil.copy(SUITE[-1], release / "bigscreen-suite.pyz")
        (self.own / "current").symlink_to("releases/test")
        self.suite.parent.mkdir(parents=True, exist_ok=True)
        self.suite.write_text(f'#!/bin/sh\nexec python3 "{self.own}/current/bigscreen-suite.pyz" "$@"\n')
        self.suite.chmod(0o755)

    def service(self, *arguments: str) -> dict:
        _, output = self.run(str(self.suite), "service", *arguments)
        return json.loads(output)

    def processes(self) -> list[int]:
        found = []
        for line in Path("/proc").glob("[0-9]*/cmdline"):
            with contextlib.suppress(OSError):
                if str(self.data).encode() in line.read_bytes():
                    found.append(int(line.parent.name))
        return found

    def log(self) -> str:
        return "\n".join(path.read_text() for path in self.own.glob("state/log/plasma-assist*.log"))

    def nothing_of_systemd(self) -> None:
        assert not (self.home / ".config/systemd").exists()
        assert not (self.home / ".local/share/dbus-1").exists()

    def works(self, version: str) -> None:
        super().works(version)
        self.nothing_of_systemd()
        status = self.service("status", SERVICE, "--json")
        assert (status["active"], status["enabled"], status["backend"]) == ("active", True, "xdg-supervisor")


@pytest.fixture(scope="module")
def tv(tmp_path_factory):
    made = Television(tmp_path_factory.mktemp("television"))
    yield made
    made.close()


def test_an_installation_with_nothing_to_build_with_and_no_suite(tv):
    tv.publish_this("99.0.0")
    for _ in range(2):
        code, output = tv.install("99.0.0")
        assert code == 0, output
        assert "they do not fit this system" in output and "works by voice without visuals" in output
        assert "installed WITHOUT its services" in output
        tv.nothing_of_systemd()
    Path(os.environ["SAID"]).write_text(output)
    with subprocess.Popen([tv.data / "current/venv/bin/plasma-assist-voice"], env=tv.env) as by_hand:
        try:
            assert tv.runs("99.0.0")
        finally:
            by_hand.terminate()
    tv.uninstall()


def test_the_suite_runs_the_services(tv):
    tv.get_suite()
    tv.publish_this("99.0.0")
    for _ in range(2):
        code, output = tv.install("99.0.0")
        assert code == 0 and "WITHOUT" not in output, output
        tv.works("99.0.0")
        assert tv.service("status", TIMER, "--json")["enabled"] is True
    assert "already installed" in output and "Building" not in output, output


def test_an_update_restarts_them_through_the_suite(tv):
    tv.publish_this("99.1.0")
    before = tv.processes()
    code, output = tv.nightly("99.1.0")
    assert code == 0 and "Its overlay was built here" in output, output
    tv.works("99.1.0")
    assert not set(before) & set(tv.processes())


def test_a_release_that_does_not_start_is_undone(tv):
    def stops(text: str) -> str:
        return text.replace("    store = files.SettingsFile()\n", '    raise RuntimeError("drill")\n', 1)

    tv.publish_this("99.2.0", **{"src/plasma_assist/cli.py": stops})
    code, output = tv.nightly("99.2.0")
    assert code == 1 and "v99.2.0 was unhealthy; switched back to 99.1.0" in output, output
    tv.works("99.1.0")


def test_uninstalling_leaves_nothing_running(tv):
    tv.uninstall()
    assert tv.processes() == []
    tv.nothing_of_systemd()
