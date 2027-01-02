"""The nightly update (`plasma-assist update`, run by plasma-assist-update.timer).

Find the latest release; when it is newer and not known to be bad, download it, check every file
against its SHA256SUMS, and stage it beside the running release with the release's own installer.
Switch to it only while the assistant is idle; restart the service and wait until it reports the
new version. When it does not, switch back, remember the version as bad and never try it again.

A release that is staged but not switched to (the assistant was busy, or the switch failed before
it started) is remembered in state/update.json with what the last run did. The next run switches to
it, even without the network; the service starts a run after the session starts, after the
computer wakes and when the assistant is idle again (see service.py), so it waits for no night.

The overlay and the settings window are compiled. The installer reads whether the release's fit this
computer and builds them from the source when not; a release that would take away programs that work is
not installed, and the record says why. At night that is no failure, which systemd would repeat within
minutes. One whose build failed is not built again every night: only when the person asks, or when a newer
release is there. One that lacked something to build with is not even downloaded again, until something
was installed here (adapters/tools.py) or the person asks.

A release that was found and not installed is also in the record by itself (`problem`), for the warning in
the settings window, until an update succeeds. A release page that cannot be reached is no such problem,
and changes nothing about one.

Every side effect is passed in, so the steps can be tested without a network or a service.
"""

import contextlib
import datetime
import hashlib
import json
import os
import platform
import shutil
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from typing import Any

from .adapters import tools
from .core.versions import REPOSITORY, newer, tag_of

LATEST = f"https://github.com/{REPOSITORY}/releases/latest"
DOWNLOAD = f"https://github.com/{REPOSITORY}/releases/download"
UNIT = "plasma-assist.service"
UPDATE_UNIT = "plasma-assist-update.service"
TIMER = "plasma-assist-update.timer"
SERVICES = "services.json"  # written by activate.sh where systemd does not run the services
POLL = 5.0
SUITE_WAIT = 60.0  # for one answer of bigscreen-suite
STATUS = Path("state") / "update.json"
# install.sh's exit status when the release's libraries have no build for this computer. It has also
# written "vX.Y.Z no-build" into state/bad-versions, so the release is not downloaded every night.
NO_BUILD = 3
# install.sh's exit status when the release's programs cannot be had here and working ones would be lost.
NO_PROGRAMS = 4
# What install.sh writes when it could not build the programs of a release: its version, and why.
FAILED_BUILD = Path("state") / "build-failed"
# A release whose programs could not be built for want of a tool or a development package: its version,
# what was here then (tools.fingerprint), and the reason.
MISSING_TOOLS = Path("state") / "missing-tools"
# What is said of a release that is tried again by itself.
AGAIN = "It is tried again at the next check, or when you choose Update now."


class UpdateError(Exception):
    """The update did not happen; the message says why and what is running. `kind` and `details` (what went
    wrong and what to do; the message and AGAIN when empty) are what the record says of the release."""

    def __init__(self, message: str, kind: str = "install", details: str = "") -> None:
        super().__init__(message)
        self.kind = kind
        self.details = details or f"{message}. {AGAIN}"


class NoPrograms(UpdateError):
    """The release would take away programs that work, and its own cannot be had here (`reason`)."""

    def __init__(self, message: str, reason: str) -> None:
        super().__init__(message, "programs", reason)
        self.reason = reason


def no_build(version: str, installed: str) -> str:
    """What is wrong, and what to do about it."""
    computer = f"{platform.machine()} {platform.architecture()[0]}, Python {platform.python_version()}"
    return (
        f"Plasma Assist {version} has no build for this computer ({computer}); staying on {installed}. "
        "It needs a 64-bit Intel or AMD, ARM or RISC-V system and Python 3.12 to 3.15. "
        "A later release that has a build is installed by itself."
    )


def no_programs(version: str, installed: str, reason: str) -> str:
    return f"Plasma Assist {version} cannot be installed here; staying on {installed}: {reason}"


def assets(version: str) -> tuple[str, str, str]:
    """The files of a release that are installed: wheel, overlay, source. There is a compiled overlay
    for x86_64 only: elsewhere its name is empty, and install.sh builds it from the source."""
    return (
        f"plasma_assist-{version}-py3-none-any.whl",
        f"plasma-assist-{version}-x86_64.tar.gz" if platform.machine() == "x86_64" else "",
        f"plasma-assist-{version}-source.tar.gz",
    )


