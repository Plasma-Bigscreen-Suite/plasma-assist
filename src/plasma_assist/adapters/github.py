"""The two requests the updater makes to the release pages, with the standard library and its
default TLS checks."""

import urllib.request
from pathlib import Path

TIMEOUT = 60.0
LARGEST = 256 * 1024 * 1024  # the overlay tarball is a few MiB; a wheel far less


def latest(url: str) -> str:
    """Where the latest-release page redirects to."""
    with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
        return response.geturl()


def fetch(url: str, path: Path) -> None:
    """Download `url` into `path`; refuse anything larger than LARGEST."""
    with urllib.request.urlopen(url, timeout=TIMEOUT) as response, path.open("wb") as file:
        size = 0
        while chunk := response.read(64 * 1024):
            size += len(chunk)
            if size > LARGEST:
                raise OSError(f"{url} is larger than {LARGEST} bytes")
            file.write(chunk)
