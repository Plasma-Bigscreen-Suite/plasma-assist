import pytest

from plasma_assist.core import credentials, redact
from plasma_assist.core.credentials import Invalid, Target


def test_redact_url():
    assert (
        redact.url("http://user:pw@ha.local:8123/api/tts_proxy/abcdefghijklmnopqrstu.mp3?token=x#f")
        == "http://ha.local:8123/api/tts_proxy/….mp3"
    )
    assert redact.url("https://[fd00::1]/api/websocket") == "https://[fd00::1]/api/websocket"
    assert redact.url("https://[fd00::1]:8443/") == "https://[fd00::1]:8443/"
    assert redact.url("http://[bad") == redact.HIDDEN
    assert redact.url("http://h:99999/") == redact.HIDDEN


def test_redact_secrets():
    text = "token abcdefgh123 and short"
    assert redact.secrets(text, ["abcdefgh123", "short", ""]) == "token … and short"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://ha.example.org", Target("https://ha.example.org", "ha.example.org", False)),
        ("https://ha.example.org:8443/", Target("https://ha.example.org:8443", "ha.example.org", False)),
        (" http://192.168.1.5:8123 ", Target("http://192.168.1.5:8123", "192.168.1.5", True)),
        (
            "http://homeassistant.local:8123",
            Target("http://homeassistant.local:8123", "homeassistant.local", True),
        ),
        ("http://[fd00::5]:8123/ha/", Target("http://[fd00::5]:8123/ha", "fd00::5", True)),
        ("http://127.0.0.1", Target("http://127.0.0.1", "127.0.0.1", True)),
        ("http://100.70.1.2", Target("http://100.70.1.2", "100.70.1.2", True)),
    ],
)
def test_target_accepts(text, expected):
    assert credentials.target(text) == expected


def test_websocket_address():
    assert credentials.target("https://h:8443/x").websocket == "wss://h:8443/x/api/websocket"
    assert credentials.target("http://10.0.0.2:8123").websocket == "ws://10.0.0.2:8123/api/websocket"


@pytest.mark.parametrize(
    ("text", "words"),
    [
        (5, "text of 1 to 2048"),
        ("", "text of 1 to 2048"),
        ("http://[bad", "not a valid URL"),
        ("ftp://ha", "must start with https://"),
        ("ha.local:8123", "must start with https://"),
        ("https://me:pw@ha", "user name or password"),
        ("https://ha/?x=1", "query"),
        ("https://ha/#x", "query"),
        ("https://", "no host"),
        ("http://8.8.8.8:8123", "inside your home"),
    ],
)
def test_target_refuses(text, words):
    with pytest.raises(Invalid) as caught:
        credentials.target(text)
    assert words in str(caught.value)


def test_private_addresses():
    assert credentials.private("10.1.2.3")
    assert credentials.private("::1")
    assert credentials.private("fe80::1%eth0")
    assert credentials.private("::ffff:192.168.0.2")
    assert not credentials.private("::ffff:8.8.8.8")
    assert not credentials.private("1.1.1.1")
    assert not credentials.private("not an address")
    assert credentials.plain_allowed(["192.168.0.2", "fd00::2"])
    assert not credentials.plain_allowed(["192.168.0.2", "8.8.8.8"])
    assert not credentials.plain_allowed([])


def test_token():
    good = "eyJ" + "a" * 100
    assert credentials.token(f"  {good}\n") == good
    for bad, words in ((None, "must be text"), ("short", "32 to 1024"), ("x" * 40 + " y", "printable")):
        with pytest.raises(Invalid) as caught:
            credentials.token(bad)
        assert words in str(caught.value)
    with pytest.raises(Invalid):
        credentials.token("é" * 40)
