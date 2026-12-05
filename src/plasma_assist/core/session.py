"""The session: what state a turn is in, and what has to happen next.

A turn is one question and its answer: idle → wake → listening → processing → responding or
executing → idle, with `error` on failure and `cancel` from anywhere. `Session` does no I/O and
reads no clock: every input carries `now`, and every input returns the effects the service has to
carry out, in order. `deadline` says when `tick` has to be called next.

The one rule that matters most is here: a turn asks Home Assistant for at most one pipeline run,
and ends the audio of that run at most once, whatever arrives in whatever order. So what was said
is sent once, and acted on once.
"""

from dataclasses import dataclass, field

from . import events
from .settings import Settings

IDLE = "idle"
WAKE = "wake"
LISTENING = "listening"
PROCESSING = "processing"
RESPONDING = "responding"
EXECUTING = "executing"
ERROR = "error"
STATES = (IDLE, WAKE, LISTENING, PROCESSING, RESPONDING, EXECUTING, ERROR)

# How long Home Assistant may take to accept a run (`run-start`), in seconds.
START_TIMEOUT = 8.0
# How long an error stays on screen.
ERROR_HOLD = 4.0
# An answer that is not spoken stays on screen long enough to be read: a base and a time per
# character, at most READ_MAX. Television text is read from across the room.
READ_BASE, READ_PER_CHAR, READ_MAX = 3.0, 0.05, 12.0
# After the assistant stops speaking, the wake word is not listened for this long, so the end
# of its own voice (and the room's echo of it) cannot wake it again.
SPEECH_QUIET = 0.75
# A spoken answer that has not ended after this long is stopped (a player that never returns).
PLAYBACK_MAX = 120.0
# Home Assistant's answer when another device already took this wake-up: not an error to show.
DUPLICATE = "duplicate_wake_up_detected"


# Effects: what the service does for the session.
@dataclass(frozen=True)
class StartRun:
    """Ask Home Assistant for a pipeline run that starts with speech to text."""

    turn: int
    conversation_id: str | None


@dataclass(frozen=True)
class EndAudio:
    """Send the end of the audio of the turn's run (a frame with the handler id only)."""

    turn: int


@dataclass(frozen=True)
class CancelRun:
    turn: int


@dataclass(frozen=True)
class Play:
    url: str


@dataclass(frozen=True)
class StopPlayback:
    pass


@dataclass(frozen=True)
class Duck:
    pass


@dataclass(frozen=True)
class Unduck:
    pass


@dataclass(frozen=True)
class Caption:
    """What the person said: provisional (a local recogniser's guess) or final (Home Assistant's)."""

    text: str
    final: bool


@dataclass(frozen=True)
class Say:
    """Text for the response panel: the answer, or what went wrong."""

    text: str


Effect = StartRun | EndAudio | CancelRun | Play | StopPlayback | Duck | Unduck | Caption | Say


@dataclass
class _Turn:
    number: int
    source: str
    run_requested: bool = False
    run_started: bool = False
    audio_ended: bool = False
    run_ended: bool = False
    playing: bool = False
    answer: str = ""
    follow_up: bool = False


