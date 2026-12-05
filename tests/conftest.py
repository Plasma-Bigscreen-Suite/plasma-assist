"""Every test runs away from the live session: a private D-Bus session bus, private HOME and
XDG directories (config, data, cache, state, runtime), and the stub audio tools
(tests/fixtures/bin) first in PATH."""

import os
import subprocess
from pathlib import Path

import pytest

STUBS = Path(__file__).parent / "fixtures" / "bin"


@pytest.fixture(scope="session", autouse=True)
def private_session(tmp_path_factory):
    live = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    home = tmp_path_factory.mktemp("home")
    runtime = tmp_path_factory.mktemp("runtime")
    runtime.chmod(0o700)
    daemon = subprocess.Popen(
        ["dbus-daemon", "--session", "--print-address", "--nofork"], stdout=subprocess.PIPE, text=True
    )
    address = daemon.stdout.readline().strip()
    if not address or (address == live and not os.environ.get("PLASMA_ASSIST_ALLOW_SESSION_BUS")):
        daemon.kill()
        pytest.exit("could not start a private D-Bus session bus", returncode=3)
    saved = dict(os.environ)
    os.environ.update(
        DBUS_SESSION_BUS_ADDRESS=address,
        HOME=str(home),
        XDG_RUNTIME_DIR=str(runtime),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / ".local" / "share"),
        XDG_CACHE_HOME=str(home / ".cache"),
        XDG_STATE_HOME=str(home / ".local" / "state"),
        PATH=f"{STUBS}{os.pathsep}{os.environ.get('PATH', '')}",
        QT_QPA_PLATFORM="offscreen",
    )
    for name in ("WAYLAND_DISPLAY", "DISPLAY"):
        os.environ.pop(name, None)
    yield address
    daemon.terminate()
    daemon.wait()
    os.environ.clear()
    os.environ.update(saved)
