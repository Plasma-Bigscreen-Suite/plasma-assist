import json
from dataclasses import replace

import pytest

from plasma_assist.core.protocol import (
    ERROR_CODES,
    Refusal,
    ReplyCache,
    Request,
    check_arguments,
    error,
    ok,
    parse,
    usable_id,
)


def refused(raw: str) -> Refusal:
    with pytest.raises(Refusal) as caught:
        parse(raw)
    return caught.value


def test_parse_accepts_each_command():
    assert parse('{"id": "1", "command": "get_state"}') == Request("1", "get_state", {})
    assert parse('{"id": "a", "command": "activate", "source": "remote"}').arguments == {"source": "remote"}
    assert parse('{"id": "a", "command": "activate"}').arguments == {}
    assert parse('{"id": "a", "command": "cancel"}').command == "cancel"
    assert parse('{"id": "a", "command": "set_muted", "muted": true}').arguments == {"muted": True}
    request = parse('{"id": "a", "command": "set_wake_word", "enabled": true, "mode": "local"}')
    assert request.arguments == {"enabled": True, "mode": "local"}


@pytest.mark.parametrize(
    ("raw", "code", "request_id", "message"),
    [
        ("not json", "invalid_request", "", "not JSON"),
        ("[1]", "invalid_request", "", "not a JSON object"),
        ('{"command": "get_state"}', "invalid_request", "", "id must be"),
        ('{"id": "", "command": "get_state"}', "invalid_request", "", "id must be"),
        ('{"id": 5, "command": "get_state"}', "invalid_request", "", "id must be"),
        ('{"id": "x", "command": 5}', "invalid_request", "x", "command must be"),
        ('{"id": "x", "command": "reboot"}', "unsupported", "x", "unknown command"),
        ('{"id": "x", "command": "cancel", "now": true}', "invalid_request", "x", "no argument"),
        ('{"id": "x", "command": "set_muted"}', "invalid_request", "x", "needs the argument"),
        ('{"id": "x", "command": "set_muted", "muted": 1}', "invalid_request", "x", "must be a bool"),
        ('{"id": "x", "command": "activate", "source": "tv"}', "invalid_request", "x", "one of"),
        ('{"id": "x", "command": "activate", "source": true}', "invalid_request", "x", "must be a str"),
    ],
)
def test_parse_refuses(raw, code, request_id, message):
    refusal = refused(raw)
    assert refusal.code == code
    assert refusal.request_id == request_id
    assert message in refusal.message


def test_parse_refuses_large_requests_and_long_ids():
    assert "16 KiB" in refused(json.dumps({"id": "x", "command": "cancel", "pad": "x" * 17000})).message
    assert refused(json.dumps({"id": "x" * 129, "command": "cancel"})).request_id == ""
    assert usable_id("x" * 128) == "x" * 128
    assert usable_id(None) == ""


def test_check_arguments_directly():
    check_arguments("set_wake_word", {"enabled": False})
    with pytest.raises(Refusal):
        check_arguments("nope", {})


def test_replies():
    assert json.loads(ok("1", {"a": "é"})) == {"id": "1", "ok": True, "result": {"a": "é"}}
    assert "é" in ok("1", {"a": "é"})
    assert json.loads(error("1", "busy", "wait")) == {
        "id": "1",
        "ok": False,
        "error": {"code": "busy", "message": "wait"},
    }
    unknown = json.loads(error("1", "oops", "x"))["error"]
    assert unknown == {"code": "internal", "message": "unknown error code 'oops'"}
    assert len(ERROR_CODES) == 10


def test_reply_cache_remembers_the_last_replies():
    cache = ReplyCache(size=2)
    assert cache.get("a") is None
    cache.put("a", "1")
    cache.put("b", "2")
    assert cache.get("a") == "1"
    cache.put("a", "1")  # refreshes a: b is now the oldest
    cache.put("c", "3")
    assert cache.get("b") is None
    assert (cache.get("a"), cache.get("c")) == ("1", "3")


def test_wake_word_change():
    from plasma_assist.core.protocol import wake_word_change

    assert wake_word_change({"enabled": True}) == (True, None)
    assert wake_word_change({"enabled": True, "mode": "home_assistant"}) == (True, "home_assistant")
    assert wake_word_change({"enabled": False, "mode": "off"}) == (False, None)
    with pytest.raises(Refusal) as caught:
        wake_word_change({"enabled": True, "mode": "off"})
    assert caught.value.code == "invalid_request"


def test_state_result():
    from plasma_assist.core.protocol import Status, state_result

    status = Status(
        version="0.1.0",
        state="idle",
        ready=True,
        wake_word={"enabled": False, "mode": "off", "phrases": []},
        microphone_available=True,
        muted=False,
        configured=True,
        connected=True,
        pipeline="Home",
        conversation=False,
        partial_transcription=False,
    )
    result = state_result(status)
    assert result == {
        "protocol": 1,
        "component": "assist",
        "version": "0.1.0",
        "ready": True,
        "state": "idle",
        "capabilities": [
            "activate",
            "prepare",
            "toggle",
            "back",
            "cancel",
            "expand",
            "finish",
            "get_state",
            "set_muted",
            "set_wake_word",
        ],
        "features": ["sound_takeover"],
        "wake_word": {"enabled": False, "mode": "off", "phrases": []},
        "microphone": {"available": True, "muted": False},
        "home_assistant": {"configured": True, "connected": True},
        "pipeline": "Home",
        "conversation": False,
        "partial_transcription": False,
        "last_outcome": None,
        "mode": None,
        "awaiting_reply": False,
        "presented": False,
        "expanded": None,
        "expandable": None,
        "sound": None,
        "unavailable": {},
    }
    assert "token" not in json.dumps(result)
    unconfigured = state_result(replace(status, configured=False))
    # Back and expand need neither the microphone nor Home Assistant: what is on screen goes away.
    assert unconfigured["capabilities"] == [
        "back",
        "cancel",
        "expand",
        "finish",
        "get_state",
        "set_muted",
        "set_wake_word",
    ]
    shown = state_result(replace(status, presented=True, expanded="timer", expandable=None))
    assert (shown["presented"], shown["expanded"], shown["expandable"]) == (True, "timer", None)
    assert state_result(replace(status, sound="busy"))["sound"] == "busy"


def test_back_and_expand_take_no_arguments():
    from plasma_assist.core.protocol import parse

    assert parse('{"id": "a", "command": "back"}').command == "back"
    assert parse('{"id": "a", "command": "expand"}').command == "expand"
    with pytest.raises(Refusal) as caught:
        parse('{"id": "a", "command": "back", "twice": true}')
    assert (caught.value.code, caught.value.request_id) == ("invalid_request", "a")
