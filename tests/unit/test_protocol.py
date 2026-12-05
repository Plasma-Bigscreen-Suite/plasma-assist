import json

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
