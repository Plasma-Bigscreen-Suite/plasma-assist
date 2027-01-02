"""What the service needs from the world, as Protocols. The adapters implement them; the tests
use fakes (tests/fakes.py) or the real adapters against fake peers."""

from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from dataclasses import dataclass
from typing import Any, Protocol

from .core import events
from .core.cards import Card
from .core.settings import Settings


class PipelineRun(Protocol):
    """One `assist_pipeline/run` of Home Assistant."""

    async def events(self) -> AsyncIterator[tuple[str, Any]]:
        """The run's events, `(type, data)`, until `run-end`, an error or the end of the connection
        (then a final `("error", {"code": "connection-lost", ...})`)."""

    async def send_audio(self, pcm: bytes) -> None: ...

    async def end_audio(self) -> None: ...

    async def cancel(self) -> None: ...


class HomeAssistant(Protocol):
    @property
    def configured(self) -> bool: ...

    @property
    def connected(self) -> bool: ...

    async def run(
        self,
        start_stage: str,
        end_stage: str,
        *,
        pipeline: str | None,
        conversation_id: str | None,
        wake_word_phrase: str | None = None,
        buffer_seconds: float = 0,
        hold: bool = False,
        text: str | None = None,
    ) -> PipelineRun:
        """Start a run; raises `HomeAssistantError` when Home Assistant refuses it or is not there.
        `hold`: the audio ends only when `end_audio` is called (push-to-talk). `text`: the request
        of a run that starts at `intent`, which takes no audio."""

    async def fetch(self, path: str) -> bytes:
        """GET a path of Home Assistant (the spoken answer)."""

    def poke(self) -> None: ...

    @property
    def version(self) -> str | None:
        """Home Assistant's version, from the last login."""

    @property
    def device_id(self) -> str | None:
        """The television's device in Home Assistant, which runs carry; None when not known."""

    async def pipelines(self) -> tuple[list[dict[str, Any]], str | None]:
        """The pipelines and the id of the preferred one; raises when not connected."""

    async def reload(self) -> None:
        """The credentials changed: drop the connection and read them again now."""


class AudioInput(Protocol):
    """Where a turn's audio comes from: raw 16 kHz mono s16 while running."""

    @property
    def running(self) -> bool: ...

    async def start(self, on_audio: Callable[[bytes], None], on_stop: Callable[[str], None]) -> None:
        """`on_stop` is called, with the reason, when it stops by itself."""

    async def stop(self) -> None: ...


class Capture(AudioInput, Protocol):
    """The television's microphone."""

    target: str | None  # the PipeWire node recorded from at the next start; None: the default


class CallerStream(AudioInput, Protocol):
    """The stream of a turn from Couchloom Cast: its audio in, the turn's events out. It stops by
    itself when the caller's end closes ("closed") or sends what is no frame ("malformed")."""

    # Called with remote.END or remote.CANCEL; set before `start`.
    on_control: Callable[[str], None]

    def send(self, event: dict[str, Any]) -> None:
        """An event for the caller. Dropped when its end is closed."""

    def finish(self) -> None:
        """Nothing more comes: what was sent still arrives, then this end closes."""


class Player(Protocol):
    async def play(self, audio: bytes) -> None:
        """Play the audio and return when it is done or stopped."""

    async def stop(self) -> None:
        """Silence; returns once nothing plays, also when the audio was only about to start."""


class Ducker(Protocol):
    async def duck(self, level: float, spare: Collection[int] = ()) -> None:
        """Turn other programs down, but the processes in `spare`."""

    async def restore(self) -> None: ...

    async def settle(self) -> None:
        """After `restore` or `recover`: look for the programs whose ducked stream was gone until
        they open a new one, and put that back too. Returns when none is left to look for, or at
        once while another call looks."""

    async def recover(self) -> None:
        """Put back what an earlier run of the service, or the computer before it restarted,
        ducked and never put back."""


class MediaPlayers(Protocol):
    """The media players of the session (MPRIS). Never raises: a player that fails is skipped."""

    async def pause(self) -> None:
        """Pause the players that play now and can pause, and remember them. Does nothing while
        players it paused have not been played again."""

    def processes(self) -> set[int]:
        """The process ids of the players it paused."""

    async def resume(self) -> None:
        """Play again the players it paused that were left as they were: the same program, still
        paused, on the same track."""

    async def recover(self) -> None:
        """Play again what an earlier run of the service paused and never played again."""


@dataclass(frozen=True)
class Hold:
    """The sound output, held through the bridge until it is released."""

    interruption_id: str
    options: bool  # False: a bridge that only pauses, and cannot say what became of the output
    output: str  # "free", "busy" (a player still has it) or "unknown"
    players: tuple[dict[str, Any], ...]  # what the bridge said of each player


