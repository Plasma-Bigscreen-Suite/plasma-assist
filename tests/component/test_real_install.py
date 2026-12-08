"""install.sh for real: a real venv from this checkout in a throwaway home, then the installed
programs run through the launcher after the release folder was renamed into place, and the
installed service starts on the private bus. Only systemctl, xdg-mime and update-desktop-database
are stand-ins (the real ones would reach the user's session); the overlay is a stand-in that passes
its self-test, so nothing is built and nothing is shown. Needs the network for the packages."""

import os
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
STUB = ROOT / "tests" / "fixtures" / "install" / "stub-tool.sh"
AUDIO_STUBS = ROOT / "tests" / "fixtures" / "bin"
TOOLS = (
    "sh", "sed", "grep", "head", "tail", "basename", "dirname", "readlink", "ln", "mv", "cp", "rm",
    "mkdir", "mktemp", "tar", "gzip", "chmod", "cat", "printf", "echo", "env", "true", "touch", "ls",
    "uname", "id", "cut", "tr", "find", "sort", "wc", "expr", "test", "[", "which", "cc", "gcc",
)  # fmt: skip
UV = shutil.which("uv") or (
    str(Path.home() / ".local/bin/uv") if (Path.home() / ".local/bin/uv").exists() else None
)


def base_python() -> str:
    return getattr(sys, "_base_executable", sys.executable)


def install(tmp_path: Path, with_uv: bool) -> tuple[subprocess.CompletedProcess, dict[str, str], Path]:
    home = tmp_path / "home"
    tools = tmp_path / "tools"
    for folder in (home, tools):
        folder.mkdir()
    for tool in ("systemctl", "xdg-mime", "update-desktop-database"):
        shutil.copy(STUB, tools / tool)
        (tools / tool).chmod(0o755)
    for tool in TOOLS:
        found = shutil.which(tool)
        if found:
            (tools / tool).symlink_to(found)
    (tools / "python3").symlink_to(base_python())
    if with_uv:
        (tools / "uv").symlink_to(UV)
    overlay = tmp_path / "overlay"
    (overlay / "bin").mkdir(parents=True)
    (overlay / "bin" / "plasma-assist-overlay").write_text("#!/bin/sh\nexit 0\n")
    (overlay / "bin" / "plasma-assist-overlay").chmod(0o755)
    archive = tmp_path / "overlay.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(overlay / "bin", arcname="./bin")
    env = {
        "HOME": str(home),
        "PATH": str(tools),
        "STUB_LOG": str(tmp_path / "calls.log"),
        "TMPDIR": str(tmp_path),
    }
    # Dependency downloads use the same proxy and CA trust as the invoking test runner.
    for name in (
        "UV_CACHE_DIR",
        "PIP_CACHE_DIR",
        "UV_PYTHON_INSTALL_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
    ):
        if name in os.environ:
            env[name] = os.environ[name]
    installer = str(ROOT / "packaging/install.sh")
    # umask 002, as on the television: what the installer creates must not depend on it.
    result = subprocess.run(
        ["sh", "-c", 'umask 002 && exec sh "$0" "$@"', installer, "--overlay", str(archive), "--no-start"],
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    return result, env, home


@pytest.mark.parametrize(
    "with_uv",
    [False, pytest.param(True, marks=pytest.mark.skipif(UV is None, reason="uv is not installed"))],
    ids=["venv", "uv"],
)
def test_the_installed_programs_run_after_the_switch(tmp_path, with_uv):
    result, env, home = install(tmp_path, with_uv)
    assert result.returncode == 0, result.stdout + result.stderr
    data = home / ".local" / "share" / "plasma-assist"
    release = Path(os.readlink(data / "current"))
    assert not release.name.endswith(".new") and release.is_dir()
    assert not list((data / "releases").glob("*.new"))
    config = home / ".config" / "plasma-assist"
    assert config.stat().st_mode & 0o777 == 0o700

    # Through the launcher, as a person types it.
    version = subprocess.run(
        [str(home / ".local" / "bin" / "plasma-assist"), "version"],
        env=env, capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip
    assert version.returncode == 0, version.stderr
    assert version.stdout.strip() == release.name

    # The service, as the unit starts it, on this test's private bus.
    log = tmp_path / "voice.log"
    service_env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
        "PATH": f"{AUDIO_STUBS}{os.pathsep}{os.environ['PATH']}",
        "PLASMA_ASSIST_OVERLAY": str(release / "bin" / "plasma-assist-overlay"),
        "STUB_PW_STATE": str(tmp_path / "pw.json"),
    }
    (tmp_path / "pw.json").write_text('{"volumes": {}, "nodes": [], "sources": []}')
    with log.open("wb") as output:
        voice = subprocess.Popen(
            [str(data / "current" / "venv" / "bin" / "plasma-assist-voice")],
            env=service_env, stderr=output, stdout=output,
        )  # fmt: skip
    try:
        deadline = time.monotonic() + 60
        while "is running" not in log.read_text(errors="replace"):
            assert voice.poll() is None, log.read_text(errors="replace")
            assert time.monotonic() < deadline, log.read_text(errors="replace")
            time.sleep(0.2)
    finally:
        voice.send_signal(signal.SIGTERM)
        code = voice.wait(30)
    assert code == 0, log.read_text(errors="replace")
