"""What may be written to the log.

URLs lose their user-info, query and fragment, and any path segment that looks like a token (long
runs of letters and digits, as in `/api/tts_proxy/<token>.mp3`). Secrets known to the program are
replaced wherever they appear."""

import re
from collections.abc import Iterable
from urllib.parse import urlsplit, urlunsplit

TOKENISH = re.compile(r"[A-Za-z0-9_\-]{16,}")
HIDDEN = "…"


def url(text: str) -> str:
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return HIDDEN
    if ":" in host:
        host = f"[{host}]"
    if port:
        host = f"{host}:{port}"
    path = "/".join(TOKENISH.sub(HIDDEN, segment) for segment in parts.path.split("/"))
    return urlunsplit((parts.scheme, host, path, "", ""))


def secrets(text: str, known: Iterable[str]) -> str:
    """`text` with every secret in `known` (at least 8 characters long) replaced."""
    for secret in known:
        if secret and len(secret) >= 8:
            text = text.replace(secret, HIDDEN)
    return text