@dataclass
class Session:
    settings: Settings = field(default_factory=Settings)
    state: str = IDLE
    deadline: float | None = None
    conversation_id: str | None = None
    conversation_until: float = 0.0
    turns: int = 0
    # How the most recent activation ended: "done", "cancelled", "error", or None before the first.
    # Set before the state goes back to idle, so a watcher of the state can read it then.
    last_outcome: str | None = None
    _turn: _Turn | None = None
    _quiet_until: float = 0.0

    # Questions.

    @property
    def turn(self) -> int | None:
        """The number of the turn in progress, or None when idle."""
        return self._turn.number if self._turn else None

    @property
    def streaming(self) -> bool:
        """Whether captured audio goes to Home Assistant right now."""
        turn = self._turn
        return bool(turn and turn.run_started and not turn.audio_ended and self.state == LISTENING)

    def conversation(self, now: float) -> bool:
        """Whether the next turn continues the last conversation."""
        return self.conversation_id is not None and now < self.conversation_until

    def accepts_wake_word(self, now: float) -> bool:
        """Whether a wake word heard now starts a turn (never while the assistant speaks)."""
        return self.state == IDLE and now >= self._quiet_until

    # Inputs.

    def activate(self, source: str, now: float) -> list[Effect]:
        """The remote, the command line, Home Assistant or the local wake word asks for a turn.
        A turn in progress is left alone: activating twice does not start a second run."""
        if self.state != IDLE:
            return []
        return self._begin(source, now)

    def heard_by_home_assistant(self, now: float) -> list[Effect]:
        """Home Assistant detected the wake word in the run that was streaming all along: that run
        becomes the turn's run and goes on into speech to text, so no new run is asked for."""
        if self.state != IDLE:
            return []
        self.turns += 1
        self._turn = _Turn(self.turns, "home_assistant", run_requested=True, run_started=True)
        effects: list[Effect] = [Duck()] if self.settings.ducking else []
        self._enter(LISTENING, now + self.settings.listen_timeout)
        return effects

    def update(self, update: events.Update, now: float) -> list[Effect]:
        """An event of the turn's run (or the failure of its connection)."""
        turn = self._turn
        if turn is None or self.state == ERROR:
            return []
        if isinstance(update, events.Failed):
            if update.code == DUPLICATE:
                # Another satellite heard the same wake word first and has the command.
                return self._finish(now, follow_up=False, outcome="cancelled")
            return self._fail(update.code, now)
        if isinstance(update, events.RunStarted):
            if self.state != WAKE or turn.run_started:
                return []
            turn.run_started = True
            if update.handler_id is None:
                # A run that cannot take audio is of no use to a voice turn.
                return self._fail("unknown", now)
            self._enter(LISTENING, now + self.settings.listen_timeout)
            return []
        if isinstance(update, events.SpeechEnded):
            return self._end_audio(now) if self.state == LISTENING else []
        if isinstance(update, events.Transcript):
            effects = self._end_audio(now) if self.state == LISTENING else []
            return [*effects, Caption(update.text, True)]
        if isinstance(update, events.ResponseDelta):
            if self.state not in (LISTENING, PROCESSING, RESPONDING):
                return []
            effects = self._end_audio(now) if self.state == LISTENING else []
            turn.answer += update.text
            self._enter(RESPONDING, now + self.settings.response_timeout)
            return [*effects, Say(turn.answer)]
        if isinstance(update, events.IntentDone):
            effects = self._end_audio(now) if self.state == LISTENING else []
            turn.answer = update.text or turn.answer
            turn.follow_up = update.continue_conversation
            if update.conversation_id:
                self.conversation_id = update.conversation_id
                self.conversation_until = now + self.settings.conversation_window
            self._enter(EXECUTING if update.action else RESPONDING, now + self.settings.response_timeout)
            return [*effects, Say(turn.answer)]
        if isinstance(update, events.SpeechReady):
            if self.state not in (RESPONDING, EXECUTING) or not self.settings.tts or turn.playing:
                return []
            turn.playing = True
            return [Play(update.url)]
        if isinstance(update, events.RunEnded):
            turn.run_ended = True
            if self.state in (RESPONDING, EXECUTING):
                return self._settle(now)
            return self._fail("unknown", now)
        # WakeDetected comes only from a run streaming for the wake word: see heard_by_home_assistant.
        return []

    def caption(self, text: str) -> list[Effect]:
        """A guess of the local recogniser while the person speaks."""
        if self.state != LISTENING or not text:
            return []
        return [Caption(text, False)]

    def playback_finished(self, now: float) -> list[Effect]:
        turn = self._turn
        if turn is None or not turn.playing:
            return []
        turn.playing = False
        self._quiet_until = now + SPEECH_QUIET
        return self._settle(now) if turn.run_ended else []

    def cancel(self, now: float) -> list[Effect]:
        """Stop everything; the state goes back to idle at once."""
        # A cancel during the error hold does not change how that activation ended.
        return self._finish(now, follow_up=False, outcome="error" if self.state == ERROR else "cancelled")

    def tick(self, now: float) -> list[Effect]:
        """Call when `deadline` has passed."""
        if self.deadline is None or now < self.deadline:
            return []
        if self.state == WAKE:
            return self._fail("timeout", now)
        if self.state == LISTENING:
            # The person kept talking, or the room is loud: what was heard so far is the command.
            effects = self._end_audio(now)
            return effects
        if self.state == ERROR:
            return self._finish(now, follow_up=False, outcome="error")
        if self.state in (RESPONDING, EXECUTING) and self._turn and self._turn.run_ended:
            # Read long enough, or spoken for longer than any answer takes (then it is stopped).
            return self._finish(now, follow_up=self._turn.follow_up, outcome="done")
        # PROCESSING, or an answer whose run never ended.
        return self._fail("timeout", now)

    # Inside.

    def _begin(self, source: str, now: float) -> list[Effect]:
        self.turns += 1
        self._turn = _Turn(self.turns, source, run_requested=True)
        conversation = self.conversation_id if self.conversation(now) else None
        effects: list[Effect] = [Duck()] if self.settings.ducking else []
        effects.append(StartRun(self.turns, conversation))
        self._enter(WAKE, now + START_TIMEOUT)
        return effects

    def _enter(self, state: str, deadline: float | None) -> None:
        self.state = state
        self.deadline = deadline

    def _end_audio(self, now: float) -> list[Effect]:
        turn = self._turn
        assert turn is not None
        # Only ever called while listening, which a turn enters once: so this happens once a turn.
        self._enter(PROCESSING, now + self.settings.response_timeout)
        turn.audio_ended = True
        return [EndAudio(turn.number)]

    def _settle(self, now: float) -> list[Effect]:
        """The run is over: leave the answer up for as long as it takes to read."""
        turn = self._turn
        assert turn is not None
        if turn.playing:
            # The end of the speech ends the turn; PLAYBACK_MAX if it never comes.
            self.deadline = now + PLAYBACK_MAX
            return []
        reading = min(READ_MAX, READ_BASE + READ_PER_CHAR * len(turn.answer))
        self.deadline = now + reading
        return []

    def _fail(self, code: str, now: float) -> list[Effect]:
        turn = self._turn
        assert turn is not None
        effects = self._stop(turn, now)
        self.last_outcome = "error"
        self._enter(ERROR, now + ERROR_HOLD)
        return [*effects, Say(events.message_for(code))]

    def _stop(self, turn: _Turn, now: float) -> list[Effect]:
        """Undo what the turn started that is still going."""
        effects: list[Effect] = []
        if turn.run_requested and not turn.run_ended:
            turn.run_ended = True
            effects.append(CancelRun(turn.number))
        if turn.playing:
            turn.playing = False
            # The voice stops now; the room's echo of it must not wake the assistant either.
            self._quiet_until = now + SPEECH_QUIET
            effects.append(StopPlayback())
        return effects

    def _finish(self, now: float, follow_up: bool, outcome: str) -> list[Effect]:
        turn = self._turn
        if turn is None:
            return []
        self.last_outcome = outcome
        effects = self._stop(turn, now)
        self._turn = None
        self._enter(IDLE, None)
        if follow_up and self.conversation(now):
            # Home Assistant asked a question back: listen again, in the same conversation. The
            # other programs stay ducked, so the new turn does not duck them a second time.
            self.turns += 1
            self._turn = _Turn(self.turns, "follow_up", run_requested=True)
            self._enter(WAKE, now + START_TIMEOUT)
            return [*effects, StartRun(self.turns, self.conversation_id)]
        if self.settings.ducking:
            effects.append(Unduck())
        return effects
