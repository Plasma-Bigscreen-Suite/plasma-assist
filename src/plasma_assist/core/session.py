"""The session: what state a turn is in, and what has to happen next.

A turn is one question and its answer: idle → wake → listening → processing → responding or
executing → idle, with `error` on failure and `cancel` from anywhere. `Session` does no I/O and
reads no clock: every input carries `now`, and every input returns the effects the service has to
carry out, in order. `deadline` says when `tick` has to be called next.

The one rule that matters most is here: a turn asks Home Assistant for at most one pipeline run,
and ends the audio of that run at most once, whatever arrives in whatever order. So what was said
is sent once, and acted on once.

A turn listens in one of two modes. `listen` (the default) ends when Home Assistant hears the end
of speech, or after `listen_timeout`. `hold` is push-to-talk: the turn takes audio for as long as
the remote's button is held, with no end-of-speech detection, and `finish` (the button let go)
ends the audio and lets Home Assistant answer. A held turn asks Home Assistant for its run only
once it has been held for MIN_HOLD, so a brush of the button sends nothing; one finished sooner is
cancelled. It ends by itself after `max_hold`, as if `finish` had come.

Other programs give way while a turn listens and answers: media players that play are paused
first (`pause_playback`), then whatever still sounds is turned down (`ducking`). When the turn
ends, after its answer was spoken, the sound comes back up and then the players play again. A
question asked back keeps the exchange going: a follow-up or reply turn, and the wait for a press
in between, leave them as they are, and they come back once, when the exchange ends (answered
without a further question, cancelled, failed, the prompt dismissed or its time over).

When Home Assistant asks a question back, `follow_up` says what happens once the answer has been
spoken. Home Assistant says so itself, with `continue_conversation: true` in `intent-end`; nothing
is read into the words of the answer, and a turn in which nothing was understood never asks back.

`auto` (the default): one follow-up turn listens, in the same conversation, once the question has
been spoken to its end (or read, with speech off). It opens only in an exchange a person started
(the button, the wake word, the command line; never one Home Assistant started), only while a turn
could start at all (`can_listen`), and never after a question that could not be played. It listens
for at most FOLLOW_UP_WINDOW seconds: Home Assistant ends it sooner when the person stops
speaking, and if nobody spoke the exchange ends without a word. Each decision is used once: a
further follow-up needs a further answer from the person and a further decision.

`press`: the turn ends as any other, and `awaiting_reply` is true for `reply_window` seconds
(never longer than the conversation), so the screen can ask for a press; a press within the
conversation window answers in the same conversation. `dismiss` (the remote's Back button sends
`cancel` then) ends the wait and the conversation, so the next press starts a new one.

A press of the button (`toggle`) does what fits the state. While the person's own turn listens it
sends what was heard. Anywhere else in a turn (thinking, the answer being spoken or carried out,
an error on screen, a follow-up turn listening) it starts over: the old turn stops, its voice is
silenced, its conversation is forgotten, and a new turn listens for a new request at once (other
programs stay paused and ducked). Nothing of the old turn is acted on afterwards: its events are
no longer this turn's. When idle the caller starts a turn, as `activate`.

The microphone is needed only while a turn takes audio (`hearing`): it is closed while thinking
and answering, so the next turn opens it afresh.

A turn handed over by Couchloom Cast (`open`, remote.py) has an `Origin`: a phone's microphone or a
typed request. It continues the conversation its caller names and leaves the television's own alone,
never opens a follow-up turn, and a held one asks for its run at once (the phone knows already that
its button is held). What its caller is told is read from `progress`.

Media players are not paused for such a turn. Its request is often about what plays ("pause", "next"),
and Home Assistant does that only to a player that plays; and a player that the request paused must
stay paused, which a pause and a resume of our own around it could undo. Other sound, the players'
too, is turned down instead: from the start while a phone listens, so that its microphone hears the
person and not the television, and for a typed request only when the answer is spoken. With `ducking`
off, the players that play then are paused for the spoken answer (`pause_playback`). What an earlier
exchange at the television had paused plays again before the turn starts.
"""

