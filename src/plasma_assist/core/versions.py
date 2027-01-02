"""Release versions: which of two is newer, and which tag the latest-release redirect names."""

import contextlib
import re
from typing import Any

REPOSITORY = "Plasma-Bigscreen-Suite/plasma-assist"
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.]+))?")
_TAG_PAGE = re.compile(rf"https://github\.com/{re.escape(REPOSITORY)}/releases/tag/(v?[0-9A-Za-z.+-]+)")


def _key(version: str) -> tuple:
    match = _VERSION.fullmatch(version.removeprefix("v"))
    if match is None:
        raise ValueError(f"not a release version: {version!r}")
    major, minor, patch, pre = match.groups()
    numbers = (int(major), int(minor), int(patch))
    if pre is None:
        return (numbers, 1, ())
    # A pre-release comes before its release; its parts compare as numbers when they are numbers.
    parts = tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in pre.split("."))
    return (numbers, 0, parts)


def newer(one: str, other: str) -> bool:
    """Whether version `one` comes after version `other` ("v" prefixes allowed)."""
    return _key(one) > _key(other)


def unsolved(problem: Any, installed: str) -> dict[str, Any] | None:
    """What the update record says went wrong with a release (update.status), unless that release or a later
    one is installed by now, by hand."""
    with contextlib.suppress(KeyError, TypeError, ValueError, AttributeError):
        if newer(problem["version"], installed):
            return problem
    return None


def tag_of(redirect_url: str) -> str:
    """The tag at the end of the address the latest-release page redirected to."""
    match = _TAG_PAGE.fullmatch(redirect_url)
    if match is None:
        raise ValueError("the latest release page did not lead to a release")
    tag = match.group(1)
    _key(tag)
    return tag
