import pytest

from plasma_assist.core.protocol import Refusal
from plasma_assist.core.urls import request


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("plasma-assist://activate", {"command": "activate"}),
        ("PLASMA-ASSIST://activate", {"command": "activate"}),
        ("plasma-assist://cancel", {"command": "cancel"}),
        ("plasma-assist://mute", {"command": "set_muted", "muted": True}),
        ("plasma-assist://unmute", {"command": "set_muted", "muted": False}),
        ("plasma-assist://wake-word/on", {"command": "set_wake_word", "enabled": True}),
        ("plasma-assist://wake-word/off", {"command": "set_wake_word", "enabled": False}),
    ],
)
def test_good_links(url, expected):
    assert request(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "plasma-assist://activate?source=remote",
        "plasma-assist://activate?",
        "plasma-assist://activate#now",
        "plasma-assist://user@activate",
        "plasma-assist://activate:80",
        "plasma-assist://activate/now",
        "plasma-assist://activate/",
        "plasma-assist://wake-word",
        "plasma-assist://wake-word/maybe",
        "plasma-assist://shutdown",
        "plasma-glance://activate",
        "https://activate",
        "plasma-assist:activate",
        "plasma-assist://activate\n",
        "plasma-assist://aktivér",
        "plasma-assist://activate" + "/x" * 1536,
        "",
        None,
    ],
)
def test_everything_else_is_refused(url):
    with pytest.raises(Refusal) as refused:
        request(url)
    assert refused.value.code == "invalid_request"
