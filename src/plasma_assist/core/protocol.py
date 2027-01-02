"""The component control contract: requests, replies, error codes and the reply cache.

Version 1 of the suite's shared contract (plasma-bigscreen-suite, docs/contracts.md, sections 1
and 4). Nothing here does I/O: `parse` turns the text of an `Execute` call into a `Request` or
raises a `Refusal`, and the service answers with `ok` or `error`."""

import json
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

PROTOCOL = 1
COMPONENT = "assist"
# What this build does beyond its commands (get_state `features`). `sound_takeover`: it asks the
# bridge for the sound output while it answers, and `sound` says what came of it.
FEATURES = ("sound_takeover",)
MAX_REQUEST_BYTES = 16 * 1024
MAX_ID_LENGTH = 128
REMEMBERED_REPLIES = 128

ERROR_CODES = (
    "invalid_request",
    "unsupported",
    "not_ready",
    "not_found",
    "busy",
    "unavailable",
    "locked",
    "untrusted",
    "timeout",
    "internal",
)

SOURCES = ("remote", "wake_word", "home_assistant", "cli")
WAKE_WORD_MODES = ("local", "home_assistant", "off")
# How a turn listens: until Home Assistant hears the end of speech, or for as long as a button is
# held (until `finish`).
MODES = ("listen", "hold")


@dataclass(frozen=True)
class Argument:
    """One argument of a command: its type, whether it must be given, and its allowed values."""

    kind: type
    required: bool = False
    choices: tuple[str, ...] = ()


COMMANDS: dict[str, dict[str, Argument]] = {
    "activate": {"source": Argument(str, choices=SOURCES), "mode": Argument(str, choices=MODES)},
    "toggle": {"source": Argument(str, choices=SOURCES)},
    "prepare": {},
    "finish": {},
    "cancel": {},
    # The remote's Back button while something of the assistant is on screen (`Presented`).
    "back": {},
    # Open the answer's card in full on Glance.
    "expand": {},
    "set_wake_word": {
        "enabled": Argument(bool, required=True),
        "mode": Argument(str, choices=WAKE_WORD_MODES),
    },
    "set_muted": {"muted": Argument(bool, required=True)},
    "get_state": {},
}


