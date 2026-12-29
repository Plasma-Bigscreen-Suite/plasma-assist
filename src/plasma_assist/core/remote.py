"""A turn that comes from Couchloom Cast: the request, the frames of its stream, and what the
caller is told (contracts.md, section 4, "Input from Couchloom Cast").

Couchloom Cast hands over a phone's microphone or a typed request with one D-Bus call,
`org.bigscreen.Assist.Input.Open`, that carries one end of a socket pair. Everything after the reply
travels on that socket, both ways, in frames of one type byte, two length bytes (big-endian) and
the payload: 0x01 is audio (Cast to Assist), 0x02 a JSON object (both ways).

Nothing here does I/O. `parse` checks the request, `Decoder` and `encode` are the codec, and `Relay`
turns the progress of a turn (session.py) into the events for the caller, ending with exactly one
of `result`, `cancelled` and `error`."""

import json
import unicodedata
from dataclasses import dataclass
from typing import Any

from . import events
from .protocol import MAX_REQUEST_BYTES, MODES, Refusal, usable_id

PROTOCOL = 1
AUDIO, TEXT = "audio", "text"
TV, SILENT = "tv", "silent"
DESTINATIONS = (TV, SILENT)
# How the log names the source of such a turn. Not a source that `activate` or `toggle` accepts.
SOURCE = "cast"
MAX_TEXT = 500
MAX_LABEL = 40
MAX_CONVERSATION = 128
KEYS = {
    AUDIO: {"id", "input", "mode", "destination", "conversation_id", "label"},
    TEXT: {"id", "input", "text", "destination", "conversation_id", "label"},
}

AUDIO_FRAME, JSON_FRAME = 0x01, 0x02
HEADER = 3
MAX_AUDIO = 3200
MAX_JSON = 32768
END, CANCEL = "end", "cancel"

# Why a turn was cancelled.
CALLER, TELEVISION, LOCKED, SHUTDOWN = "caller", "tv", "locked", "shutdown"
# The turn's own failure code when the audio came faster than Home Assistant took it.
OVERFLOW = "overflow"
# Home Assistant's code for speech to text that heard no words.
NO_SPEECH = "stt-no-text-recognized"
LOST = ("connection-lost", "unavailable", "not-configured")


@dataclass(frozen=True)
class Origin:
    """Where a turn comes from. `label`: the name of the phone, "" for a turn at the television."""

    kind: str = "local"  # or SOURCE
    input: str = AUDIO
    destination: str = TV
    label: str = ""

    @property
    def remote(self) -> bool:
        return self.kind == SOURCE


LOCAL = Origin()


@dataclass(frozen=True)
class OpenRequest:
    id: str
    origin: Origin
    mode: str | None
    text: str | None
    conversation_id: str | None


def _printable(value: object, limit: int) -> bool:
    """A string of 1 to `limit` characters, not all blank, without control characters (nor line
    separators, nor half characters, which D-Bus cannot carry)."""
    return (
        isinstance(value, str)
        and 1 <= len(value) <= limit
        and bool(value.strip())
        and not any(unicodedata.category(character) in ("Cc", "Cs", "Zl", "Zp") for character in value)
    )


def parse(raw: str) -> OpenRequest:
    """The request of an `Open` call, or a Refusal that carries the id to answer with."""
    if len(raw.encode("utf-8", errors="replace")) > MAX_REQUEST_BYTES:
        raise Refusal("invalid_request", "the request is larger than 16 KiB")
    try:
        decoded = json.loads(raw)
    except (ValueError, RecursionError):
        raise Refusal("invalid_request", "the request is not JSON") from None
    if not isinstance(decoded, dict):
        raise Refusal("invalid_request", "the request is not a JSON object")
    request_id = usable_id(decoded.get("id"))
    if not request_id:
        raise Refusal("invalid_request", "id must be a string of 1 to 128 characters")

    def refuse(message: str, code: str = "invalid_request") -> Refusal:
        return Refusal(code, message, request_id)

    source = decoded.get("input")
    if source not in (AUDIO, TEXT):
        raise refuse("input must be one of: audio, text")
    unknown = sorted(set(decoded) - KEYS[source])
    if unknown:
        raise refuse(f"Open has no key {unknown[0][:64]!r} for {source}")
    mode, text = decoded.get("mode"), decoded.get("text")
    if isinstance(text, str):
        text = text.strip()
    if source == AUDIO and mode not in MODES:
        raise refuse(f"mode must be one of: {', '.join(MODES)}")
    if source == TEXT and not _printable(text, MAX_TEXT):
        raise refuse(f"text must be 1 to {MAX_TEXT} code points without control characters")
    if not _printable(decoded.get("label"), MAX_LABEL):
        raise refuse(f"label must be 1 to {MAX_LABEL} characters without control characters")
    conversation = decoded.get("conversation_id")
    if conversation is not None and not _printable(conversation, MAX_CONVERSATION):
        raise refuse(f"conversation_id must be null or a string of 1 to {MAX_CONVERSATION} characters")
    destination = decoded.get("destination")
    if not isinstance(destination, str):
        raise refuse("destination must be a string")
    if destination not in DESTINATIONS:
        raise refuse(f"destination must be one of: {', '.join(DESTINATIONS)}", "unsupported")
    origin = Origin(SOURCE, source, destination, decoded["label"])
    return OpenRequest(request_id, origin, mode, text, conversation)


# The frames.


class FrameError(ValueError):
    """The caller sent something that is not a frame of this protocol."""


