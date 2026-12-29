"""core/remote.py without a service: the request of `Open`, the frames, and what the caller is told."""

import json

import pytest

from plasma_assist.core import events, remote
from plasma_assist.core.protocol import MAX_REQUEST_BYTES, Refusal
from plasma_assist.core.remote import Decoder, FrameError, Progress, Relay
from tests.input_fixtures import FIXTURES, INVALID, load

DONE = events.IntentDone("Done", True, "c1", False)


def parse(value) -> remote.OpenRequest:
    return remote.parse(json.dumps(value))


def test_the_requests_of_the_fixtures():
    listen = parse(load("open-audio-listen"))
    assert (listen.mode, listen.text, listen.conversation_id) == ("listen", None, None)
    assert listen.origin == remote.Origin("cast", "audio", "tv", "Pixel 8")
    assert listen.origin.remote and not remote.LOCAL.remote
    assert parse(load("open-audio-hold")).mode == "hold"
    text = parse(load("open-text"))
    assert (text.mode, text.text) == (None, "turn off the hallway light")
    assert text.conversation_id == "01JG0000000000000000000000"
    assert parse(load("open-silent")).origin.destination == "silent"


@pytest.mark.parametrize("name", INVALID)
def test_requests_that_are_refused(name):
    value = load(f"invalid/{name}")
    with pytest.raises(Refusal) as refused:
        parse(value)
    assert refused.value.code == ("unsupported" if name == "destination-unsupported" else "invalid_request")
    assert refused.value.request_id == value.get("id", "")


@pytest.mark.parametrize(
    "raw", ["", "[]", "nope", "[" * 10000, json.dumps({"id": "a", "label": "x" * MAX_REQUEST_BYTES})]
)
def test_requests_that_are_no_request(raw):
    with pytest.raises(Refusal) as refused:
        remote.parse(raw)
    assert (refused.value.code, refused.value.request_id) == ("invalid_request", "")


def test_a_half_character_is_refused():
    with pytest.raises(Refusal):
        remote.parse(json.dumps({**load("open-text"), "label": "\ud800"}))


def frames(items) -> list:
    return [bytes.fromhex(item["audio_hex"]) if "audio_hex" in item else item["json"] for item in items]


@pytest.mark.parametrize("step", [1, 2, 3, 7, 1000, 100000])
def test_the_frames_of_the_fixture_however_they_are_cut(step):
    stream = (FIXTURES / "frames.bin").read_bytes()
    decoder = Decoder()
    found = [frame for at in range(0, len(stream), step) for frame in decoder.feed(stream[at : at + step])]
    assert found == frames(load("frames"))


def test_encoding_gives_the_bytes_of_the_fixture():
    made = b"".join(
        remote.encode(remote.AUDIO_FRAME, item) if isinstance(item, bytes) else remote.encode_event(item)
        for item in frames(load("frames"))
    )
    assert made == (FIXTURES / "frames.bin").read_bytes()


@pytest.mark.parametrize(
    "data",
    [
        b"\x00\x00\x00",
        b"\x03\x00\x00",
        b"\x01\x0c\x82",  # 3202 bytes of audio
        b"\x01\x00\x03",  # half a sample
        b"\x02\x80\x01",  # 32769 bytes of JSON
        b"\x02\x00\x02[]",
        b"\x02\x00\x02{]",
        b"\x02\x00\x02\xff\xff",
    ],
)
def test_frames_that_are_refused(data):
    with pytest.raises(FrameError):
        Decoder().feed(data)


def test_an_event_too_long_for_a_frame_is_cut():
    event = {"type": "result", "transcript": "\x01" * 4000, "response": "\x01" * 4000, "action": True}
    (decoded,) = Decoder().feed(remote.encode_event(event))
    assert decoded["type"] == "result" and decoded["action"] is True
    assert 0 < len(decoded["response"]) < 4000


def test_control_messages():
    assert remote.control({"type": "end"}) == "end"
    assert remote.control({"type": "cancel"}) == "cancel"
    for message in ({}, {"type": "stop"}, {"type": "end", "more": 1}, {"type": ["end"]}):
        with pytest.raises(FrameError):
            remote.control(message)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("stt-no-text-recognized", ("timeout", "no_speech")),
        ("timeout", ("timeout", "timeout")),
        ("overflow", ("invalid_request", "overflow")),
        ("connection-lost", ("unavailable", "disconnected")),
        ("stt-stream-failed", ("internal", "speech")),
        ("intent-failed", ("internal", "intent")),
        ("unknown", ("internal", "internal")),
    ],
)
def test_the_reason_of_a_failure(code, expected):
    assert remote.problem(code) == expected


def relay(name="open-audio-listen", spoken=True) -> Relay:
    return Relay(parse(load(name)), spoken=spoken)


def test_a_turn_is_told_once_and_in_order():
    r = relay()
    assert r.progress(Progress("listening")) == []
    assert r.progress(Progress("listening", "turn off")) == [
        {"type": "transcript", "text": "turn off", "final": False}
    ]
    assert r.progress(Progress("processing", "turn off", True)) == [
        {"type": "state", "state": "processing"},
        {"type": "transcript", "text": "turn off", "final": True},
    ]
    assert r.progress(Progress("processing", "turn off", True)) == []
    assert r.progress(Progress("responding", "turn off", True, "Do")) == [
        {"type": "state", "state": "responding"},
        {"type": "response", "text": "Do", "final": False},
    ]
    assert r.progress(Progress("executing", "turn off", True, "Done", DONE, follow_up=True)) == [
        {"type": "state", "state": "executing"},
        {
            "type": "result",
            "transcript": "turn off",
            "response": "Done",
            "action": True,
            "follow_up": True,
            "conversation_id": "c1",
            "spoken": "tv",
        },
    ]
    # Nothing comes after the last word.
    assert r.progress(Progress("responding", failure="timeout")) == []
    assert r.cancelled("tv") == []
    assert r.outcome == "result"


def test_a_typed_request_has_no_transcript_event():
    r = relay("open-text")
    assert r.first == "processing"
    assert r.progress(Progress("processing", "turn off", True)) == []


@pytest.mark.parametrize(("name", "spoken"), [("open-silent", True), ("open-text", False)])
def test_an_answer_that_is_not_spoken(name, spoken):
    (*_, result) = relay(name, spoken).progress(Progress("executing", "x", True, "Done", DONE))
    assert result["spoken"] == "none"


def test_a_failed_and_a_cancelled_turn():
    r = relay()
    assert r.progress(Progress("processing", "secret words", True, failure="intent-failed", sent=True)) == [
        {
            "type": "error",
            "code": "internal",
            "reason": "intent",
            "message": "Something went wrong.",
            "sent": True,
        }
    ]
    assert r.outcome == "error/intent"
    r = relay()
    assert r.cancelled("locked") == [{"type": "cancelled", "reason": "locked"}]
    assert r.outcome == "cancelled/locked"
