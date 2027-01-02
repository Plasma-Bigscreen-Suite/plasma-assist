"""An installed assistant updates itself: real releases, virtual environments, pip and session bus.

The first release is installed with its own install.sh into a throwaway home, and updated by its own
updater from releases served on loopback; pip fetches what the locks name from PyPI. Stand-ins only for
systemd (a systemctl that restarts the service), the desktop's tools, PipeWire's and the overlay.

v0.10.0 is the last release with dbus-next, which Python 3.15 cannot import: up to 3.14 it runs and
updates itself; on 3.15 it installs and never starts, and this one has to be installed over it."""

import contextlib
import functools
import hashlib
import http.server
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STUBS = ROOT / "tests" / "fixtures" / "bin"
OLD = "0.10.0"
OLD_WHEEL = "145a11dfde96d4bc44f714a9d6581d0a6375953d501e0178cd635cf191a1a0aa"
OLD_SOURCE = "d42adf0b8daa472270e59b3b4e6b2930067ddb2bb35013ba9d9d7121b39ba6d3"
OLD_FILES = {
    f"plasma_assist-{OLD}-py3-none-any.whl": OLD_WHEEL,
    f"plasma-assist-{OLD}-source.tar.gz": OLD_SOURCE,
}
OLD_URL = f"https://github.com/Plasma-Bigscreen-Suite/plasma-assist/releases/download/v{OLD}"
OLD_RUNS = sys.version_info < (3, 15)
# The installed release's own `plasma-assist update`, told where the releases are.
UPDATE = """
import sys
from plasma_assist import cli, update
from plasma_assist.adapters import github
update.DOWNLOAD = sys.argv[1]
github.latest = lambda url: f"https://github.com/{update.REPOSITORY}/releases/tag/v{sys.argv[2]}"
raise SystemExit(cli.update())
"""
SYSTEMCTL = """#!/bin/sh
[ "$*" = "--user restart plasma-assist.service" ] || exit 0
if [ -f "$HOME/voice.pid" ]; then
    pid=$(cat "$HOME/voice.pid")
    kill "$pid" 2>/dev/null
    for _ in $(seq 100); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
fi
"$HOME/.local/share/plasma-assist/current/venv/bin/plasma-assist-voice" \\
    < /dev/null >> "$HOME/voice.log" 2>&1 &
echo $! > "$HOME/voice.pid"
"""


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


