"""The files in ~/.config/plasma-assist: settings.json, credentials.json and extras.

credentials.json holds the Home Assistant address and long-lived access token. It must be readable
by the owner only (0600, in a 0700 directory); the service refuses to start otherwise (LooseMode).
The token is never logged.
"""

import json
import logging
import os
import stat
from pathlib import Path

from ..core import credentials, settings
from ..core.credentials import Target
from ..core.settings import Settings

log = logging.getLogger(__name__)


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "plasma-assist"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "plasma-assist"


def _write(path: Path, text: str, mode: int) -> None:
    """Write `text` to `path` at once: a reader sees the old file or the new one, never half."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


class SettingsFile:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_dir() / "settings.json"

    def load(self) -> Settings:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Settings()
        except OSError as error:
            return Settings(problems=(f"cannot read the settings ({error.strerror}); using the defaults",))
        try:
            mapping = json.loads(text)
        except ValueError:
            return Settings(problems=("the settings are not valid JSON; using the defaults",))
        return settings.from_mapping(mapping)

    def save(self, value: Settings) -> None:
        _write(self.path, json.dumps(value.to_mapping(), indent=2) + "\n", 0o644)


class LooseMode(Exception):
    """The credentials file or its directory can be read by others."""


class CredentialsFile:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_dir() / "credentials.json"
        self._warned: object = None

    def check(self) -> None:
        """Raise LooseMode if the file or its directory is open to other users."""
        for path, expected in ((self.path.parent, "0700"), (self.path, "0600")):
            try:
                mode = stat.S_IMODE(path.stat().st_mode)
            except FileNotFoundError:
                continue
            if mode & 0o077:
                raise LooseMode(f"{path} has mode {mode:04o}; it must be {expected}")

    def stamp(self) -> object:
        """Changes when the file changes (for the client to notice new credentials)."""
        try:
            status = self.path.stat()
        except OSError:
            return None
        return (status.st_mtime_ns, status.st_size, status.st_ino)

    def load(self) -> tuple[Target, str] | None:
        """The address and token, or None when there are none (or none that can be used)."""
        stamp = self.stamp()
        if stamp is None:
            return None
        try:
            self.check()
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise credentials.Invalid("the file is not a JSON object")
            return credentials.target(data.get("url")), credentials.token(data.get("token"))
        except (OSError, ValueError, LooseMode) as error:
            if self._warned != stamp:
                self._warned = stamp
                # ValueError from json names a position, never the content; Invalid never echoes it.
                reason = "not valid JSON" if isinstance(error, json.JSONDecodeError) else str(error)
                log.warning("the Home Assistant credentials cannot be used: %s", reason)
            return None

    def save(self, url: str, token: str) -> None:
        target = credentials.target(url)
        value = credentials.token(token)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        _write(self.path, json.dumps({"url": target.base, "token": value}) + "\n", 0o600)

    def forget(self) -> None:
        """Remove the address and token (the settings window's "Forget Home Assistant")."""
        self.path.unlink(missing_ok=True)


class ExtrasFile:
    """The optional parts installed with the program (one name per line), kept across updates."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_dir() / "extras"

    def read(self) -> list[str]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        return sorted({line.strip() for line in lines if line.strip()})

    def add(self, name: str) -> None:
        names = sorted({*self.read(), name})
        _write(self.path, "".join(f"{each}\n" for each in names), 0o644)