class Interruptions(Protocol):
    """The bridge's interruptions: other programs' players pause and give the sound output up,
    until the hold is released. Never raises."""

    @property
    def present(self) -> bool:
        """Whether the bridge is worth asking: it is on the bus now, or `watch` could not tell."""

    @property
    def unclear(self) -> bool:
        """Whether the bridge may hold something nobody here knows of: a `take` had no clear answer,
        or `reconcile` could not ask. To be reconciled once the exchange that asked is over, never
        before: what it holds may be what keeps the players paused."""

    async def watch(self, changed: Callable[[], None] | None = None) -> None:
        """Start following whether the bridge is there. `changed` is called when it came, went or was
        replaced: every hold given out before is gone."""

    async def take(
        self,
        reason: str,
        late: Callable[[Hold], None] | None = None,
        wanted: Callable[[], bool] = lambda: True,
    ) -> Hold | None:
        """Ask for the sound output; None without the bridge, or when it refused or did not answer
        in time. `late` is given the hold of an answer that comes after that, to keep or to
        release; without it that hold is released. An older bridge is asked a second time, in its own
        way, only while `wanted` says so."""

    async def release(self, hold: Hold) -> None:
        """Give it back: the bridge plays its players again. A second time does nothing."""

    async def reconcile(self, held: set[str]) -> None:
        """End what the bridge holds in the assistant's name and is neither in `held` nor a hold
        given out here and not released."""


class Unavailable(Exception):
    """A local recogniser cannot be used here. `reason` is for get_state: `not_installed`,
    `does_not_load` (its library, on this computer) or `bad_model` (the library loads, the model does not)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class WakeWord(Protocol):
    """A local wake word detector. `feed` is called from a worker thread."""

    phrase: str

    def feed(self, pcm: bytes) -> bool: ...

    def reset(self) -> None: ...


class Partials(Protocol):
    """A local streaming recogniser, for captions only. `feed` is called from a worker thread."""

    def feed(self, pcm: bytes) -> str: ...

    def reset(self) -> None: ...


class Lock(Protocol):
    async def watch(self, on_change: Callable[[bool], Awaitable[None] | None]) -> bool:
        """Start watching; returns whether the session is locked now."""


class Publisher(Protocol):
    """What the overlay and the bridge see: the D-Bus object's properties and signals."""

    def state(self, state: str) -> None:
        """The State property changed (and so did get_state)."""

    def changed(self) -> None:
        """get_state changed without a change of state."""

    def streaming(self, on: bool) -> None: ...

    def mode(self, mode: str) -> None:
        """How the turn listens: "listen", "hold", or "" when idle."""

    def awaiting_reply(self, on: bool) -> None:
        """A question asked back waits for a press of the button (or no longer does)."""

    def level(self, value: float) -> None: ...

    def transcript(self, text: str, final: bool) -> None: ...

    def response(self, text: str) -> None: ...

    def playback(self, status: str) -> None:
        """What became of the spoken answer: "failed" when it could not be played (the answer
        stays on screen to be read)."""

    def presented(self, on: bool) -> None:
        """Something of the assistant is on screen (or no longer is)."""

    def expanded(self, experience: str) -> None:
        """The Glance experience of the card the assistant opened and that is open, or ""."""

    def expandable(self, on: bool) -> None:
        """The answer on screen has a card that `expand` opens (or no longer has)."""

    def origin(self, label: str) -> None:
        """The name of the phone whose turn is on screen, "" for one from the television."""


class GlanceError(Exception):
    """Glance refused a request, or is not on the bus (`code` "unavailable")."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class Glance(Protocol):
    """org.bigscreen.Glance on the session bus (contracts.md, section 2)."""

    async def state(self) -> dict[str, Any] | None:
        """Its get_state result; None when it is not on the bus or does not answer."""

    async def open(self, experience: str, params: dict[str, Any], presentation: str) -> str:
        """Open an experience as `presentation`; its overlay id. GlanceError when refused."""

    async def dismiss(self, overlay_id: str) -> None:
        """Dismiss an overlay. Never raises: one that is gone is gone."""

    async def watch(self, on_change: Callable[[], None]) -> None:
        """Call `on_change` whenever its state may have changed (StateChanged, or the name
        changing hands)."""


class Cards(Protocol):
    """Where the data of a card comes from (Home Assistant)."""

    async def card_for(self, answer: events.IntentDone) -> Card | None:
        """The card for an answer, or None when the answer has none or its data cannot be had.
        Never raises."""


class Overlay(Protocol):
    async def start(self, appearance: dict[str, Any]) -> None: ...

    async def stop(self) -> None: ...


class SettingsStore(Protocol):
    def load(self) -> Settings: ...

    def save(self, settings: Settings) -> None: ...


class SettingsWindow(Protocol):
    """The settings program: one at a time."""

    async def open(self) -> None:
        """Start it, or raise the one that runs. OSError when it cannot be started."""

    async def close(self) -> None: ...


class Updates(Protocol):
    """The nightly update unit and its timer (the timer enabled: automatic updates are on)."""

    def status(self) -> dict[str, Any]:
        """What the last update run did (update.status)."""

    async def automatic(self) -> bool: ...

    async def set_automatic(self, on: bool) -> None:
        """Enable or disable the timer. OSError when systemd refuses."""

    async def start(self) -> None:
        """Start one update run now. OSError when systemd refuses."""