class Television:
    # Of the checkout, what its releases do without: the overlay is a stand-in, so nothing is built.
    LEAVE_OUT = ("docs/", "overlay/", "tests/")
    overlay_archive: bytes | None = None

    def __init__(self, folder: Path) -> None:
        self.folder, self.home, self.served = folder, folder / "home", folder / "served"
        tools, runtime = folder / "tools", folder / "runtime"
        for made in (self.home, self.served, tools, runtime):
            made.mkdir(mode=0o700)
        for name in ("systemctl", "xdg-mime", "update-desktop-database"):
            (tools / name).write_text(SYSTEMCTL if name == "systemctl" else "#!/bin/sh\nexit 0\n")
            (tools / name).chmod(0o755)
        (tools / "python3").symlink_to(getattr(sys, "_base_executable", sys.executable))
        (folder / "pw.json").write_text('{"volumes": {}, "nodes": [], "sources": []}')
        # Nothing of this test's own: no Python path, no XDG folders, no coverage of what is installed.
        self.env = {
            "HOME": str(self.home),
            "PATH": os.pathsep.join([str(tools), str(STUBS), os.environ["PATH"]]),
            "XDG_RUNTIME_DIR": str(runtime),
            "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
            "DBUS_SYSTEM_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
            "PLASMA_ASSIST_OVERLAY": str(STUBS / "plasma-assist-overlay"),
            "STUB_LOG": str(folder / "stubs.jsonl"),
            "STUB_PW_STATE": str(folder / "pw.json"),
            "QT_QPA_PLATFORM": "offscreen",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_CACHE_DIR": str(folder / "pip"),
        }
        self.data = self.home / ".local" / "share" / "plasma-assist"
        # What a person set up with an earlier release, live captions included.
        config = self.home / ".config" / "plasma-assist"
        config.mkdir(parents=True, mode=0o700)
        (config / "settings.json").write_text('{"reply_window": 21, "wake_word_enabled": true}')
        # The discard port: never a Home Assistant of this network.
        (config / "credentials.json").write_text('{"url": "http://127.0.0.1:9", "token": "' + "t" * 60 + '"}')
        (config / "credentials.json").chmod(0o600)
        (config / "extras").write_text("partials\n")
        self.config = {path: path.read_bytes() for path in config.iterdir()}
        handler = functools.partial(QuietHandler, directory=self.served)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    # Releases.

    def publish(self, version: str, wheel: bytes, source: bytes) -> None:
        folder = self.served / f"v{version}"
        folder.mkdir()
        (folder / f"plasma_assist-{version}-py3-none-any.whl").write_bytes(wheel)
        (folder / f"plasma-assist-{version}-source.tar.gz").write_bytes(source)
        overlay = self.folder / "overlay" / "bin"
        overlay.mkdir(parents=True, exist_ok=True)
        (overlay / "plasma-assist-overlay").write_text("#!/bin/sh\nexit 0\n")
        (overlay / "plasma-assist-overlay").chmod(0o755)
        archive = folder / f"plasma-assist-{version}-x86_64.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(overlay, "./bin")
        if self.overlay_archive:
            archive.write_bytes(self.overlay_archive)
        digests = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.iterdir()}
        (folder / "SHA256SUMS").write_text("".join(f"{d}  {name}\n" for name, d in digests.items()))

    def publish_old(self) -> None:
        files = []
        for name, digest in OLD_FILES.items():
            with urllib.request.urlopen(f"{OLD_URL}/{name}", timeout=60) as reply:
                files.append(reply.read())
            assert hashlib.sha256(files[-1]).hexdigest() == digest, name
        self.publish(OLD, *files)

    def publish_this(self, version: str, **changes) -> None:
        """The checkout as release `version`. `changes`: file (`__` for /) -> function of its text."""
        top = self.folder / f"build-{version}" / f"plasma-assist-{version}"
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
        for name in filter(None, listed.decode().split("\0")):
            if not name.startswith(self.LEAVE_OUT) and (ROOT / name).is_file():
                (top / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / name, top / name)
        for name, change in changes.items():
            text = (top / name).read_text()
            assert change(text) != text, name
            (top / name).write_text(change(text))
        stamp = [
            sys.executable,
            str(top / "packaging/ci/stamp_version.py"),
            str(top / "pyproject.toml"),
            version,
        ]
        subprocess.run(stamp, check=True)
        source = self.folder / f"{version}.tar.gz"
        with tarfile.open(source, "w:gz") as tar:
            tar.add(top, top.name)
        wheels = self.folder / f"wheel-{version}"
        build = [sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps", "-w", str(wheels), str(top)]
        subprocess.run(build, check=True)
        [wheel] = wheels.iterdir()
        self.publish(version, wheel.read_bytes(), source.read_bytes())

    # What a person or the timer does.

    def run(self, *argv: str) -> tuple[int, str]:
        done = subprocess.run(
            argv, env=self.env, cwd=self.home, capture_output=True, text=True, timeout=900, check=False
        )
        return done.returncode, done.stdout + done.stderr

    def install(self, version: str) -> tuple[int, str]:
        """What get.sh does with the files it downloaded."""
        files = self.served / f"v{version}"
        unpacked = self.folder / f"unpacked-{version}"
        with tarfile.open(files / f"plasma-assist-{version}-source.tar.gz") as tar:
            tar.extractall(unpacked, filter="data")
        return self.run(
            "sh", str(unpacked / f"plasma-assist-{version}" / "packaging" / "install.sh"),
            "--wheel", str(files / f"plasma_assist-{version}-py3-none-any.whl"),
            "--overlay", str(files / f"plasma-assist-{version}-x86_64.tar.gz"),
        )  # fmt: skip

    def update(self, version: str) -> tuple[int, str]:
        """What the nightly timer runs, with `version` the latest release."""
        url = f"http://127.0.0.1:{self.server.server_address[1]}"
        return self.run(str(self.data / "current/venv/bin/python"), "-c", UPDATE, url, version)

    # Looking.

    def current(self) -> str:
        return Path(os.readlink(self.data / "current")).name

    def library(self) -> list[str]:
        code = "import importlib.util as u; print(*(n for n in ('dbus_next', 'dbus_fast') if u.find_spec(n)))"
        return self.run(str(self.data / "current/venv/bin/python"), "-c", code)[1].split()

    def state(self) -> dict:
        code, output = self.run(str(self.home / ".local/bin/plasma-assist"), "state")
        return json.loads(output) if code == 0 else {}

    def runs(self, version: str, seconds: float = 30) -> bool:
        """The service answers as `version`, with the settings and credentials as they were."""
        deadline = time.monotonic() + seconds
        while not (state := self.state()).get("ready") and time.monotonic() < deadline:
            time.sleep(0.2)
        kept = all(path.read_bytes() == content for path, content in self.config.items())
        return state.get("version") == version and state["home_assistant"]["configured"] and kept

    def pid(self) -> int:
        return int((self.home / "voice.pid").read_text())

    def log(self) -> str:
        return (self.home / "voice.log").read_text()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        if (self.home / "voice.pid").exists():
            with contextlib.suppress(ProcessLookupError):
                os.kill(self.pid(), signal.SIGKILL)


@pytest.fixture
def television(tmp_path):
    made = Television(tmp_path)
    yield made
    made.close()


def test_this_release_replaces_the_last_one_with_dbus_next(television):
    tv = television
    tv.publish_old()
    code, output = tv.install(OLD)
    assert code == 0, output
    assert (tv.current(), tv.library()) == (OLD, ["dbus_next"])
    tv.publish_this("99.0.0")
    if OLD_RUNS:
        assert tv.runs(OLD), tv.log()
        code, output = tv.update("99.0.0")
    else:
        assert not tv.runs(OLD, seconds=3) and "no_type_check_decorator" in tv.log()
        code, output = tv.install("99.0.0")
    assert code == 0, output
    assert (tv.current(), tv.library()) == ("99.0.0", ["dbus_fast"])
    assert tv.runs("99.0.0"), tv.log()
    # The wake word and live captions of the lock load on this Python, and nothing complained.
    assert "not available" not in output and "Warning" not in output, output
    installed = str(tv.data / "current/venv/bin/python")
    assert tv.run(installed, "-I", "-m", "plasma_assist.loads", "wakeword", "partials") == (0, "")
    assert tv.state()["wake_word"]["mode"] == "local"
    # What `plasma-assist setup --captions` installs from is in the package.
    packages = tv.data.glob("current/venv/lib/python3*/site-packages/plasma_assist")
    assert [(package / "requirements/partials.txt").is_file() for package in packages] == [True]
    assert json.loads((tv.data / "requirements.json").read_text())["component"] == "plasma-assist"

    # The environment of a Python that a system update replaced is made again, by the same release.
    [library] = (tv.data / "current/venv/lib").glob("python3*")
    library.rename(library.with_name("python3.0"))
    (tv.data / "state").mkdir(exist_ok=True)
    assert tv.state() == {}
    code, output = tv.install("99.0.0")
    assert code == 0 and "installing it again" in output, output
    assert tv.runs("99.0.0"), tv.log()

    # By hand, as the README says, back to the release before: it is still there, and stays.
    assert (tv.data / "releases" / OLD).is_dir()
    with (tv.data / "state" / "bad-versions").open("a") as file:
        file.write("v99.0.0\n")
    before = tv.data / "releases" / OLD
    code, output = tv.run("sh", str(before / "share/plasma-assist/packaging/activate.sh"), str(before))
    assert code == 0, output
    tv.run("systemctl", "--user", "restart", "plasma-assist.service")
    assert (tv.current(), tv.library()) == (OLD, ["dbus_next"])
    assert not (tv.data / "requirements.json").exists()
    assert tv.runs(OLD) is OLD_RUNS, tv.log()
    if OLD_RUNS:
        assert "staying on 0.10.0" in tv.update("99.0.0")[1]


def test_a_failed_update_leaves_an_assistant_that_runs(television):
    tv = television
    first = OLD if OLD_RUNS else "98.0.0"
    tv.publish_old() if OLD_RUNS else tv.publish_this(first)
    code, output = tv.install(first)
    assert code == 0 and tv.runs(first), output + tv.log()
    before = (tv.current(), tv.pid(), tv.library())

    def untouched() -> bool:
        return (tv.current(), tv.pid(), tv.library()) == before and tv.runs(first)

    def other_hashes(lock: str) -> str:
        return re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "0" * 64, lock)

    # A download that is not the one in the lock: nothing is switched, the service is not even restarted.
    locks = "src/plasma_assist/requirements"
    tv.publish_this("99.0.0", **{f"{locks}/tv.txt": other_hashes})
    code, output = tv.update("99.0.0")
    assert code == 1 and "nothing was switched" in output, output
    assert re.search("DO NOT MATCH THE HASHES|Hash mismatch", output), output  # pip's words, or uv's
    assert untouched(), tv.log()

    # A release this Python cannot load, as v0.10.0 on 3.15: the same.
    adapter = "src/plasma_assist/adapters/mpris.py"
    tv.publish_this(
        "99.0.1", **{adapter: lambda text: text.replace("import asyncio\n", "import dbus_nothing\n", 1)}
    )
    code, output = tv.update("99.0.1")
    assert code == 1 and "99.0.1 does not load on this Python" in output, output
    assert untouched(), tv.log()
    assert sorted(path.name for path in (tv.data / "releases").iterdir()) == [first]

    # One that installs and does not start: the one before it comes back, and it is not tried again.
    def stops(text: str) -> str:
        return text.replace("    store = files.SettingsFile()\n", '    raise RuntimeError("drill")\n', 1)

    tv.publish_this("99.0.2", **{"src/plasma_assist/cli.py": stops})
    code, output = tv.update("99.0.2")
    assert code == 1 and f"v99.0.2 was unhealthy; switched back to {first}" in output, output
    assert "RuntimeError: drill" in tv.log()
    assert (tv.current(), tv.library()) == (before[0], before[2]) and tv.pid() != before[1]
    assert tv.runs(first), tv.log()
    assert (tv.data / "requirements.json").exists() is not OLD_RUNS  # what that release had
    assert "failed here before" in tv.update("99.0.2")[1]

    # One whose wake word or caption library could not be fetched does not replace one that has them: both
    # are in use here. It is not marked as bad, so the next night tries again.
    for version, part in (("99.0.3", "wakeword"), ("99.0.4", "partials")):
        before = (tv.current(), tv.pid(), tv.library())
        tv.publish_this(version, **{f"{locks}/{part}.txt": other_hashes})
        code, output = tv.update(version)
        assert code == 1 and f"{part}, which is in use, could not be installed" in output, output
        assert untouched(), tv.log()
        assert version not in (tv.data / "state" / "bad-versions").read_text()
        assert sorted(path.name for path in (tv.data / "releases").iterdir()) == [first]


def test_the_installer_repairs_a_missing_part(television):
    tv = television
    (tv.home / ".config/plasma-assist/extras").unlink()
    tv.config.pop(tv.home / ".config/plasma-assist/extras")
    tv.publish_this("99.0.0")
    code, output = tv.install("99.0.0")
    assert code == 0 and tv.runs("99.0.0"), output + tv.log()
    [library] = tv.data.glob("current/venv/lib/python3*/site-packages/pymicro_wakeword")
    shutil.rmtree(library)
    code, output = tv.install("99.0.0")
    assert code == 0 and "lacks an optional part; installing it again" in output, output
    assert tv.runs("99.0.0") and tv.state()["unavailable"] == {}, tv.log()
    assert tv.run(
        str(tv.data / "current/venv/bin/python"), "-I", "-m", "plasma_assist.loads", "wakeword"
    ) == (0, "")
    code, output = tv.install("99.0.0")
    assert code == 0 and "already installed" in output, output
