"""Settings: every one has a default, so the service runs with no file at all.

`from_mapping` never fails: a value that is missing, of the wrong type or out of range becomes
its default and is reported as a problem, so one typo cannot keep the assistant from starting.
Reading and writing the file is left to the caller."""

import re
from dataclasses import asdict, dataclass, field, replace
from typing import Any

MOTION = ("full", "reduced", "none")
WAKE_WORD_MODES = ("local", "home_assistant")
WAKE_WORD_MODELS = {
    "okay_nabu": "Okay Nabu",
    "hey_jarvis": "Hey Jarvis",
    "hey_mycroft": "Hey Mycroft",
    "alexa": "Alexa",
}
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
DEFAULT_COLORS = ("#3d7bff", "#8f5bff", "#ff5fa2", "#35d0ba")


@dataclass(frozen=True)
class Settings:
    # What the overlay looks like.
    colors: tuple[str, ...] = DEFAULT_COLORS
    intensity: float = 0.8
    text_scale: float = 1.0
    motion: str = "full"
    overscan: float = 0.05
    captions: bool = True
    # A turn.
    listen_timeout: float = 15.0
    response_timeout: float = 30.0
    conversation_window: float = 300.0
    pipeline: str | None = None
    tts: bool = True
    # The microphone.
    microphone: str | None = None
    muted: bool = False
    preroll_ms: int = 1500
    wake_word_enabled: bool = False
    wake_word_mode: str = "local"
    wake_word_model: str = "okay_nabu"
    wake_word_lead_ms: int = 200
    # Other programs' sound while the assistant listens and speaks.
    ducking: bool = True
    ducking_level: float = 0.3
    problems: tuple[str, ...] = field(default=(), compare=False)

    @property
    def wake_word(self) -> dict[str, Any]:
        """The `wake_word` object of `get_state`."""
        return {
            "enabled": self.wake_word_enabled,
            "mode": self.wake_word_mode if self.wake_word_enabled else "off",
            "phrases": [WAKE_WORD_MODELS[self.wake_word_model]] if self.wake_word_enabled else [],
        }

    def with_wake_word(self, enabled: bool, mode: str | None) -> "Settings":
        """A copy with the wake word turned on or off. `mode` is `local` or `home_assistant`."""
        return replace(self, wake_word_enabled=enabled, wake_word_mode=mode or self.wake_word_mode)

    def to_mapping(self) -> dict[str, Any]:
        """What is written to the settings file."""
        mapping = asdict(self)
        del mapping["problems"]
        mapping["colors"] = list(self.colors)
        return mapping

    def appearance(self) -> dict[str, Any]:
        """What the overlay is started with."""
        return {
            "colors": list(self.colors),
            "intensity": self.intensity,
            "text_scale": self.text_scale,
            "motion": self.motion,
            "overscan": self.overscan,
        }


def _number(low: float, high: float):
    def check(value: object) -> bool:
        return type(value) in (int, float) and low <= value <= high

    return check, f"a number from {low:g} to {high:g}"


def _whole(low: int, high: int):
    def check(value: object) -> bool:
        return type(value) is int and low <= value <= high

    return check, f"a whole number from {low} to {high}"


def _choice(*choices: str):
    return (lambda value: isinstance(value, str) and value in choices), f"one of: {', '.join(choices)}"


def _flag():
    return (lambda value: type(value) is bool), "true or false"


def _name(limit: int):
    def check(value: object) -> bool:
        return value is None or (isinstance(value, str) and 1 <= len(value) <= limit and value.isprintable())

    return check, f"text of 1 to {limit} characters, or null"


def _colors():
    def check(value: object) -> bool:
        return (
            isinstance(value, list)
            and 2 <= len(value) <= 6
            and all(isinstance(color, str) and COLOR.fullmatch(color) for color in value)
        )

    return check, "a list of 2 to 6 colours such as #3d7bff"


RULES = {
    "colors": _colors(),
    "intensity": _number(0, 1),
    "text_scale": _number(0.5, 2),
    "motion": _choice(*MOTION),
    "overscan": _number(0, 0.15),
    "captions": _flag(),
    "listen_timeout": _number(3, 60),
    "response_timeout": _number(5, 120),
    "conversation_window": _number(0, 900),
    "pipeline": _name(128),
    "tts": _flag(),
    "microphone": _name(256),
    "muted": _flag(),
    "preroll_ms": _whole(200, 5000),
    "wake_word_enabled": _flag(),
    "wake_word_mode": _choice(*WAKE_WORD_MODES),
    "wake_word_model": _choice(*WAKE_WORD_MODELS),
    "wake_word_lead_ms": _whole(0, 1000),
    "ducking": _flag(),
    "ducking_level": _number(0, 1),
}


def from_mapping(mapping: object) -> Settings:
    """The settings in `mapping` (the decoded settings file); see the module text for bad values."""
    if not isinstance(mapping, dict):
        return Settings(problems=("the settings are not a JSON object; using the defaults",))
    values: dict[str, Any] = {}
    problems = []
    for name, value in mapping.items():
        if name not in RULES:
            problems.append(f"{str(name)[:64]}: unknown setting, ignored")
            continue
        check, expected = RULES[name]
        if not check(value):
            problems.append(f"{name}: must be {expected}; using the default")
            continue
        values[name] = tuple(value) if name == "colors" else value
    return Settings(**values, problems=tuple(problems))