def first_line(path: Path) -> str:
    try:
        return path.read_text(errors="replace").partition("\n")[0].strip()
    except OSError:
        return ""


def failed_build(data: Path, version: str) -> str:
    """Why the programs of this release could not be built here; empty when they were not tried."""
    try:
        failed, _, reason = (data / FAILED_BUILD).read_text(errors="replace").partition("\n")
    except OSError:
        return ""
    return (reason.strip() or "building its programs failed.") if failed.strip() == version else ""


def missing_tools(data: Path, version: str, here: str) -> str:
    """What this release lacked when it was last tried, if nothing has changed here since; else empty."""
    try:
        lines = (data / MISSING_TOOLS).read_text(errors="replace").splitlines()
    except OSError:
        return ""
    return lines[2] if len(lines) == 3 and lines[:2] == [version, here] else ""


def forget_failed_build(data: Path) -> None:
    """The person asks: what could not be built is tried again."""
    (data / FAILED_BUILD).unlink(missing_ok=True)
    (data / MISSING_TOOLS).unlink(missing_ok=True)


def programs(data: Path, version: str) -> str:
    """What is special about the programs of an installed release, as install.sh wrote it down."""
    about = data / "releases" / version / "share" / "plasma-assist"
    if built := first_line(about / "BUILT_HERE"):
        return f" Its overlay was built here ({built})."
    if lacking := first_line(about / "NO_OVERLAY"):
        return f" It works by voice without visuals ({lacking}); run its installer again to have them."
    return ""


def described(data: Path) -> bool:
    """Whether something else than systemd runs the services of this installation, or nothing."""
    return (data / SERVICES).is_file()


def suite_command() -> str:
    """Where the suite puts its command, and nowhere else."""
    return str(Path.home() / ".local" / "bin" / "bigscreen-suite")


def manager(data: Path, runner: Callable[..., CompletedProcess]) -> list[str] | None:
    """What to put before `restart plasma-assist.service`; None when nothing here restarts it. Raises
    UpdateError when what did run it does not know it."""
    if not described(data):
        systemctl = ["systemctl", "--user"]
        if runner([*systemctl, "cat", UNIT], capture_output=True).returncode != 0:
            raise UpdateError(f"{UNIT} is not installed as a user unit; nothing was switched", "services")
        return systemctl
    suite = [suite_command(), "service"]
    with contextlib.suppress(OSError, TimeoutExpired):
        # 0: it is up, 3: it is not.
        if runner([*suite, "status", UNIT], capture_output=True, timeout=SUITE_WAIT).returncode in (0, 3):
            return suite
    with contextlib.suppress(OSError, ValueError, AttributeError):
        if json.loads((data / SERVICES).read_text()).get("backend") == "none":
            return None
    raise UpdateError(f"bigscreen-suite does not answer for {UNIT}; nothing was switched", "services")


def verify(folder: Path, names: tuple[str, ...]) -> None:
    """Each of `names` is listed in folder/SHA256SUMS and has that checksum."""
    sums: dict[str, str] = {}
    for line in (folder / "SHA256SUMS").read_text().splitlines():
        digest, _, name = line.partition("  ")
        sums[name.strip()] = digest.strip().lower()
    for name in names:
        if name not in sums:
            raise UpdateError(f"the release's SHA256SUMS does not list {name}", "verification")
        digest = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        if digest != sums[name]:
            raise UpdateError(f"{name} does not match the release's SHA256SUMS", "verification")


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
    nightly: bool = False,
    clock: Callable[[], float] = time.time,
    surroundings: Callable[[], str] = tools.fingerprint,
) -> str:
    """ "current", "updated", "deferred" or "skipped-bad". Raises UpdateError, after going back to
    the old release when the new one was switched to and is unhealthy. What happened is recorded
    for status().

    `call` sends one request to the service and returns its reply, or None when nothing answers.
    `nightly`: nobody asked for this run. `surroundings`: what there is here to build with."""
    said: list[str] = []
    staged: list[str] = []  # the version staged and not switched to, once known
    found: dict[str, Any] = {}  # the newer release, and what went wrong with it: as in `problem`

    def tell(text: str) -> None:
        said.append(text)
        say(text)

    def record(result: str, message: str, reason: str | None, problem: dict[str, Any] | None) -> None:
        checked = datetime.datetime.fromtimestamp(clock(), datetime.UTC).isoformat(timespec="seconds")
        waiting = {"version": staged[0], "reason": reason} if staged and reason else None
        path = data / STATUS
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"staged": waiting, "checked": checked, "result": result, "message": message,
                           "problem": problem})  # fmt: skip
        path.with_suffix(".tmp").write_text(text + "\n")
        path.with_suffix(".tmp").replace(path)

    previous = status(data)
    try:
        result = _run(installed, latest, fetch, runner, call, data, sleep, tell, idle_wait, health_wait,
                      previous, staged, found, nightly, surroundings)  # fmt: skip
    except UpdateError as error:
        if found:
            found.update(kind=error.kind, details=error.details)
        # Without a release nothing was tried: what was wrong with the last one still is.
        record("failed", str(error), "failed", found or previous["problem"])
        raise
    record(result, said[-1], "busy" if result == "deferred" else None, found if "kind" in found else None)
    return result


