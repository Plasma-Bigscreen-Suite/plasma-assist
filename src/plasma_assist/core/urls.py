"""plasma-assist:// links. A link carries no more than an `Execute` request may, and much less:

    plasma-assist://activate      plasma-assist://cancel
    plasma-assist://mute          plasma-assist://unmute
    plasma-assist://wake-word/on  plasma-assist://wake-word/off

Nothing else is accepted: no query, fragment, user-info, port or further segment. An activation by
link says no `source`.
"""

from typing import Any
from urllib.parse import urlsplit

from .protocol import Refusal

SCHEME = "plasma-assist"
MAX_LENGTH = 2048

ACTIONS: dict[tuple[str, str], dict[str, Any]] = {
    ("activate", ""): {"command": "activate"},
    ("cancel", ""): {"command": "cancel"},
    ("mute", ""): {"command": "set_muted", "muted": True},
    ("unmute", ""): {"command": "set_muted", "muted": False},
    ("wake-word", "/on"): {"command": "set_wake_word", "enabled": True},
    ("wake-word", "/off"): {"command": "set_wake_word", "enabled": False},
}


def request(url: object) -> dict[str, Any]:
    """The request (without an id) that `url` stands for, or Refusal."""
    if not isinstance(url, str) or not 1 <= len(url) <= MAX_LENGTH:
        raise Refusal("invalid_request", f"a {SCHEME} link is 1 to {MAX_LENGTH} characters long")
    if not url.isascii() or not url.isprintable() or "?" in url or "#" in url:
        raise Refusal("invalid_request", "the link may not have a query, a fragment or unusual characters")
    parts = urlsplit(url)
    if parts.scheme.lower() != SCHEME:
        raise Refusal("invalid_request", f"not a {SCHEME}: link")
    if "@" in parts.netloc or ":" in parts.netloc:
        raise Refusal("invalid_request", "the link may not have a user or a port")
    action = ACTIONS.get((parts.netloc.lower(), parts.path))
    if action is None:
        raise Refusal("invalid_request", "unknown link; see plasma-assist --help")
    return dict(action)
