"""Small decisions the service makes on every change: may a turn start, must the microphone run."""

from dataclasses import dataclass

from .protocol import Refusal


@dataclass(frozen=True)
class Conditions:
    """What the service knows about the world outside the session."""

    muted: bool = False
    microphone: bool = True
    configured: bool = False
    connected: bool = False
    locked: bool = False
    wake_word: str = "off"  # "off", "local" or "home_assistant"


def microphone_refusal(conditions: Conditions) -> Refusal | None:
    """Why the microphone cannot be tested now, or None."""
    if conditions.locked:
        return Refusal("locked", "the session is locked")
    if conditions.muted:
        return Refusal("unavailable", "the microphone is muted")
    if not conditions.microphone:
        return Refusal("unavailable", "no microphone is available")
    return None


def activation_refusal(conditions: Conditions) -> Refusal | None:
    """Why a turn cannot start now, or None. The order is what the person can fix first."""
    return microphone_refusal(conditions) or home_assistant_refusal(conditions)


def remote_refusal(conditions: Conditions) -> Refusal | None:
    """Why a turn from Couchloom Cast cannot start now, or None. It brings its own microphone or
    text: the television's, and whether that is muted, do not matter."""
    if conditions.locked:
        return Refusal("locked", "the session is locked")
    return home_assistant_refusal(conditions)


def home_assistant_refusal(conditions: Conditions) -> Refusal | None:
    if not conditions.configured:
        return Refusal("unavailable", "Home Assistant is not set up: run plasma-assist setup")
    if not conditions.connected:
        return Refusal("unavailable", "Home Assistant is not reachable")
    return None


def capture_wanted(conditions: Conditions, active: bool) -> bool:
    """Whether the microphone is open: during a turn, or while a wake word is listened for.

    Muted or locked, it is never open: the capture process does not run at all then."""
    if conditions.muted or conditions.locked or not conditions.microphone:
        return False
    if active:
        return True
    if conditions.wake_word == "local":
        return True
    # Home Assistant listens for the wake word itself, so audio goes there all the time; without
    # a connection there is nowhere to send it.
    return conditions.wake_word == "home_assistant" and conditions.connected
