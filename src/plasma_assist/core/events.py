"""What a Home Assistant pipeline event means for a turn.

`interpret` reads one event of an `assist_pipeline/run` subscription (shapes as in Home
Assistant's `assist_pipeline` component) and returns what the session needs to know, or None for
events that change nothing. A malformed event is never an exception: Home Assistant is another
program, and its messages are checked like any other input."""

import re
from dataclasses import dataclass
from typing import Any

MAX_TEXT = 4000
MAX_TARGETS = 16
ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]{1,255}")


@dataclass(frozen=True)
class RunStarted:
    """`run-start`: Home Assistant accepted the run and can take audio."""

    handler_id: int | None
    conversation_id: str | None


@dataclass(frozen=True)
class WakeWordDetected:
    """`wake_word-end` with a detection, in Home Assistant wake word mode."""

    phrase: str


@dataclass(frozen=True)
class SpeechStarted:
    """`stt-vad-start`: Home Assistant hears the person speak."""


@dataclass(frozen=True)
class SpeechEnded:
    """`stt-vad-end`: the person stopped speaking; no more audio is needed."""


@dataclass(frozen=True)
class Transcript:
    """`stt-end`: the text of the command. This, not a local caption, is what is acted on."""

    text: str


@dataclass(frozen=True)
class ResponseDelta:
    """`intent-progress` with a piece of the assistant's answer as it is being written."""

    text: str


@dataclass(frozen=True)
class IntentDone:
    """`intent-end`: the answer, and whether Home Assistant carried out an action. `targets`: the
    entities the answer is about (`response.data.success`, at most MAX_TARGETS), which is all
    `intent-end` says about them: a weather question names its weather entity there and nothing
    of the forecast."""

    text: str
    action: bool
    conversation_id: str | None
    continue_conversation: bool
    targets: tuple[str, ...] = ()


@dataclass(frozen=True)
class SpeechReady:
    """`tts-end`: where the spoken answer can be fetched."""

    url: str


@dataclass(frozen=True)
class RunEnded:
    """`run-end`."""


@dataclass(frozen=True)
class Failed:
    """`error`, or a failure of the connection."""

    code: str
    message: str


Update = (
    RunStarted
    | WakeWordDetected
    | SpeechStarted
    | SpeechEnded
    | Transcript
    | ResponseDelta
    | IntentDone
    | SpeechReady
    | RunEnded
    | Failed
)


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return value[:MAX_TEXT] if isinstance(value, str) else ""


def _optional_text(value: object) -> str | None:
    return value[:256] if isinstance(value, str) and value else None


def _targets(data: object) -> tuple[str, ...]:
    """The entity ids of `response.data.success` (Home Assistant's IntentResponseTarget list)."""
    success = _dict(data).get("success")
    found: list[str] = []
    for target in success if isinstance(success, list) else []:
        target = _dict(target)
        entity = target.get("id")
        if target.get("type") == "entity" and isinstance(entity, str) and ENTITY_ID.fullmatch(entity):
            found.append(entity)
    return tuple(found[:MAX_TARGETS])


def interpret(kind: object, data: object) -> Update | None:
    """The update that the event `kind` with payload `data` stands for, or None."""
    data = _dict(data)
    if kind == "run-start":
        handler = _dict(data.get("runner_data")).get("stt_binary_handler_id")
        handler_id = handler if type(handler) is int and 1 <= handler <= 255 else None
        return RunStarted(handler_id, _optional_text(data.get("conversation_id")))
    if kind == "wake_word-rejected":
        # Home Assistant's verification refused the detection; its run carries on listening.
        return None
    if kind == "wake_word-end":
        output = data.get("wake_word_output")
        if not isinstance(output, dict) or not output:
            return None
        return WakeWordDetected(_text(output.get("wake_word_phrase")) or _text(output.get("wake_word_id")))
    if kind == "stt-vad-start":
        return SpeechStarted()
    if kind == "stt-vad-end":
        return SpeechEnded()
    if kind == "stt-end":
        return Transcript(_text(_dict(data.get("stt_output")).get("text")))
    if kind == "intent-progress":
        delta = _dict(data.get("chat_log_delta"))
        content = _text(delta.get("content"))
        # Tool calls and their results are part of the log too; only the assistant's words are shown.
        if not content or delta.get("role", "assistant") != "assistant":
            return None
        return ResponseDelta(content)
    if kind == "intent-end":
        output = _dict(data.get("intent_output"))
        response = _dict(output.get("response"))
        speech = _dict(_dict(response.get("speech")).get("plain")).get("speech")
        return IntentDone(
            text=_text(speech),
            action=response.get("response_type") == "action_done",
            conversation_id=_optional_text(output.get("conversation_id")),
            continue_conversation=output.get("continue_conversation") is True,
            targets=_targets(response.get("data")),
        )
    if kind == "tts-end":
        url = _dict(data.get("tts_output")).get("url")
        return SpeechReady(url) if isinstance(url, str) and url else None
    if kind == "run-end":
        return RunEnded()
    if kind == "error":
        return Failed(_text(data.get("code"))[:64] or "unknown", _text(data.get("message"))[:300])
    return None


# What the person reads when a turn fails. Home Assistant's own messages are for its log.
MESSAGES = {
    "stt-no-text-recognized": "I didn't catch that.",
    "pipeline-not-found": "The voice pipeline does not exist in Home Assistant.",
    "timeout": "Home Assistant took too long.",
    "connection-lost": "The connection to Home Assistant was lost.",
    "unavailable": "Home Assistant is not reachable.",
    "not-configured": "Home Assistant is not set up yet.",
    "microphone": "The microphone is not available.",
    "muted": "The microphone is muted.",
    # The input from Couchloom Cast (remote.py).
    "overflow": "The sound came faster than it could be sent.",
    "wake-word-timeout": "I didn't hear the wake word.",
    # Never shown: another device took this wake-up, so the turn ends without a word.
    "duplicate_wake_up_detected": "",
}
DEFAULT_MESSAGE = "Something went wrong."


def message_for(code: str) -> str:
    return MESSAGES.get(code, DEFAULT_MESSAGE)