def status(data: Path) -> dict[str, Any]:
    """What the last run did: {"staged": {"version", "reason": "busy" or "failed"} or None,
    "checked": ISO time, "result", "message", "problem"}; None for what is not known.

    "problem": None, or the newer release that was not installed: {"version", "kind", "details"}. Kinds:
    "programs" (its compiled programs do not run here and cannot be built), "build" (building them failed),
    "no-build" (its libraries have no build for this computer), "download", "verification" (checksums),
    "install" (its installer failed), "services" (nothing here restarts the service), "unhealthy" (it did
    not work and was taken back)."""
    known: dict[str, Any] = dict.fromkeys(("staged", "checked", "result", "message", "problem"))
    try:
        saved = json.loads((data / STATUS).read_text())
    except (OSError, ValueError):
        return known
    if isinstance(saved, dict):
        known.update({key: saved.get(key) for key in known})
    return known


def _run(
    installed: str,
    latest: Callable[[], str],
    fetch: Callable[[str, Path], None],
    runner: Callable[..., CompletedProcess],
    call: Callable[[dict[str, Any]], dict[str, Any] | None],
    data: Path,
    sleep: Callable[[float], None],
    say: Callable[[str], None],
    idle_wait: float,
    health_wait: float,
    previous: dict[str, Any],
    staged: list[str],
    found: dict[str, Any],
    nightly: bool,
    surroundings: Callable[[], str],
) -> str:
    bad = data / "state" / "bad-versions"
    marks = bad.read_text() if bad.exists() else ""
    known_bad = marks.split()
    try:
        page = latest()
    except OSError as error:
        # Offline (the network is often not up right after the computer starts or wakes): a
        # release staged before is still switched to.
        waiting = previous["staged"]["version"] if isinstance(previous["staged"], dict) else None
        if not (
            isinstance(waiting, str)
            and newer(waiting, installed)
            and f"v{waiting}" not in known_bad
            and (data / "releases" / waiting).is_dir()
        ):
            raise UpdateError(f"cannot reach the release page ({type(error).__name__})") from None
        say(f"Cannot reach the release page; switching to the staged {waiting}.")
        tag = f"v{waiting}"
    else:
        try:
            tag = tag_of(page)
        except ValueError as error:
            raise UpdateError(str(error)) from None
    version = tag.removeprefix("v")
    if not newer(version, installed):
        say(f"Plasma Assist {installed} is the latest release.{programs(data, installed)}")
        return "current"
    found["version"] = version
    if f"{tag} no-build" in marks.splitlines():
        say(no_build(version, installed))
        found.update(kind="no-build", details=no_build(version, installed))
        return "skipped-bad"
    if tag in known_bad:
        # Only what went wrong here: the person may have put it on the list (README.md).
        before = previous["problem"]
        if isinstance(before, dict) and (before.get("version"), before.get("kind")) == (version, "unhealthy"):
            found.update(before)
        say(f"Plasma Assist {tag} failed here before; staying on {installed}.")
        return "skipped-bad"

    release = data / "releases" / version
    if release.is_dir():
        say(f"Plasma Assist {version} is already staged.")
    else:
        here = surroundings()
        failed = failed_build(data, version)
        if nightly and (reason := failed or missing_tools(data, version, here)):
            say(no_programs(version, installed, reason))
            found.update(kind="build" if failed else "programs", details=reason)
            return "skipped-bad"
        try:
            stage(tag, version, fetch=fetch, runner=runner, data=data, say=say, installed=installed,
                  nightly=nightly)  # fmt: skip
        except NoPrograms as error:
            if failed := failed_build(data, version):
                error.kind, error.details = "build", failed
            else:
                record = data / MISSING_TOOLS
                record.parent.mkdir(parents=True, exist_ok=True)
                record.write_text(f"{version}\n{here}\n{error.reason}\n")
            if not nightly:
                raise
            # Nobody waits for it, and trying again in five minutes changes nothing.
            say(str(error))
            found.update(kind=error.kind, details=error.details)
            return "skipped-bad"
        (data / MISSING_TOOLS).unlink(missing_ok=True)
    staged.append(version)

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

    services = manager(data, runner)
    old = Path(os.readlink(data / "current"))

    def switch(to: Path, expected: str) -> bool:
        activate = to / "share" / "plasma-assist" / "packaging" / "activate.sh"
        if runner(["sh", str(activate), str(to)]).returncode != 0:
            return False
        if not running or services is None:
            return True
        with contextlib.suppress(TimeoutExpired):  # then it does not answer either
            runner([*services, "restart", UNIT], **({"timeout": SUITE_WAIT} if described(data) else {}))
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
        staged.clear()
        later = " It runs when the assistant is started again." if running and services is None else ""
        say(f"Updated Plasma Assist from {installed} to {version}.{later}{programs(data, version)}")
        return "updated"

    staged.clear()
    healthy_again = switch(old, installed)
    bad.parent.mkdir(parents=True, exist_ok=True)
    with bad.open("a") as file:
        file.write(f"{tag}\n")
    shutil.rmtree(release, ignore_errors=True)
    what = f"{tag} was unhealthy; switched back to {installed}"
    if not healthy_again:
        what += ", which did not report healthy either"
    raise UpdateError(
        what, "unhealthy", f"{what}. It is not tried again; a later release is installed by itself."
    )


