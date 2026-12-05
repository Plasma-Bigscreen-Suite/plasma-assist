"""The nightly update (`plasma-assist update`, run by plasma-assist-update.timer).

Find the latest release; when it is newer and not known to be bad, download it, check every file
against its SHA256SUMS, and stage it beside the running release with the release's own installer.
Switch to it only while the assistant is idle; restart the service and wait until it reports the
new version. When it does not, switch back, remember the version as bad and never try it again.

Every side effect is passed in, so the steps can be tested without a network or a service.
"""

import hashlib
import os
import shutil
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

from .core.versions import REPOSITORY, newer, tag_of

LATEST = f"https://github.com/{REPOSITORY}/releases/latest"
DOWNLOAD = f"https://github.com/{REPOSITORY}/releases/download"
UNIT = "plasma-assist.service"
POLL = 5.0


class UpdateError(Exception):
    """The update did not happen; the message says why and what is running."""


def assets(version: str) -> tuple[str, str, str]:
    """The files of a release that are installed: wheel, overlay, source."""
    return (
        f"plasma_assist-{version}-py3-none-any.whl",
        f"plasma-assist-{version}-x86_64.tar.gz",
        f"plasma-assist-{version}-source.tar.gz",
    )


def verify(folder: Path, names: tuple[str, ...]) -> None:
    """Each of `names` is listed in folder/SHA256SUMS and has that checksum."""
    sums: dict[str, str] = {}
    for line in (folder / "SHA256SUMS").read_text().splitlines():
        digest, _, name = line.partition("  ")
        sums[name.strip()] = digest.strip().lower()
    for name in names:
        if name not in sums:
            raise UpdateError(f"the release's SHA256SUMS does not list {name}")
        digest = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        if digest != sums[name]:
            raise UpdateError(f"{name} does not match the release's SHA256SUMS")


def run(
    *,
    installed: str,
    latest: Callable[[], str],
    fetch: Callable[[str, Path], None],
    runner: Callable[..., CompletedProcess],
    call: Callable[[dict[str, Any]], dict[str, Any] | None],
    data: Path,
    sleep: Callable[[float], None],
    say: Callable[[str], None],
    idle_wait: float = 1800.0,
    health_wait: float = 30.0,
) -> str:
    """ "current", "updated", "deferred" or "skipped-bad". Raises UpdateError, after going back to
    the old release when the new one was switched to and is unhealthy.

    `call` sends one request to the service and returns its reply, or None when nothing answers."""
    try:
        page = latest()
    except OSError as error:
        raise UpdateError(f"cannot reach the release page ({type(error).__name__})") from None
    try:
        tag = tag_of(page)
    except ValueError as error:
        raise UpdateError(str(error)) from None
    version = tag.removeprefix("v")
    if not newer(version, installed):
        say(f"Plasma Assist {installed} is the latest release.")
        return "current"
    bad = data / "state" / "bad-versions"
    if bad.exists() and tag in bad.read_text().split():
        say(f"Plasma Assist {tag} failed here before; staying on {installed}.")
        return "skipped-bad"

    release = data / "releases" / version
    if release.is_dir():
        say(f"Plasma Assist {version} is already staged.")
    else:
        stage(tag, version, fetch=fetch, runner=runner, data=data, say=say)

    def answer(request: dict[str, Any]) -> dict[str, Any] | None:
        reply = call(request)
        return reply.get("result") if reply and reply.get("ok") else None

    running = answer({"command": "get_state"}) is not None
    waited = 0.0
    while True:
        state = answer({"command": "get_state"})
        if state is None or state.get("state") == "idle":
            break
        if waited >= idle_wait:
            say(f"The assistant was busy; {version} is staged and is switched to on the next run.")
            return "deferred"
        sleep(POLL)
        waited += POLL

    if runner(["systemctl", "--user", "cat", UNIT], capture_output=True).returncode != 0:
        raise UpdateError(f"{UNIT} is not installed as a user unit; nothing was switched")
    old = Path(os.readlink(data / "current"))

    def switch(to: Path, expected: str) -> bool:
        activate = to / "share" / "plasma-assist" / "packaging" / "activate.sh"
        if runner(["sh", str(activate), str(to)]).returncode != 0:
            return False
        if not running:
            return True
        runner(["systemctl", "--user", "restart", UNIT])
        waited = 0.0
        while True:
            state = answer({"command": "get_state"})
            if state is not None and state.get("version") == expected:
                return True
            if waited >= health_wait:
                return False
            sleep(1.0)
            waited += 1.0

    if switch(release, version):
        say(f"Updated Plasma Assist from {installed} to {version}.")
        return "updated"

    healthy_again = switch(old, installed)
    bad.parent.mkdir(parents=True, exist_ok=True)
    with bad.open("a") as file:
        file.write(f"{tag}\n")
    shutil.rmtree(release, ignore_errors=True)
    if not healthy_again:
        raise UpdateError(
            f"{tag} was unhealthy; switched back to {installed}, which did not report healthy either"
        )
    raise UpdateError(f"{tag} was unhealthy; switched back to {installed}")


def stage(
    tag: str,
    version: str,
    *,
    fetch: Callable[[str, Path], None],
    runner: Callable[..., CompletedProcess],
    data: Path,
    say: Callable[[str], None],
) -> None:
    """Download and check the release, and let its installer prepare it under releases/."""
    data.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="update.", dir=data))
    try:
        names = assets(version)
        say(f"Downloading Plasma Assist {version}")
        for name in ("SHA256SUMS", *names):
            try:
                fetch(f"{DOWNLOAD}/{tag}/{name}", work / name)
            except OSError as error:
                raise UpdateError(f"cannot download {name} ({type(error).__name__})") from None
        verify(work, names)
        wheel, overlay, source = names
        with tarfile.open(work / source) as archive:
            archive.extractall(work / "source", filter="data")
        installer = work / "source" / f"plasma-assist-{version}" / "packaging" / "install.sh"
        if not installer.is_file():
            raise UpdateError(f"{source} has no packaging/install.sh")
        command = ["sh", str(installer), "--wheel", str(work / wheel), "--overlay", str(work / overlay)]
        if runner([*command, "--stage-only"]).returncode != 0:
            shutil.rmtree(data / "releases" / f"{version}.new", ignore_errors=True)
            shutil.rmtree(data / "releases" / version, ignore_errors=True)
            raise UpdateError(f"the installer of {version} failed; nothing was switched")
    finally:
        shutil.rmtree(work, ignore_errors=True)
