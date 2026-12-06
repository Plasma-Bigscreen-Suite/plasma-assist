"""The Home Assistant address and token: what is accepted, without touching the file system.

The policy on plain (unencrypted) connections, decided once for the whole program:

- `https://` is always accepted, and its certificate is always verified.
- `http://` is accepted only for a Home Assistant inside the home: an address in a loopback,
  private (RFC 1918), link-local, unique-local or shared range. A name is accepted when every
  address it resolves to is such an address; the service checks that on every connection, so a
  name that later points outside the home is refused. `plasma-assist setup` and the log warn on
  every plain connection, because the token and the microphone audio cross the network readable.
- Nothing else: no user-info in the URL, no query, no fragment, no other scheme.
"""

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlsplit

MIN_TOKEN, MAX_TOKEN = 32, 1024
PLAIN_WARNING = (
    "the connection to Home Assistant is not encrypted (http://): the token and the microphone "
    "audio cross your network readable. Use https:// if Home Assistant offers it."
)


class Invalid(ValueError):
    """An address or token that is refused; the text says why."""


@dataclass(frozen=True)
class Target:
    """Where Home Assistant is: `base` is the URL without a trailing slash."""

    base: str
    host: str
    plain: bool

    @property
    def websocket(self) -> str:
        scheme = "ws" if self.plain else "wss"
        return f"{scheme}://{self.base.split('://', 1)[1]}/api/websocket"


def private(address: str) -> bool:
    """Whether `address` (an IP address) is inside the home or this computer."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    shared = ipaddress.ip_network("100.64.0.0/10")
    return ip.is_loopback or ip.is_private or ip.is_link_local or (ip.version == 4 and ip in shared)


def target(text: object) -> Target:
    """The Home Assistant address in `text`, or Invalid."""
    if not isinstance(text, str) or not 1 <= len(text) <= 2048:
        raise Invalid("the address must be text of 1 to 2048 characters")
    try:
        parts = urlsplit(text.strip())
        port = parts.port
    except ValueError:
        raise Invalid("the address is not a valid URL") from None
    if parts.scheme not in ("http", "https"):
        raise Invalid("the address must start with https:// (or http:// inside your home)")
    if parts.username is not None or parts.password is not None:
        raise Invalid("the address must not contain a user name or password")
    if parts.query or parts.fragment:
        raise Invalid("the address must not have a query (?) or fragment (#)")
    host = parts.hostname
    if not host:
        raise Invalid("the address has no host")
    plain = parts.scheme == "http"
    if plain and is_ip(host) and not private(host):
        raise Invalid("http:// is accepted only for an address inside your home; use https://")
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    path = parts.path.rstrip("/")
    return Target(f"{parts.scheme}://{netloc}{path}", host, plain)


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


def plain_allowed(addresses: list[str]) -> bool:
    """Whether a plain connection may go to a host that resolved to `addresses`."""
    return bool(addresses) and all(private(address) for address in addresses)


def token(text: object) -> str:
    """The long-lived access token in `text`, or Invalid. Never echoed back."""
    if not isinstance(text, str):
        raise Invalid("the token must be text")
    value = text.strip()
    if not MIN_TOKEN <= len(value) <= MAX_TOKEN:
        raise Invalid(f"a long-lived access token is {MIN_TOKEN} to {MAX_TOKEN} characters long")
    if not value.isascii() or not value.isprintable() or " " in value:
        raise Invalid("the token may contain only printable ASCII characters without spaces")
    return value