class Refusal(Exception):
    """A request that is answered with an error. `code` is one of ERROR_CODES."""

    def __init__(self, code: str, message: str, request_id: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.request_id = request_id


@dataclass(frozen=True)
class Request:
    id: str
    command: str
    arguments: dict[str, Any] = field(default_factory=dict)


def usable_id(value: object) -> str:
    """The request id if it can be echoed in a reply, else ""."""
    return value if isinstance(value, str) and 1 <= len(value) <= MAX_ID_LENGTH else ""


def check_arguments(command: str, arguments: dict[str, Any]) -> None:
    """Raise Refusal unless `arguments` are exactly what `command` accepts. Nothing is coerced."""
    if command not in COMMANDS:
        raise Refusal("unsupported", f"unknown command: {command[:64]}")
    accepted = COMMANDS[command]
    for name in arguments:
        if name not in accepted:
            raise Refusal("invalid_request", f"{command} has no argument {name[:64]!r}")
    for name, argument in accepted.items():
        if name not in arguments:
            if argument.required:
                raise Refusal("invalid_request", f"{command} needs the argument {name!r}")
            continue
        value = arguments[name]
        # bool is a subclass of int in Python, so compare the exact type.
        if type(value) is not argument.kind:
            raise Refusal("invalid_request", f"{name} must be a {argument.kind.__name__}")
        if argument.choices and value not in argument.choices:
            raise Refusal("invalid_request", f"{name} must be one of: {', '.join(argument.choices)}")


def parse(raw: str) -> Request:
    """The request in `raw`, or a Refusal that carries the id to answer with."""
    if len(raw.encode("utf-8", errors="replace")) > MAX_REQUEST_BYTES:
        raise Refusal("invalid_request", "the request is larger than 16 KiB")
    try:
        decoded = json.loads(raw)
    except ValueError:
        raise Refusal("invalid_request", "the request is not JSON") from None
    if not isinstance(decoded, dict):
        raise Refusal("invalid_request", "the request is not a JSON object")
    request_id = usable_id(decoded.get("id"))
    if not request_id:
        raise Refusal("invalid_request", "id must be a string of 1 to 128 characters")
    command = decoded.get("command")
    if not isinstance(command, str):
        raise Refusal("invalid_request", "command must be a string", request_id)
    arguments = {name: value for name, value in decoded.items() if name not in ("id", "command")}
    try:
        check_arguments(command, arguments)
    except Refusal as refusal:
        raise Refusal(refusal.code, refusal.message, request_id) from None
    return Request(request_id, command, arguments)


def ok(request_id: str, result: dict[str, Any]) -> str:
    return json.dumps({"id": request_id, "ok": True, "result": result}, ensure_ascii=False)


def error(request_id: str, code: str, message: str) -> str:
    if code not in ERROR_CODES:
        code, message = "internal", f"unknown error code {code!r}"
    reply = {"id": request_id, "ok": False, "error": {"code": code, "message": message}}
    return json.dumps(reply, ensure_ascii=False)


class ReplyCache:
    """The last replies by request id: a repeated id gets the first reply and does nothing again."""

    def __init__(self, size: int = REMEMBERED_REPLIES) -> None:
        self._size = size
        self._replies: OrderedDict[str, str] = OrderedDict()

    def get(self, request_id: str) -> str | None:
        return self._replies.get(request_id)

    def put(self, request_id: str, reply: str) -> None:
        self._replies[request_id] = reply
        self._replies.move_to_end(request_id)
        while len(self._replies) > self._size:
            self._replies.popitem(last=False)


def wake_word_change(arguments: dict[str, Any]) -> tuple[bool, str | None]:
    """What `set_wake_word` asks for: on or off, and the mode (`local` or `home_assistant`) or None
    to keep the current one. `mode: "off"` (the value `get_state` reports) turns it off, so a
    client may send back what it read; turning it on with `mode: "off"` is a contradiction."""
    enabled = arguments["enabled"]
    mode = arguments.get("mode")
    if mode == "off":
        if enabled:
            raise Refusal("invalid_request", 'enabled: true cannot go with mode: "off"')
        return False, None
    return enabled, mode


@dataclass(frozen=True)
class Status:
    """Everything `get_state` reports, gathered by the service. Nothing private is in here."""

    version: str
    state: str
    ready: bool
    wake_word: dict[str, Any]
    microphone_available: bool
    muted: bool
    configured: bool
    connected: bool
    pipeline: str | None
    conversation: bool
    partial_transcription: bool
    last_outcome: str | None = None
    mode: str | None = None
    awaiting_reply: bool = False
    # Something of the assistant is on screen: a turn, an answer still shown, a question waiting
    # for a press, the compact view brought back by Back, or a card it opened on Glance.
    presented: bool = False
    # The Glance experience of the card it opened and that is open now, or None.
    expanded: str | None = None
    # The Glance experience `expand` would open now, or None.
    expandable: str | None = None
    # What Couchloom Cast may hand over now (remote.py), or None in a build without it.
    remote_input: dict[str, Any] | None = None
    # The sound output held through the bridge: "free", "busy" (a player still has it) or
    # "unknown"; None while none is held.
    sound: str | None = None
    # The local recognisers that were found not to work here, `wake_word` and `captions`, and why
    # (ports.Unavailable's reasons). Captions that were never set up are not in it.
    unavailable: dict[str, str] = field(default_factory=dict)


def capabilities(status: Status) -> list[str]:
    """The commands this build accepts right now. `activate`, `prepare` and `toggle` only when a
    turn could start; `finish`, `back` and `expand` always (they do nothing, or say `none` or
    `not_found`, when there is nothing to finish, take away or open)."""
    names = ["back", "cancel", "expand", "finish", "get_state", "set_muted", "set_wake_word"]
    if status.configured and status.microphone_available:
        names[:0] = ["activate", "prepare", "toggle"]
    return names


def state_result(status: Status) -> dict[str, Any]:
    """The result of `get_state` (contracts.md, sections 1 and 4)."""
    result = {
        "protocol": PROTOCOL,
        "component": COMPONENT,
        "version": status.version,
        "ready": status.ready,
        "state": status.state,
        "capabilities": capabilities(status),
        "features": list(FEATURES),
        "wake_word": dict(status.wake_word),
        "microphone": {"available": status.microphone_available, "muted": status.muted},
        "home_assistant": {"configured": status.configured, "connected": status.connected},
        "pipeline": status.pipeline,
        "conversation": status.conversation,
        "partial_transcription": status.partial_transcription,
        "last_outcome": status.last_outcome,
        "mode": status.mode,
        "awaiting_reply": status.awaiting_reply,
        "presented": status.presented,
        "expanded": status.expanded,
        "expandable": status.expandable,
        "sound": status.sound,
        "unavailable": dict(status.unavailable),
    }
    if status.remote_input is not None:
        result["remote_input"] = status.remote_input
    return result