def stage(
    tag: str,
    version: str,
    *,
    fetch: Callable[[str, Path], None],
    runner: Callable[..., CompletedProcess],
    data: Path,
    say: Callable[[str], None],
    installed: str,
    nightly: bool = False,
) -> None:
    """Download and check the release, and let its installer prepare it under releases/."""
    data.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="update.", dir=data))
    try:
        wheel, overlay, source = assets(version)
        names = tuple(name for name in (wheel, overlay, source) if name)
        say(f"Downloading Plasma Assist {version}")
        for name in ("SHA256SUMS", *names):
            try:
                fetch(f"{DOWNLOAD}/{tag}/{name}", work / name)
            except OSError as error:
                raise UpdateError(f"cannot download {name} ({type(error).__name__})", "download") from None
        verify(work, names)
        with tarfile.open(work / source) as archive:
            archive.extractall(work / "source", filter="data")
        installer = work / "source" / f"plasma-assist-{version}" / "packaging" / "install.sh"
        if not installer.is_file():
            raise UpdateError(f"{source} has no packaging/install.sh")
        command = ["sh", str(installer), "--wheel", str(work / wheel), "--overlay",
                   str(work / overlay) if overlay else ""]  # fmt: skip
        report = work / "report"
        told = {"PLASMA_ASSIST_REPORT": str(report), **({"PLASMA_ASSIST_NIGHTLY": "1"} if nightly else {})}
        code = runner([*command, "--stage-only"], env={**os.environ, **told}).returncode
        if code != 0:
            shutil.rmtree(data / "releases" / f"{version}.new", ignore_errors=True)
            shutil.rmtree(data / "releases" / version, ignore_errors=True)
            if code == NO_BUILD:
                message = no_build(version, installed)
                raise UpdateError(message, "no-build", message)
            if code == NO_PROGRAMS and (reason := first_line(report)):
                raise NoPrograms(no_programs(version, installed, reason), reason)
            raise UpdateError(f"the installer of {version} failed; nothing was switched")
    finally:
        shutil.rmtree(work, ignore_errors=True)