def encode(kind: int, payload: bytes) -> bytes:
    return bytes([kind]) + len(payload).to_bytes(2, "big") + payload


def encode_event(event: dict[str, Any]) -> bytes:
    """The frame of a JSON object. Text too long for a frame (an answer full of characters that JSON
    escapes) is cut, never sent in a frame the other side would refuse."""
    payload = json.dumps(event, ensure_ascii=False).encode("utf-8", errors="replace")
    while len(payload) > MAX_JSON:
        event = {
            key: value[: len(value) // 2] if key in ("text", "transcript", "response") else value
            for key, value in event.items()
        }
        payload = json.dumps(event, ensure_ascii=False).encode("utf-8", errors="replace")
    return encode(JSON_FRAME, payload)


class Decoder:
    """Bytes in, frames out, however the bytes were cut on the way."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[bytes | dict[str, Any]]:
        """The frames completed by `data`: audio as bytes, JSON as a dict. FrameError as soon as a
        header or a payload is wrong; nothing can be read after that."""
        self._buffer.extend(data)
        frames: list[bytes | dict[str, Any]] = []
        while len(self._buffer) >= HEADER:
            kind, length = self._buffer[0], int.from_bytes(self._buffer[1:HEADER], "big")
            if kind not in (AUDIO_FRAME, JSON_FRAME):
                raise FrameError("unknown frame type")
            if length > (MAX_AUDIO if kind == AUDIO_FRAME else MAX_JSON):
                raise FrameError("the frame is too long")
            if kind == AUDIO_FRAME and length % 2:
                raise FrameError("half a sample")
            if len(self._buffer) < HEADER + length:
                break
            payload = bytes(self._buffer[HEADER : HEADER + length])
            del self._buffer[: HEADER + length]
            frames.append(payload if kind == AUDIO_FRAME else self._object(payload))
        return frames

    @staticmethod
    def _object(payload: bytes) -> dict[str, Any]:
        try:
            decoded = json.loads(payload)
        except (ValueError, RecursionError):
            raise FrameError("not JSON") from None
        if not isinstance(decoded, dict):
            raise FrameError("not a JSON object")
        return decoded


def control(message: dict[str, Any]) -> str:
    """What a JSON object from the caller asks for: END or CANCEL. FrameError for anything else."""
    for kind in (END, CANCEL):
        if message == {"type": kind}:
            return kind
    raise FrameError("unknown message")


# What the caller is told.


@dataclass(frozen=True)
class Progress:
    """How far a turn is (session.py)."""

    state: str  # listening, processing, executing or responding
    transcript: str = ""
    # The transcript is Home Assistant's, not a guess of the local recogniser.
    final: bool = False
    answer: str = ""
    result: events.IntentDone | None = None
    follow_up: bool = False
    failure: str | None = None
    # The request had reached the conversation agent, or may have.
    sent: bool = False


def problem(code: str) -> tuple[str, str]:
    """The error code and the reason for the caller, from the code a turn failed with."""
    if code == NO_SPEECH:
        return "timeout", "no_speech"
    if code == "timeout":
        return "timeout", "timeout"
    if code == OVERFLOW:
        return "invalid_request", "overflow"
    if code in LOST:
        return "unavailable", "disconnected"
    for prefix, reason in (("stt-", "speech"), ("intent-", "intent")):
        if code.startswith(prefix):
            return "internal", reason
    return "internal", "internal"


class Relay:
    """The events of one turn for its caller, each sent once."""

    def __init__(self, request: OpenRequest, *, spoken: bool) -> None:
        self._typed = request.origin.input == TEXT
        self._spoken = TV if spoken and request.origin.destination == TV else "none"
        # The caller knows the first state from the reply to Open.
        self.first = "processing" if self._typed else "listening"
        self._state = self.first
        self._transcript = ("", False)
        self._answer = ""
        # How the turn ended for the caller, for the log: "result", "cancelled/tv", "error/speech".
        self.outcome: str | None = None

    def progress(self, now: Progress) -> list[dict[str, Any]]:
        if self.outcome is not None:
            return []
        if now.failure is not None:
            return [self._failed(now.failure, now.sent)]
        out: list[dict[str, Any]] = []
        if now.state != self._state:
            self._state = now.state
            out.append({"type": "state", "state": now.state})
        heard = (now.transcript, now.final)
        if heard != self._transcript and now.transcript and not self._typed:
            self._transcript = heard
            out.append({"type": "transcript", "text": now.transcript, "final": now.final})
        answer = now.answer[: events.MAX_TEXT]
        if now.result is not None:
            self.outcome = "result"
            out.append(
                {
                    "type": "result",
                    "transcript": now.transcript,
                    "response": answer,
                    "action": now.result.action,
                    "follow_up": now.follow_up,
                    "conversation_id": now.result.conversation_id,
                    "spoken": self._spoken,
                }
            )
        elif answer != self._answer:
            self._answer = answer
            out.append({"type": "response", "text": answer, "final": False})
        return out

    def cancelled(self, reason: str) -> list[dict[str, Any]]:
        if self.outcome is not None:
            return []
        self.outcome = f"cancelled/{reason}"
        return [{"type": "cancelled", "reason": reason}]

    def _failed(self, code: str, sent: bool) -> dict[str, Any]:
        error, reason = problem(code)
        self.outcome = f"error/{reason}"
        message = events.message_for(code)
        return {"type": "error", "code": error, "reason": reason, "message": message, "sent": sent}