from dataclasses import dataclass, field

from . import events, remote
from .remote import LOCAL, Origin
from .settings import AUTO, Settings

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
# How the codes of a failed text to speech start.
SPEECH_FAILURE = "tts-"
# A held turn let go sooner than this after it began was a brush of the button: nothing is sent.
MIN_HOLD = 0.3
HOLD = "hold"
LISTEN = "listen"
# What a press of the button did (toggle).
ACTIVATE, SEND, RESTART, CANCEL = "activate", "send", "restart", "cancel"
# A follow-up turn listens no longer than this, whatever `listen_timeout` says.
FOLLOW_UP_WINDOW = 15.0
# Who may start an exchange that a follow-up turn can continue: a person at the television.
PEOPLE = ("remote", "wake_word", "cli")


def reading_time(text: str) -> float:
    """How long an answer stays on screen to be read, in seconds."""
    return min(READ_MAX, READ_BASE + READ_PER_CHAR * len(text))


# Effects: what the service does for the session.
@dataclass(frozen=True)
class StartRun:
    """Ask Home Assistant for a pipeline run that starts with speech to text."""

    turn: int
    conversation_id: str | None
    # Push-to-talk: Home Assistant must not end the audio when it hears silence.
    hold: bool = False
    # A typed request: the run starts with the agent, and takes no audio.
    text: str | None = None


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
class Pause:
    """Pause the media players that play now, and remember which."""


@dataclass(frozen=True)
class Resume:
    """Play again the players paused by `Pause` that were left untouched since."""


@dataclass(frozen=True)
class Caption:
    """What the person said: provisional (a local recogniser's guess) or final (Home Assistant's)."""

    text: str
    final: bool


@dataclass(frozen=True)
class Say:
    """Text for the response panel: the answer, or what went wrong."""

    text: str


Effect = (
    StartRun | EndAudio | CancelRun | Play | StopPlayback | Duck | Unduck | Pause | Resume | Caption | Say
)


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
    # The answer is whole (what came before was a part of it) and has words.
    answered: bool = False
    follow_up: bool = False
    held: bool = False
    since: float = 0.0
    released: bool = False
    # A follow-up turn: opened by a question asked back, not by a person.
    follow: bool = False
    # Home Assistant heard the person speak, and understood words.
    speech: bool = False
    heard: bool = False
    # The answer was spoken to its end.
    spoken: bool = False
    # A turn from Couchloom Cast: where it comes from, the words typed, the conversation it is in.
    origin: Origin = LOCAL
    text: str | None = None
    conversation_id: str | None = None
    # What was heard: a guess of the local recogniser until `final`.
    transcript: str = ""
    final: bool = False
    result: events.IntentDone | None = None
    failure: str | None = None
    # The request had reached the agent when the turn failed, or may have.
    sent: bool = False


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
    # A question asked back waits for a press until then (follow_up "press"); None: not waiting.
    reply_until: float | None = None
    # Players were paused, and other sound ducked, for the exchange in progress (a turn, and the
    # questions asked back after it): they come back at its end even if `pause_playback` or
    # `ducking` was turned off meanwhile.
    _paused: bool = False
    _ducked: bool = False
    # What started the exchange in progress (the source of its first turn).
    _origin: str | None = None
    # Whether a turn could start now (microphone there and not muted, Home Assistant connected,
    # session not locked): kept up to date by the service. A follow-up turn needs it.
    can_listen: bool = True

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

    @property
    def mode(self) -> str | None:
        """How the turn in progress listens (`listen` or `hold`), or None when idle."""
        turn = self._turn
        if turn is None:
            return None
        return HOLD if turn.held else LISTEN

    @property
    def holding(self) -> bool:
        """Whether a held turn still takes audio: its button has not been let go."""
        turn = self._turn
        return bool(turn and turn.held and not turn.released and self.state in (WAKE, LISTENING))

    @property
    def collecting(self) -> bool:
        """Whether captured audio is kept for a run that has not started yet."""
        turn = self._turn
        return self.state == WAKE and turn is not None and not turn.released

    @property
    def hearing(self) -> bool:
        """Whether the turn takes audio now, so the microphone has to be open for it."""
        return self.collecting or self.state == LISTENING

    @property
    def awaiting_reply(self) -> bool:
        """Whether a question Home Assistant asked back waits for a press of the button."""
        return self.reply_until is not None

    @property
    def origin(self) -> Origin:
        """Where the turn in progress comes from."""
        return self._turn.origin if self._turn else LOCAL

    @property
    def showing(self) -> bool:
        """Whether the turn is over but for its answer (or error) being read: nothing runs or is
        spoken any more, so a turn from Couchloom Cast may take its place."""
        turn = self._turn
        if turn is None:
            return False
        return self.state == ERROR or (
            self.state in (RESPONDING, EXECUTING) and turn.run_ended and not turn.playing
        )

    @property
    def progress(self) -> remote.Progress | None:
        """How far the turn in progress is, for the caller that handed it over."""
        turn = self._turn
        if turn is None:
            return None
        return remote.Progress(
            state=LISTENING if self.state in (WAKE, LISTENING) else self.state,
            transcript=turn.transcript,
            final=turn.final,
            answer=turn.answer,
            result=turn.result,
            follow_up=turn.result is not None and turn.result.continue_conversation and turn.heard,
            failure=turn.failure,
            sent=turn.sent,
        )

    def conversation(self, now: float) -> bool:
        """Whether the next turn continues the last conversation."""
        return self.conversation_id is not None and now < self.conversation_until

    def accepts_wake_word(self, now: float) -> bool:
        """Whether a wake word heard now starts a turn (never while the assistant speaks)."""
        return self.state == IDLE and now >= self._quiet_until

    # Inputs.

    def activate(self, source: str, now: float, mode: str = LISTEN) -> list[Effect]:
        """The remote, the command line, Home Assistant or the local wake word asks for a turn.
        A turn in progress is left alone: activating twice does not start a second run."""
        if self.state != IDLE:
            return []
        return self._begin(source, now, held=mode == HOLD)

    def open(self, request: remote.OpenRequest, now: float) -> list[Effect]:
        """Couchloom Cast hands a turn over, when idle or while the last answer is only shown
        (`showing`), which it replaces: what is ducked then stays so, what is paused plays again."""
        if self._turn is not None:
            self.hand_over(now)
        effects = self.give_back() if self._paused else []
        self.turns += 1
        self.reply_until = None
        self._origin = remote.SOURCE
        self._turn = _Turn(
            self.turns,
            remote.SOURCE,
            held=request.mode == HOLD,
            since=now,
            origin=request.origin,
            text=request.text,
            conversation_id=request.conversation_id,
        )
        if request.text is None:
            effects += self._duck()
        return [*effects, *self._request_run(now)]

    def end_audio(self, now: float) -> list[Effect]:
        """The caller of a turn that listens has no more audio."""
        return self._release(now) if self.state == LISTENING else []

    def hand_over(self, now: float) -> list[Effect]:
        """The turn stops where it is and another takes its place at once: other programs stay
        paused and ducked for that one. `give_back` puts them back if it does not start after all."""
        turn = self._turn
        if turn is None:
            return []
        done = "done" if self.showing else "cancelled"
        self.last_outcome = "error" if self.state == ERROR else done
        effects = self._stop(turn, now)
        self._turn = None
        self._enter(IDLE, None)
        return effects

    def finish(self, now: float) -> tuple[str, list[Effect]]:
        """The button of a held turn was let go: what was heard is sent, and Home Assistant
        answers. "sent"; "too_short" when it was held less than MIN_HOLD (then the turn is
        cancelled and nothing was sent); "nothing" when no turn is held."""
        turn = self._turn
        if turn is None or not self.holding:
            return "nothing", []
        assert turn is not None
        if now - turn.since < MIN_HOLD:
            return "too_short", self._finish(now, follow_up=False, outcome="cancelled")
        return "sent", self._release(now)

    def toggle(self, now: float) -> tuple[str, list[Effect]]:
        """A press of the button during a turn: what it did (SEND or RESTART) and the effects.
        When idle nothing happens here (CANCEL): the caller starts a turn, as `activate`."""
        if self._turn is None:
            return CANCEL, []
        if self.restarts:
            return RESTART, self._restart(now)
        return SEND, self._release(now)

    @property
    def restarts(self) -> bool:
        """Whether a press now starts over with a new request (else, in a turn, it sends what was
        heard)."""
        turn = self._turn
        if turn is None:
            return False
        return turn.follow or not (self.collecting or self.state == LISTENING)

    def dismiss(self) -> tuple[bool, list[Effect]]:
        """The question asked back is not answered: the wait ends, and so do the conversation and
        the exchange (other programs come back). Whether there was one to dismiss, and the
        effects."""
        if self.state != IDLE or not self.awaiting_reply:
            return False, []
        self.reply_until = None
        self.deadline = None
        self.conversation_id = None
        self.conversation_until = 0.0
        return True, self.give_back()

    def end(self, now: float) -> tuple[bool, list[Effect]]:
        """Back while the assistant is on screen: the turn stops (its run is cancelled, its voice
        silenced), a question waiting for a press is dismissed, and the conversation is forgotten,
        so the next press starts a new one. Whether there was a turn or a question to end."""
        if self.state == IDLE:
            return self.dismiss()
        effects = self.cancel(now)
        self.conversation_id = None
        self.conversation_until = 0.0
        return True, effects

    def heard_by_home_assistant(self, now: float) -> list[Effect]:
        """Home Assistant detected the wake word in the run that was streaming all along: that run
        becomes the turn's run and goes on into speech to text, so no new run is asked for."""
        if self.state != IDLE:
            return []
        self.turns += 1
        self.reply_until = None
        # The person said the wake word: theirs, though Home Assistant heard it.
        self._origin = "wake_word"
        self._turn = _Turn(self.turns, "home_assistant", run_requested=True, run_started=True)
        effects = self._give_way()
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
            if update.code.startswith(SPEECH_FAILURE) and turn.answered:
                # Only the voice is missing: the answer stays, to be read. As after speech that could
                # not be played, a question is not listened for (one still being spoken is).
                turn.run_ended = True
                turn.follow_up = turn.follow_up and turn.playing
                return self._settle(now)
            return self._fail(update.code, now)
        if isinstance(update, events.RunStarted):
            if turn.text is not None and not turn.run_started:
                turn.run_started = turn.heard = turn.final = True
                turn.transcript = turn.text
                self._enter(PROCESSING, now + self.settings.response_timeout)
                return [Caption(turn.text, True)]
            if self.state != WAKE or turn.run_started:
                return []
            turn.run_started = True
            if update.handler_id is None:
                # A run that cannot take audio is of no use to a voice turn.
                return self._fail("unknown", now)
            if not turn.held:
                window = self.settings.listen_timeout
                self._enter(LISTENING, now + (min(window, FOLLOW_UP_WINDOW) if turn.follow else window))
                # Sent with a press while Home Assistant was starting the run: the end, at once.
                return self._end_audio(now) if turn.released else []
            self._enter(LISTENING, max(now, turn.since + self.settings.max_hold))
            # Let go while Home Assistant was starting the run: what was kept goes, then the end.
            return self._end_audio(now) if turn.released else []
        if isinstance(update, events.SpeechStarted):
            turn.speech = True
            return []
        if isinstance(update, events.SpeechEnded):
            # A held turn listens until the button is let go, whatever pause Home Assistant hears.
            return self._end_audio(now) if self.state == LISTENING and not self.holding else []
        if isinstance(update, events.Transcript):
            effects = self._end_audio(now) if self.state == LISTENING else []
            turn.heard = turn.heard or bool(update.text.strip())
            turn.transcript, turn.final = update.text, True
            return [*effects, Caption(update.text, True)]
        if isinstance(update, events.ResponseDelta):
            if self.state not in (LISTENING, PROCESSING, RESPONDING):
                return []
            effects = self._end_audio(now) if self.state == LISTENING else []
            turn.answer = (turn.answer + update.text)[: events.MAX_TEXT]
            self._enter(RESPONDING, now + self.settings.response_timeout)
            return [*effects, Say(turn.answer)]
        if isinstance(update, events.IntentDone):
            effects = self._end_audio(now) if self.state == LISTENING else []
            turn.answer = update.text or turn.answer
            turn.result = update
            turn.answered = bool(turn.answer)
            # Home Assistant's own decision, and only about words the person said in this turn.
            turn.follow_up = update.continue_conversation and turn.heard and not turn.origin.remote
            if update.conversation_id and not turn.origin.remote:
                self.conversation_id = update.conversation_id
                self.conversation_until = now + self.settings.conversation_window
            self._enter(EXECUTING if update.action else RESPONDING, now + self.settings.response_timeout)
            return [*effects, Say(turn.answer)]
        if isinstance(update, events.SpeechReady):
            if self.state not in (RESPONDING, EXECUTING) or not self.settings.tts or turn.playing:
                return []
            turn.playing = True
            effects = []
            if turn.origin.remote:
                effects = self._duck() if self.settings.ducking or self._ducked else self._pause()
            return [*effects, Play(update.url)]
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
        if self._turn is not None:
            self._turn.transcript = text
        return [Caption(text, False)]

    def playback_finished(self, now: float, ok: bool = True) -> list[Effect]:
        """The spoken answer ended. One that could not be played (`ok` false) ends the exchange:
        a question asked back is not listened for, since the person never heard it."""
        turn = self._turn
        if turn is None or not turn.playing:
            return []
        turn.playing = False
        turn.spoken = ok
        if not ok:
            turn.follow_up = False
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
        if self.state == IDLE:
            # The question asked back is no longer waited for (a press still continues the
            # conversation within its window): the exchange is over.
            self.reply_until = None
            self.deadline = None
            return self.give_back()
        if self.state == WAKE:
            turn = self._turn
            if turn is not None and not turn.run_requested:
                # Held for MIN_HOLD: not a brush, so Home Assistant is asked for the run now.
                return self._request_run(now)
            return self._fail("timeout", now)
        if self.state == LISTENING:
            turn = self._turn
            if turn is not None and turn.follow and not turn.speech:
                # Nobody answered the question asked back: the exchange is over, without a word.
                return self._finish(now, follow_up=False, outcome="done")
            # The person kept talking, the room is loud, or the button was held for max_hold:
            # what was heard so far is the command.
            return self._release(now)
        if self.state == ERROR:
            return self._finish(now, follow_up=False, outcome="error")
        if self.state in (RESPONDING, EXECUTING) and self._turn and self._turn.run_ended:
            # Read long enough, or spoken for longer than any answer takes (then it is stopped).
            return self._finish(now, follow_up=self._turn.follow_up, outcome="done")
        # PROCESSING, or an answer whose run never ended.
        return self._fail("timeout", now)

    # Inside.

    def _begin(self, source: str, now: float, held: bool = False) -> list[Effect]:
        self.turns += 1
        self.reply_until = None
        self._origin = source
        self._turn = _Turn(self.turns, source, held=held, since=now)
        effects = self._give_way()
        if held:
            # The audio is kept here until the button has been held for MIN_HOLD.
            self._enter(WAKE, now + MIN_HOLD)
            return effects
        return [*effects, *self._request_run(now)]

    def _give_way(self) -> list[Effect]:
        """Other programs give way to a new turn: players pause first, then the rest is ducked. A
        reply to a question asked back finds them so already, and does not do it again."""
        return [*self._pause(), *self._duck()]

    def _pause(self) -> list[Effect]:
        if self._paused or not self.settings.pause_playback:
            return []
        self._paused = True
        return [Pause()]

    def _duck(self) -> list[Effect]:
        if self._ducked or not self.settings.ducking:
            return []
        self._ducked = True
        return [Duck()]

    def give_back(self) -> list[Effect]:
        """The exchange is over: the volumes come back up first, so a player plays again at its
        own volume, then the players paused for it play again."""
        effects: list[Effect] = []
        if self._ducked:
            self._ducked = False
            effects.append(Unduck())
        if self._paused:
            self._paused = False
            effects.append(Resume())
        return effects

    @property
    def _may_follow_up(self) -> bool:
        """Whether a follow-up turn may open: a person started the exchange, and a turn could
        start now."""
        return self._origin in PEOPLE and self.can_listen

    def _restart(self, now: float) -> list[Effect]:
        """The turn stops where it is, and a new one listens for a new request: a new
        conversation, started by the person. Other programs stay paused and ducked."""
        turn = self._turn
        assert turn is not None
        effects = self._stop(turn, now)
        self.last_outcome = "error" if self.state == ERROR else "cancelled"
        self.conversation_id = None
        self.conversation_until = 0.0
        self.reply_until = None
        self._origin = "remote"
        self.turns += 1
        self._turn = _Turn(self.turns, "remote", since=now)
        return [*effects, *self._give_way(), *self._request_run(now)]

    def _request_run(self, now: float) -> list[Effect]:
        turn = self._turn
        assert turn is not None
        turn.run_requested = True
        conversation = self.conversation_id if self.conversation(now) else None
        if turn.origin.remote:
            conversation = turn.conversation_id
        # A typed request has nothing to listen to.
        self._enter(WAKE if turn.text is None else PROCESSING, now + START_TIMEOUT)
        return [StartRun(turn.number, conversation, hold=turn.held, text=turn.text)]

    def _release(self, now: float) -> list[Effect]:
        """The end of the audio of a turn that listens (or of a held one in any state)."""
        turn = self._turn
        assert turn is not None
        turn.released = True
        if self.state == LISTENING:
            return self._end_audio(now)
        # Still waiting for the run: the audio kept so far is sent once it starts, then the end.
        return [] if turn.run_requested else self._request_run(now)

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
        if turn.spoken and turn.follow_up and self.settings.follow_up == AUTO and self._may_follow_up:
            # The question was heard to its end: the follow-up turn listens now, not after the
            # time it takes to read.
            return self._finish(now, follow_up=True, outcome="done")
        self.deadline = now + reading_time(turn.answer)
        return []

    def _fail(self, code: str, now: float) -> list[Effect]:
        turn = self._turn
        assert turn is not None
        turn.failure = code
        turn.sent = self._reached_agent(turn, code)
        effects = self._stop(turn, now)
        self.last_outcome = "error"
        self._enter(ERROR, now + ERROR_HOLD)
        return [*effects, Say(events.message_for(code))]

    @staticmethod
    def _reached_agent(turn: _Turn, code: str) -> bool:
        """Whether the agent had the request when the turn failed. In doubt it had: what it was asked
        may have been done."""
        if turn.text is not None:
            # A run that was refused never started; one that was not answered may have.
            return turn.run_started or code in ("connection-lost", "timeout")
        return turn.final or (turn.audio_ended and not code.startswith("stt-"))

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
        asked_back = follow_up and self.conversation(now)
        if asked_back and self.settings.follow_up == AUTO:
            if not self._may_follow_up:
                # Nobody at the television started this, or no turn could start: no microphone.
                return [*effects, *self.give_back()]
            # Home Assistant asked a question back: listen again, in the same conversation. The
            # other programs stay ducked and paused, so the new turn does not duck or pause them a
            # second time.
            self.turns += 1
            self._turn = _Turn(self.turns, "follow_up", since=now, follow=True)
            return [*effects, *self._request_run(now)]
        if asked_back:
            # The reply comes with a press of the button; until then other programs stay paused
            # and ducked.
            self.reply_until = min(now + self.settings.reply_window, self.conversation_until)
            self.deadline = self.reply_until
            return effects
        return [*effects, *self.give_back()]
