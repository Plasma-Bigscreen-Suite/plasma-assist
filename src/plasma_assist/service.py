"""The service: commands in, session effects out, carried out through the ports.

Everything that touches the world goes through a port (ports.py), so this file runs against fakes
in the unit tests. The rules, from the plan's decisions:

- One consumer of the microphone (D7): captured chunks go through one queue to one pump task,
  which alone decides where a chunk goes: the idle ring and the local detector, Home Assistant's
  wake run, the turn buffer (state `wake`), the turn's run (state `listening`), or nowhere. A chunk
  has one destination, so it can never reach two runs.
- The detector is fed only while `Session.accepts_wake_word` (D9) and is reset whenever feeding
  resumes, so the assistant's own voice never reaches it.
- Every session call is followed by `_apply(effects)` in order, then `_reconcile()`.
- The settings window changes settings through `configure` and `reset_settings`, which check
  every value with the settings file's own rules and apply it at once (no restart).
- Push-to-talk (the remote's button held): `prepare` opens the microphone when the button goes
  down and keeps what it hears in memory, so the first word is in the held turn that starts a
  moment later; it closes again by itself after PREPARE_HOLD. A held turn belongs to the D-Bus
  connection that asked for it: when that connection goes away without `finish` (the remote's
  program stopped), the turn finishes as if it had been sent. Either way it ends after `max_hold`.
- The microphone is open only while a turn takes audio (or while `prepare` keeps sound, the
  microphone is tested, or a wake word is listened for): closed while thinking and answering, so
  a follow-up turn opens it afresh. A press that starts over while the microphone is open closes
  it first and drops what it had heard, so the new turn records from a new stream. Some USB
  microphones (the remote's) send silence once their stream has been open for a while.
- The spoken answer belongs to its turn: one still downloading when the turn was interrupted is
  never played, and a turn's events stop reaching the session once it is no longer the turn.
- Other programs give way to a turn (session.py): pausing the media players, ducking, and putting
  both back run one after another in the order the session asked, so a turn that ends while its
  players are still being paused plays them again only after they were paused.
- With the bridge, the sound output is asked for before the players are paused, and held until the
  exchange is over, follow-ups included. Only the voice waits for it, SOUND_WAIT at most, never
  the microphone; it is given back once the voice has stopped and the players paused here play.
- Updates that could not be switched to at night are tried again (by starting the update unit)
  when the computer wakes and when the assistant is idle again, unless automatic updates are off.
- What is on screen (`Presented`): a turn, an answer still shown, a question waiting for a press,
  the compact view brought back by Back, or a card the assistant opened on Glance. Back (`back`)
  takes away one thing per press: an open card first (closed on Glance; the compact view comes
  back with the same question and answer, nothing is asked again), then the compact view (the
  turn stops, the microphone closes, the voice is silenced, the conversation ends). A card closed
  on Glance itself (its own Back, while it has the keyboard) ends in the same place.
- Cards (cards.py): an answer whose data makes a card, and whose experience Glance offers in the
  card's presentation (interactive: over the application, with the keyboard), can be
  opened with `expand`. An offer belongs to its turn: once the turn is over, cancelled or
  followed by another, it is never opened. A new turn leaves an open card on Glance, as Glance's
  own; it is no longer the assistant's to close.
- Timers (core/timers.py): Home Assistant's Bigscreen integration reports the television's timers
  (`timer_event`). A timer started or changed while a turn is being answered (after the person
  was heard, before `intent-end`) belongs to that turn: its answer offers Glance's countdown.
  The countdown follows the timer: it closes when the timer is paused, cancelled or finished (the
  compact answer comes back, as after Back), and opens again with the new end when time is added.
  Closing it never touches the timer. Events outside a turn only keep the table; a finished timer
  is announced by the integration, not here.
- Turns from Couchloom Cast, a phone as the microphone or a typed request, are remote_input.py's.
  While one runs the television's microphone and its wake word are not listened to.
"""

import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import partial
from typing import Any

from .core import events, policy, protocol, session, timers
from .core import remote as cast
from .core import settings as rules
from .core.audio import LevelMeter, PreRoll, bytes_for
from .core.cards import Card
from .core.protocol import Refusal, ReplyCache
from .core.session import Session
from .core.settings import Settings
from .ports import (
    Capture,
    Cards,
    Ducker,
    Glance,
    GlanceError,
    Hold,
    HomeAssistant,
    Interruptions,
    Lock,
    MediaPlayers,
    Overlay,
    Partials,
    PipelineRun,
    Player,
    Publisher,
    SettingsStore,
    SettingsWindow,
    Unavailable,
    Updates,
    WakeWord,
)
from .remote_input import RemoteInput

log = logging.getLogger(__name__)

MUTATING = (
    "activate",
    "toggle",
    "prepare",
    "finish",
    "cancel",
    "back",
    "expand",
    "set_wake_word",
    "set_muted",
)
WAKE_BACKOFF = (1.0, 2.0, 5.0, 10.0, 30.0, 60.0)
# Home Assistant cannot listen for a wake word with this pipeline: stop trying.
WAKE_UNSUPPORTED = ("wake-engine-missing", "wake-provider-missing")
# A microphone test ends this long after the last request to keep it going, so a settings window
# that went away never leaves the microphone open.
MICROPHONE_TEST_HOLD = 2.0
# Reset to defaults leaves these alone: a muted microphone stays muted.
KEPT_ON_RESET = ("muted",)
# Idle again with a staged release waiting: at most one update run this often.
UPDATE_RETRY = 600.0
# `prepare` keeps the microphone open this long for the turn that the button is about to start; the
# sound heard meanwhile stays in memory only, and goes to Home Assistant only if a turn starts.
PREPARE_HOLD = 3.0
# Why the sound output is asked for, as the bridge lists it.
SOUND_REASON = "assist_speech"
# A spoken answer waits this long for the sound output, and is then tried without it.
SOUND_WAIT = 4.5
# After `List` failed, the bridge is asked once more what it holds after this long.
LIST_RETRY = 30.0
# Bus connections that went away lately: a held turn asked for by one of them finishes at once.
REMEMBERED_GONE = 64


@dataclass(frozen=True)
class Offer:
    """A card for the answer on screen. `key`: the turn and the exchange it belongs to."""

    key: tuple[int, int]
    card: Card
    question: str
    answer: str
    # The timer whose countdown the card is: its card follows the timer.
    timer: str | None = None


@dataclass(frozen=True)
class Shown:
    """A card the assistant opened on Glance, and the exchange it came from."""

    overlay_id: str
    experience: str
    question: str
    answer: str


@dataclass(frozen=True)
class Countdown:
    """A timer's countdown the assistant opened on Glance, and the end it shows (UTC seconds)."""

    overlay_id: str
    ends_at: int


def showing(state: dict[str, Any] | None, overlay_id: str) -> bool:
    """Whether Glance's state says it shows the overlay `overlay_id` (its top-level `experience`
    names only a fullscreen one, so the active overlay's id is what tells)."""
    active = state.get("active") if isinstance(state, dict) else None
    return isinstance(active, dict) and active.get("overlay_id") == overlay_id


def offers(state: dict[str, Any] | None, card: Card) -> bool:
    """Whether Glance can open `card` now: it answers, takes `open`, and has its experience, in
    the card's presentation when it lists the presentations it has. A Glance that does not list
    them is asked anyway; its refusal is passed on by `expand`."""
    if not isinstance(state, dict) or "open" not in (state.get("capabilities") or []):
        return False
    for item in state.get("experiences") or []:
        if isinstance(item, dict) and item.get("id") == card.experience:
            presentations = item.get("presentations")
            return not isinstance(presentations, list) or card.presentation in presentations
    return False


class Service:
    def __init__(
        self,
        *,
        store: SettingsStore,
        ha: HomeAssistant,
        capture: Capture,
        player: Player,
        ducker: Ducker,
        media: MediaPlayers,
        lock: Lock,
        overlay: Overlay,
        publisher: Publisher,
        window: SettingsWindow,
        updates: Updates,
        glance: Glance,
        cards: Cards,
        wake_word: Callable[[str], WakeWord],
        partials: Callable[[], Partials | None],
        microphone_present: Callable[[str | None], Awaitable[bool]],
        version: str,
        sound: Interruptions | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        executor: Callable[[Callable[[], Any]], Awaitable[Any]] | None = None,
    ) -> None:
        self.store = store
        self.ha = ha
        self.capture = capture
        self.player = player
        self.ducker = ducker
        self.media = media
        self.sound = sound
        self.lock = lock
        self.overlay = overlay
        self.publisher = publisher
        self.window = window
        self.glance = glance
        self.cards = cards
        self._make_wake_word = wake_word
        self._make_partials = partials
        self._microphone_present = microphone_present
        self.version = version
        self.clock = clock
        self.sleep = sleep
        self._executor = executor or self._thread
        self._threads = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recogniser")

        self.settings: Settings = store.load()
        self.session = Session(self.settings)
        self.replies = ReplyCache()
        self.microphone = True
        self.locked = False
        self.started = False
        self._busy = False
        self._published: tuple[str, bool] = ("", False)
        self._published_mode = ""
        self._published_awaiting = False
        self._streaming = False
        self._tasks: set[asyncio.Task[Any]] = set()
        # Pausing, ducking and putting them back: one at a time, in order.
        self._giving_way = asyncio.Lock()
        # The sound output held for the exchange, whether the bridge has answered (or was not
        # asked), and the exchange that may hold it: None once it is over.
        self._hold: Hold | None = None
        self._holding: object | None = None
        # The bridge was asked for the exchange and gave no hold.
        self._unanswered = False
        self._sound_answered = asyncio.Event()
        self._sound_answered.set()
        # Holds that came late and have no exchange yet: the one in progress takes one over, or they
        # are given back.
        self._overdue: list[Hold] = []
        # The bridge is to be asked again what it holds, after it could not say.
        self._listing: asyncio.Future[Any] | None = None
        # The start could not ask it: a turn had begun already.
        self._list_due = False
        # Stopping the voice, which has to be over before the sound output is given back.
        self._silencing: asyncio.Future[Any] | None = None
        self._timer: asyncio.Task[None] | None = None
        self._capturing: asyncio.Task[None] | None = None
        # The microphone has to be closed before the turn that just started may use it.
        self._reopen = False
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._pump: asyncio.Task[None] | None = None
        self.updates = updates
        self._update_tried: float | None = None
        self._testing_until: float | None = None
        self._test_task: asyncio.Task[None] | None = None
        self._prepared_until: float | None = None
        self._prepare_task: asyncio.Task[None] | None = None
        self._pressed = PreRoll(bytes_for(PREPARE_HOLD * 1000))
        self._caller: str | None = None
        self._holder: str | None = None
        self._gone: deque[str] = deque(maxlen=REMEMBERED_GONE)
        self.remote = RemoteInput(self)
        self._published_busy = False
        # The phone whose turn the exchange on screen is, "" for one from the television.
        self._from = self._published_from = ""

        # What is on screen besides the turn.
        self._question = ""
        self._answer = ""
        self._seen_turns = 0
        # Bumped when an exchange is cancelled or dismissed: its card offer lapses.
        self._generation = 0
        self._offer: Offer | None = None
        self._expanded: Shown | None = None
        self._opening = False
        self._recalled_until: float | None = None
        self._recall_task: asyncio.Task[None] | None = None
        self._published_view: tuple[bool, str, bool] = (False, "", False)
        # The television's timers, and the one started or changed by the turn being answered.
        self.timers = timers.Timers()
        self._turn_timer: tuple[tuple[int, int], str] | None = None
        # Countdowns opened on Glance, by timer id: they follow their timer even once a new turn
        # left them to Glance (a timer is paused or cancelled by voice, in a turn of its own).
        self._countdowns: dict[str, Countdown] = {}
        # The turn and exchange whose answer (intent-end) has come.
        self._answered: tuple[int, int] | None = None

        # Audio.
        self._ring = PreRoll(bytes_for(self.settings.preroll_ms))
        self._turn_audio = bytearray()
        self._meter = LevelMeter(clock)
        self._detector: WakeWord | None = None
        self._detector_model: str | None = None
        self._detector_fed = False
        self._captions: Partials | None = None
        self._captions_loaded = False
        self._unavailable: dict[str, str] = {}
        self._phrase: str | None = None

        # Runs.
        self._run: PipelineRun | None = None
        self._run_turn: int | None = None
        self._wake_run: PipelineRun | None = None
        self._wake_task: asyncio.Task[None] | None = None
        self._wake_ready = False
        self._wake_failures = 0
        self._ha_wake_unsupported = False
        # The device id the open wake run was started with (it carries the whole turn).
        self._wake_device: str | None = None

    # Start and stop.

    async def start(self) -> None:
        for problem in self.settings.problems:
            log.warning("settings: %s", problem)
        if self.sound is not None:
            await self.sound.watch(self._bridge_changed)
            # What an earlier run held. A turn that asked already keeps its hold.
            self._spawn(self._in_order(self._reconcile_sound))
        await self.ducker.recover()
        # A program an earlier run turned down may open its stream only later (at boot, after
        # the assistant): looked for from now on, not from the next turn.
        self._spawn(self.ducker.settle())
        await self.media.recover()
        self.locked = await self.lock.watch(self._on_lock)
        self.microphone = await self._microphone_present(self.settings.microphone)
        await self.overlay.start(self.settings.appearance())
        await self.glance.watch(self._glance_changed)
        self._pump = asyncio.create_task(self._pump_audio())
        self.started = True
        self._reconcile()

    async def stop(self) -> None:
        run, self._run = self._run, None
        await self.remote.close()
        if run is not None:
            await self._quietly(run.cancel())
        self._apply(self.session.cancel(self.clock()))
        await self._close_wake_run()
        tasks = [
            self._timer,
            self._pump,
            self._test_task,
            self._prepare_task,
            self._recall_task,
            *self._tasks,
        ]
        for task in tasks:
            if task is not None:
                task.cancel()
        await asyncio.gather(*[t for t in tasks if t], return_exceptions=True)
        if self._capturing is not None:
            await asyncio.gather(self._capturing, return_exceptions=True)
        await self.capture.stop()
        await self.player.stop()
        self._holding = None
        try:
            await self.ducker.restore()
        finally:
            # In order: a hold that comes late now is seen to before or after, never in between.
            await self._in_order(self._resume)
            await self._in_order(self._release_overdue)
            if self._listing is not None:
                self._listing.cancel()
        await self.overlay.stop()
        await self.window.close()
        self._threads.shutdown(wait=False, cancel_futures=True)

    async def _thread(self, work: Callable[[], Any]) -> Any:
        return await asyncio.get_running_loop().run_in_executor(self._threads, work)

    # Commands.

    async def execute(self, raw: str, caller: str | None = None) -> str:
        """The reply to one `Execute` request. Never raises. `caller` is the bus connection that
        sent it, when known."""
        try:
            request = protocol.parse(raw)
        except Refusal as refusal:
            return protocol.error(refusal.request_id, refusal.code, refusal.message)
        cached = self.replies.get(request.id)
        if cached is not None:
            return cached
        if request.command == "get_state":
            return protocol.ok(request.id, self.get_state())
        if self._busy:
            return protocol.error(request.id, "busy", "another command is still being carried out")
        self._busy = True
        self._caller = caller
        try:
            result = await getattr(self, f"_command_{request.command}")(request.arguments)
            reply = protocol.ok(request.id, result)
        except Refusal as refusal:
            reply = protocol.error(request.id, refusal.code, refusal.message)
        except Exception as error:  # a bug: say which kind, never what it carried
            log.exception("command %s failed", request.command)
            reply = protocol.error(request.id, "internal", f"{type(error).__name__} in {request.command}")
        finally:
            self._busy = False
        self.replies.put(request.id, reply)
        return reply

    def conditions(self) -> policy.Conditions:
        mode = self.settings.wake_word_mode if self.settings.wake_word_enabled else "off"
        if (mode == "home_assistant" and self._ha_wake_unsupported) or self._no_detector():
            mode = "off"
        return policy.Conditions(
            muted=self.settings.muted,
            microphone=self.microphone,
            configured=self.ha.configured,
            connected=self.ha.connected,
            locked=self.locked,
            wake_word=mode,
        )

    async def _command_activate(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if not self.microphone and not self.settings.muted:
            # Unplugged earlier? Look again: it may be back.
            self.microphone = await self._microphone_present(self.settings.microphone)
        if not self.ha.connected:
            self.ha.poke()
        refusal = policy.activation_refusal(self.conditions())
        if refusal is not None:
            raise refusal
        mode = arguments.get("mode", session.LISTEN)
        if self._begin_turn(arguments.get("source", "remote"), mode) and mode == session.HOLD:
            self._holder = self._caller
            if self._holder is not None and self._holder in self._gone:
                self.caller_gone(self._holder)
        return {}

    async def _command_toggle(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """A press of the button. Idle: the same as activate. The person's own turn listening:
        what was heard is sent. Anywhere else in a turn (thinking, speaking, acting, an error, a
        follow-up turn listening): it stops, and a new turn listens for a new request at once. A
        phone's turn stops, and the press does what it does without one."""
        if self.remote.active and not self.remote.silent:
            # Other programs stay paused and ducked for the new turn, if it starts.
            self._apply(self.session.hand_over(self.clock()))
            try:
                await self._command_activate(arguments)
            except Refusal:
                self._apply(self.session.give_back())
                raise
            return {"action": session.ACTIVATE}
        self.remote.cancel(cast.TELEVISION)
        if self.session.state == session.IDLE:
            await self._command_activate(arguments)
            return {"action": session.ACTIVATE}
        now = self.clock()
        if self.session.restarts:
            if policy.activation_refusal(self.conditions()) is not None:
                # No new turn could start: the press only stops the old one.
                self._apply(self.session.cancel(now))
                return {"action": session.CANCEL}
            # Nothing the old turn heard, or was about to hear, belongs to the new one.
            self._turn_audio = bytearray()
            self._phrase = None
            while not self._queue.empty():
                self._queue.get_nowait()
            self._reopen = self.capture.running or self._capturing is not None
        action, effects = self.session.toggle(now)
        self._apply(effects)
        return {"action": action}

    async def _command_prepare(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """The button went down: open the microphone and keep what it hears, for the turn a hold
        or a tap starts. Nothing leaves the television unless one does."""
        if not self.ha.connected:
            self.ha.poke()
        refusal = policy.activation_refusal(self.conditions())
        if refusal is not None:
            raise refusal
        if self.session.state != session.IDLE or self.remote.active:
            return {"prepared": False}
        self._pressed.clear()
        self._prepared_until = self.clock() + PREPARE_HOLD
        if self._prepare_task is None:
            self._prepare_task = asyncio.create_task(self._end_prepare_later())
        self._reconcile()
        return {"prepared": True}

    async def _end_prepare_later(self) -> None:
        while self._prepared_until is not None and self.clock() < self._prepared_until:
            await self.sleep(self._prepared_until - self.clock())
        self._prepare_task = None
        self._prepared_until = None
        self._pressed.clear()
        self._reconcile()

    def _end_prepare(self) -> bytes:
        """Stop keeping sound for a turn; what was kept, oldest first."""
        task, self._prepare_task = self._prepare_task, None
        if task is not None:
            task.cancel()
        kept = self._pressed.drain() if self._prepared_until is not None else b""
        self._prepared_until = None
        return kept

    async def _command_finish(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """The button of a held turn was let go. A phone's turn is not the button's."""
        if self.session.origin.remote:
            return {"finished": "nothing"}
        result, effects = self.session.finish(self.clock())
        self._apply(effects)
        return {"finished": result}

    def caller_gone(self, name: str) -> None:
        """A connection to the bus closed. The held turn it asked for finishes."""
        self._gone.append(name)
        if name == self._holder and self.session.holding:
            log.info("the program holding the turn went away; the turn is sent")
            self._apply(self.session.finish(self.clock())[1])

    async def _command_cancel(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Stop the turn in progress; when idle with a question asked back waiting for a press,
        dismiss it (and its conversation)."""
        self.remote.cancel(cast.TELEVISION)
        self._drop_exchange()
        dismissed, effects = self.session.dismiss()
        if dismissed:
            self._apply(effects)
            self.publisher.changed()
            return {"action": "dismissed"}
        self._apply(self.session.cancel(self.clock()))
        return {}

    async def _command_back(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """The remote's Back while the assistant is on screen: one thing goes per press. An open
        card closes and the compact view comes back ("collapsed"); else the compact view goes,
        with the turn, the microphone, the voice and the conversation ("dismissed"); "none" when
        nothing of the assistant is on screen."""
        if self._expanded is not None:
            await self._collapse(dismiss=True)
            return {"action": "collapsed"}
        if not self.remote.cancel(cast.TELEVISION) and not self.presented:
            return {"action": "none"}
        self._drop_exchange()
        _, effects = self.session.end(self.clock())
        self._apply(effects)
        self.publisher.changed()
        return {"action": "dismissed"}

    async def _command_expand(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Open the card of the answer on screen on Glance. `not_found` when there is none."""
        offer = self._offer
        card = self._card_of(offer)
        if offer is None or card is None or self._expandable() is None:
            raise Refusal("not_found", "nothing on screen has more to show")
        experience = card.experience
        self._opening = True
        try:
            try:
                overlay_id = await self.glance.open(experience, card.params, card.presentation)
            except GlanceError as error:
                code = error.code if error.code in protocol.ERROR_CODES else "unavailable"
                raise Refusal(code, f"Glance: {error.message}"[:300]) from None
            state = await self.glance.state()
        finally:
            self._opening = False
        if self._offer is not offer or offer.key != self._key():
            # The exchange ended or moved on while Glance opened it: it is not shown.
            await self.glance.dismiss(overlay_id)
            raise Refusal("not_found", "the answer is no longer on screen")
        if not showing(state, overlay_id):
            # Queued behind something Glance shows (a fullscreen experience is never preempted).
            await self.glance.dismiss(overlay_id)
            raise Refusal("busy", "Glance shows something else")
        self._expanded = Shown(overlay_id, experience, offer.question, offer.answer)
        if offer.timer is not None:
            self._countdowns[offer.timer] = Countdown(overlay_id, card.params["ends_at"])
        self._clear_recall()
        self._reconcile()
        return {"experience": experience}

    # What is on screen.

    @property
    def presented(self) -> bool:
        """Whether something of the assistant is on screen."""
        return (
            self.session.state != session.IDLE
            or self.session.awaiting_reply
            or self._expanded is not None
            or self._recalled_until is not None
        )

    def _key(self) -> tuple[int, int]:
        return (self.session.turns, self._generation)

    def _expandable(self) -> str | None:
        """The experience `expand` opens now: the offer of the exchange on screen, unless open."""
        offer = self._offer
        if offer is None or self._expanded is not None or offer.key != self._key() or not self.presented:
            return None
        card = self._card_of(offer)
        return card.experience if card is not None else None

    def _card_of(self, offer: Offer | None) -> Card | None:
        """The card an offer opens now: a timer's countdown only while the timer runs."""
        if offer is None or offer.timer is None:
            return offer.card if offer is not None else None
        return timers.card(self.timers.running(offer.timer))

    def _drop_exchange(self) -> None:
        """The exchange is cancelled or dismissed: its card is no longer offered, and the
        compact view brought back by Back goes."""
        self._generation += 1
        self._offer = None
        self._clear_recall()

    async def _offer_card(self, key: tuple[int, int], answer: events.IntentDone) -> None:
        """Ask for the card of an answer; offer it if Glance can show it and the answer is still
        the one on screen."""
        timer = self._turn_timer[1] if self._turn_timer and self._turn_timer[0] == key else None
        if timer is not None:
            card = timers.card(self.timers.running(timer))
        else:
            card = await self.cards.card_for(answer)
        if card is None or key != self._key():
            return
        if not offers(await self.glance.state(), card) or key != self._key():
            return
        self._offer = Offer(key, card, self._question, self._answer, timer)
        self._reconcile()

    # Timers.

    def timer_event(self, raw: object) -> None:
        """An event of Home Assistant's timer subscription (core/timers.py)."""
        event = timers.interpret(raw)
        if event is None:
            return
        self.timers.apply(event)
        timer = event.timers[0] if event.kind in (timers.STARTED, timers.UPDATED) else None
        answering = self.session.state in (session.PROCESSING, session.RESPONDING)
        if timer is not None and timer.running and answering and self._answered != self._key():
            # Said in the turn being answered: its answer offers the countdown.
            self._turn_timer = (self._key(), timer.id)
        for timer_id, countdown in list(self._countdowns.items()):
            card = timers.card(self.timers.running(timer_id))
            if card is None or card.params["ends_at"] != countdown.ends_at:
                self._spawn(self._follow_countdown(timer_id))
        self._reconcile()

    async def _follow_countdown(self, timer_id: str) -> None:
        """A countdown follows its timer: closed when the timer is paused, cancelled or finished
        (the compact answer comes back if it is the exchange's card), opened again with the new
        end when time is added or taken away. The timer itself is never touched."""
        countdown = self._countdowns.get(timer_id)
        card = timers.card(self.timers.running(timer_id))
        if countdown is None or (card is not None and card.params["ends_at"] == countdown.ends_at):
            return  # followed already
        shown = self._expanded
        if shown is not None and shown.overlay_id != countdown.overlay_id:
            shown = None  # the exchange on screen has another card, or none
        if card is None:
            del self._countdowns[timer_id]
            if shown is not None:
                await self._collapse(dismiss=True)
            else:
                await self.glance.dismiss(countdown.overlay_id)
            return
        self._countdowns[timer_id] = replace(countdown, ends_at=card.params["ends_at"])
        overlay_id: str | None = None
        self._opening = True
        try:
            if showing(await self.glance.state(), countdown.overlay_id):
                await self.glance.dismiss(countdown.overlay_id)
                try:
                    overlay_id = await self.glance.open(card.experience, card.params, card.presentation)
                except GlanceError as error:
                    log.info("the countdown could not be opened again: %s", error.code)
                if overlay_id is not None and not showing(await self.glance.state(), overlay_id):
                    await self.glance.dismiss(overlay_id)
                    overlay_id = None
        finally:
            self._opening = False
        current = self._countdowns.get(timer_id)
        if overlay_id is None or current is None or current.overlay_id != countdown.overlay_id:
            # Not open again (closed on Glance, refused, or closed here meanwhile).
            if overlay_id is not None:
                await self.glance.dismiss(overlay_id)
            if current is not None and current.overlay_id == countdown.overlay_id:
                del self._countdowns[timer_id]
            if shown is not None and self._expanded is shown:
                await self._collapse(dismiss=False)
            return
        self._countdowns[timer_id] = Countdown(overlay_id, card.params["ends_at"])
        if shown is not None and self._expanded is shown:
            self._expanded = replace(shown, overlay_id=overlay_id)
        self._reconcile()

    async def _collapse(self, *, dismiss: bool) -> None:
        """The card goes; the compact view shows its question and answer again, for as long as
        it takes to read them. Nothing is asked again and nothing is spoken."""
        shown, self._expanded = self._expanded, None
        assert shown is not None
        # Closed: a countdown it was follows its timer no more.
        for timer_id, countdown in list(self._countdowns.items()):
            if countdown.overlay_id == shown.overlay_id:
                del self._countdowns[timer_id]
        if dismiss:
            await self.glance.dismiss(shown.overlay_id)
        self.publisher.transcript(shown.question, True)
        self.publisher.response(shown.answer)
        self._clear_recall()
        self._recalled_until = self.clock() + session.reading_time(shown.answer)
        self._recall_task = asyncio.create_task(self._end_recall_later())
        self._reconcile()

    async def _end_recall_later(self) -> None:
        while self._recalled_until is not None and self.clock() < self._recalled_until:
            await self.sleep(self._recalled_until - self.clock())
        self._recall_task = None
        self._recalled_until = None
        self._reconcile()

    def _clear_recall(self) -> None:
        task, self._recall_task = self._recall_task, None
        self._recalled_until = None
        if task is not None:
            task.cancel()

    def _glance_changed(self) -> None:
        """Glance's state changed: the card may have been closed there (its own Back)."""
        if self._expanded is not None and not self._opening:
            self._spawn(self._check_card(self._expanded))

    async def _check_card(self, shown: Shown) -> None:
        state = await self.glance.state()
        if self._expanded is shown and not self._opening and not showing(state, shown.overlay_id):
            await self._collapse(dismiss=False)

    async def _command_set_muted(self, arguments: dict[str, Any]) -> dict[str, Any]:
        muted = arguments["muted"]
        if muted:
            self._end_prepare()
        if muted and self.session.state != session.IDLE and not self.session.origin.remote:
            self._apply(self.session.cancel(self.clock()))
        self._save(replace(self.settings, muted=muted))
        return {"muted": muted}

    async def _command_set_wake_word(self, arguments: dict[str, Any]) -> dict[str, Any]:
        enabled, mode = protocol.wake_word_change(arguments)
        if not enabled:
            settings = replace(self.settings, wake_word_enabled=False)
        else:
            settings = self.settings.with_wake_word(True, mode)
            if settings.wake_word_mode == "local" and self._wake_detector(settings) is None:
                raise Refusal("unsupported", self._why_no_detector())
            if settings.wake_word_mode == "home_assistant":
                self._ha_wake_unsupported = False
                self._wake_failures = 0
        self._save(settings)
        return self.get_state()["wake_word"]

    def _save(self, settings: Settings, *, announce: bool = True) -> None:
        self.settings = settings
        self.session.settings = settings
        self.store.save(settings)
        if announce:
            self.publisher.changed()
        self._reconcile()

    # The settings window (org.bigscreen.Assist.Local).

    async def configure(self, values: object) -> dict[str, Any]:
        """Change the settings in `values` (names and values, as in the file) and apply them now.
        Refusal `invalid_request` when one is unknown or out of range: then nothing changes."""
        if isinstance(values, dict) and "muted" in values:
            raise Refusal("invalid_request", "muted is changed with set_muted")
        try:
            settings = rules.changed(self.settings, values)
        except rules.Refused as refused:
            raise Refusal("invalid_request", str(refused)) from None
        await self._change(settings)
        return self.settings.to_mapping()

    async def reset_settings(self, names: object) -> dict[str, Any]:
        """Put the settings in `names` back to their defaults; an empty list means all of them but
        `muted`, which only set_muted changes."""
        if names == []:
            names = [name for name in rules.RULES if name not in KEPT_ON_RESET]
        if isinstance(names, list) and any(name in KEPT_ON_RESET for name in names):
            raise Refusal("invalid_request", "muted is changed with set_muted")
        try:
            settings = rules.reset(self.settings, names)
        except rules.Refused as refused:
            raise Refusal("invalid_request", str(refused)) from None
        await self._change(settings)
        return self.settings.to_mapping()

    async def _change(self, settings: Settings) -> None:
        before = self.settings
        wake_word = (settings.wake_word_enabled, settings.wake_word_mode, settings.wake_word_model)
        if wake_word != (before.wake_word_enabled, before.wake_word_mode, before.wake_word_model):
            local = settings.wake_word_enabled and settings.wake_word_mode == "local"
            if local and self._wake_detector(settings) is None:
                raise Refusal("unsupported", self._why_no_detector())
            if settings.wake_word_mode == "home_assistant":
                self._ha_wake_unsupported = False
                self._wake_failures = 0
        state = self.get_state()
        self._save(settings, announce=False)
        if self.get_state() != state:
            self.publisher.changed()
        if settings.preroll_ms != before.preroll_ms:
            self._ring = PreRoll(bytes_for(settings.preroll_ms))
        if (settings.pipeline, settings.tts, settings.wake_word_lead_ms) != (
            before.pipeline,
            before.tts,
            before.wake_word_lead_ms,
        ) and self._wake_task is not None:
            # Home Assistant's wake run was started with the old values: start it again.
            await self._close_wake_run()
            self._reconcile()
        if settings.microphone != before.microphone:
            await self._use_microphone(settings.microphone)
        if settings.appearance() != before.appearance():
            await self.overlay.start(settings.appearance())

    async def _use_microphone(self, target: str | None) -> None:
        """Record from `target` from now on; a turn that records from the old one ends."""
        self.capture.target = target
        while self._capturing is not None:
            await asyncio.gather(self._capturing, return_exceptions=True)
        if self.capture.running:
            if self.session.state != session.IDLE and not self.session.origin.remote:
                self._apply(self.session.cancel(self.clock()))
            await self.capture.stop()
        self.microphone = await self._microphone_present(target)
        self.publisher.changed()
        self._reconcile()

    @property
    def testing(self) -> bool:
        """Whether the settings window's microphone test runs."""
        return self._testing_until is not None

    def test_microphone(self, on: bool) -> dict[str, Any]:
        """Start (or keep going) or end the microphone test: the microphone opens and `Level` is
        sent while idle, and nothing goes anywhere. It ends by itself MICROPHONE_TEST_HOLD seconds
        after the last start, so the window asks again while the button is held."""
        if on:
            refusal = policy.microphone_refusal(self.conditions())
            if refusal is not None:
                raise refusal
            self._testing_until = self.clock() + MICROPHONE_TEST_HOLD
            if self._test_task is None:
                self._test_task = asyncio.create_task(self._end_test_later())
        else:
            self._end_test()
        self._reconcile()
        return {"testing": self.testing}

    async def _end_test_later(self) -> None:
        while self._testing_until is not None and self.clock() < self._testing_until:
            await self.sleep(self._testing_until - self.clock())
        self._test_task = None
        self._testing_until = None
        self._reconcile()

    def _end_test(self) -> None:
        task, self._test_task = self._test_task, None
        self._testing_until = None
        if task is not None:
            task.cancel()

    async def open_settings(self) -> None:
        """Show the settings window, or raise it. Refusal `locked` while the session is locked,
        `unavailable` when the window is not installed."""
        if self.locked:
            raise Refusal("locked", "the session is locked")
        try:
            await self.window.open()
        except OSError as error:
            reason = f"the settings window cannot be started ({error.strerror})"
            raise Refusal("unavailable", reason) from None

    def get_state(self) -> dict[str, Any]:
        now = self.clock()
        wake_word = dict(self.settings.wake_word)
        if (wake_word["mode"] == "home_assistant" and self._ha_wake_unsupported) or self._no_detector():
            wake_word = {"enabled": False, "mode": "off", "phrases": []}
        status = protocol.Status(
            version=self.version,
            state=self.session.state,
            ready=self.started,
            wake_word=wake_word,
            microphone_available=self.microphone,
            muted=self.settings.muted,
            configured=self.ha.configured,
            connected=self.ha.connected,
            pipeline=self.settings.pipeline,
            conversation=self.session.conversation(now),
            partial_transcription=self.has_partials,
            last_outcome=self.session.last_outcome,
            mode=self.session.mode,
            awaiting_reply=self.session.awaiting_reply,
            presented=self.presented,
            expanded=self._expanded.experience if self._expanded else None,
            expandable=self._expandable(),
            remote_input=self.remote.status(),
            sound=self._hold.output if self._hold else None,
            unavailable=self._unavailable,
        )
        return protocol.state_result(status)

    def on_home_assistant_changed(self) -> None:
        self.publisher.changed()
        self._reconcile()

    async def _on_lock(self, locked: bool) -> None:
        self.locked = locked
        if locked:
            self._end_test()
            self._end_prepare()
            # Glance takes away what it shows while locked; the card is no longer the assistant's.
            self._expanded = None
            self._countdowns.clear()
            self.remote.cancel(cast.LOCKED)
            self._drop_exchange()
            self._apply(self.session.cancel(self.clock()))
        self.publisher.changed()
        self._reconcile()
        if locked:
            await self.window.close()

    # Turns.

    def _begin_turn(self, source: str, mode: str = session.LISTEN) -> bool:
        """Start a turn unless one is in progress; whether one started."""
        if self.session.state != session.IDLE or self.remote.active:
            return False
        kept = self.make_way()
        self._phrase = self._detector.phrase if source == "wake_word" and self._detector else None
        # What the microphone heard since the button went down (prepare) belongs to this turn.
        self._turn_audio = bytearray(kept)
        self._apply(self.session.activate(source, self.clock(), mode))
        return True

    def make_way(self) -> bytes:
        """A turn is about to start: nothing else takes audio or belongs to it. What the microphone
        kept for a press of the button (prepare), oldest first."""
        # A button press while Home Assistant listens for the wake word: that run gives way first,
        # so the two never take audio at the same time.
        wake_task, self._wake_task = self._wake_task, None
        wake_run, self._wake_run = self._wake_run, None
        self._wake_ready = False
        if wake_task is not None:
            wake_task.cancel()
        if wake_run is not None:
            self._spawn(self._quietly(wake_run.cancel()))
        self._phrase = None
        self._turn_audio = bytearray()
        self._holder = None
        return self._end_prepare()

    def _apply(self, effects: list[session.Effect]) -> None:
        for effect in effects:
            if isinstance(effect, session.StartRun):
                self._spawn(self._start_run(effect.turn, effect.conversation_id, effect.hold, effect.text))
            elif isinstance(effect, session.EndAudio):
                # Audio ends only after listening, which only the turn's own run can start.
                assert self._run is not None and self._run_turn == effect.turn
                # Audio kept while the run was starting and not sent yet goes before the end.
                waiting, self._turn_audio = bytes(self._turn_audio), bytearray()
                self._spawn(self._quietly(self._end_audio(self._run, waiting)))
            elif isinstance(effect, session.CancelRun):
                if self._run is not None and self._run_turn == effect.turn:
                    run, self._run, self._run_turn = self._run, None, None
                    self._spawn(self._quietly(run.cancel()))
            elif isinstance(effect, session.Play):
                self._spawn(self._play(effect.url, self.session.turn))
            elif isinstance(effect, session.StopPlayback):
                self._silencing = self._spawn(self.player.stop())
            elif isinstance(effect, session.Pause):
                self._holding = exchange = object()
                self._sound_answered = answered = asyncio.Event()
                if self.sound is None or not (self.sound.present or self._hold):
                    answered.set()  # nobody to wait for
                self._spawn(self._in_order(partial(self._pause, exchange, answered)))
            elif isinstance(effect, session.Duck):
                self._spawn(self._in_order(partial(self._duck, self.settings.ducking_level)))
            elif isinstance(effect, session.Unduck):
                self._spawn(self._unduck())
            elif isinstance(effect, session.Resume):
                self._holding = None
                self._spawn(self._in_order(self._resume))
            elif isinstance(effect, session.Caption):
                if effect.final:
                    self._question = effect.text
                self.publisher.transcript(effect.text, effect.final)
            else:
                self._answer = effect.text
                self.publisher.response(effect.text)
        self._reconcile()

    async def _in_order(self, work: Callable[[], Awaitable[None]]) -> None:
        async with self._giving_way:
            try:
                await work()
            except Exception:  # a bug: the next step (playing the players again) still happens
                log.exception("giving way to the assistant, or back")

    async def _pause(self, exchange: object, answered: asyncio.Event) -> None:
        # The bridge first: the players it pauses are its own to play again, so only those it does
        # not know are paused, and remembered, here.
        if self.sound is not None and self.sound.present:
            self._unanswered = True
            try:
                hold = await self.sound.take(
                    SOUND_REASON,
                    partial(self._late_hold, exchange),
                    lambda: exchange is self._holding,
                )
            except Exception:  # a bug: the players are paused all the same
                log.exception("asking for the sound output")
                hold = None
            if hold is not None:
                self._hold, self._unanswered = hold, False
                self.publisher.changed()
        answered.set()
        await self.media.pause()

    def _late_hold(self, exchange: object, hold: Hold) -> None:
        """The bridge answered after it was given up on: the exchange that asked holds the sound
        output from now on, so nothing plays again while the assistant listens or speaks. When that
        one is over, or holds another by now, see `_see_to_overdue`."""
        if exchange is self._holding and self._hold is None:
            self._hold, self._unanswered = hold, False
            self.publisher.changed()
        else:
            self._overdue.append(hold)
            self._spawn(self._see_to_overdue(hold))

    async def _see_to_overdue(self, hold: Hold) -> None:
        """Have the exchange in progress take the hold over if it needs one, else give it back: once
        the voice is silent and the volumes are back, but outside the order, so that a bridge slow
        to answer does not keep the next exchange waiting."""
        await self._in_order(partial(self._adopt, hold))
        if hold in self._overdue and self._holding is not None:
            # An exchange began meanwhile: whether it needs the hold shows once it has asked.
            await self._sound_answered.wait()
            await self._in_order(partial(self._adopt, hold))
        if hold in self._overdue:  # else taken over, or given back by a stop
            assert self.sound is not None  # it gave the hold
            self._overdue.remove(hold)
            await self.sound.release(hold)

    async def _adopt(self, hold: Hold) -> None:
        """In order, so no `take` and no give-back is under way: an exchange that asked, got nothing
        and has not given back yet holds `hold` from now on, and gives it back as its own."""
        if hold not in self._overdue:
            return  # the bridge that gave it is gone
        if self._unanswered and self._hold is None:
            self._overdue.remove(hold)
            self._hold = hold
            self.publisher.changed()
        else:
            await self._silenced()

    async def _resume(self) -> None:
        try:
            await self.media.resume()
        except Exception:  # a bug: the sound output is given back all the same
            log.exception("playing the players again")
        await self._release_sound()

    async def _reconcile_sound(self) -> None:
        """At the start, or once the turn that has begun already is over: at its end if it asked for
        the sound output (`_release_sound`), else later (`_list_again`)."""
        assert self.sound is not None
        if self._exchanging or self.sound.unclear:
            self._list_due = True
            self._listing = self._spawn(self._list_again())
        else:
            await self._list()

    @property
    def _exchanging(self) -> bool:
        return self.session.state != session.IDLE or self.session.awaiting_reply

    def _bridge_changed(self) -> None:
        """The bridge went, or another one came: what the last one held is gone."""
        self._overdue.clear()
        if self._hold is not None:
            self._hold = None
            self.publisher.changed()

    async def _list(self) -> None:
        """End what the bridge holds for the assistant and nobody here knows of. If it could not say
        (`List` failed), it is asked again later."""
        assert self.sound is not None
        await self.sound.reconcile(set())
        self._list_due = False
        if self.sound.unclear:
            if self._listing is not None:
                self._listing.cancel()
            self._listing = self._spawn(self._list_again())

    async def _list_again(self) -> None:
        """Once, LIST_RETRY later, and never during an exchange: what is ended may be what keeps a
        film paused. One that asked for the sound output does it at its end (`_release_sound`), any
        other is waited for."""
        assert self.sound is not None
        while True:
            await self.sleep(LIST_RETRY)
            async with self._giving_way:
                if not (self.sound.unclear or self._list_due):
                    return  # done meanwhile
                if not self._exchanging:
                    await self.sound.reconcile(set())
                    self._list_due = False
                    return

    async def _release_sound(self) -> None:
        if self.sound is None or not (self._hold or self.sound.unclear or self._list_due):
            self._unanswered = False
            return
        await self._silenced()
        # Forgotten only once it is done, so one that is interrupted by a stop is done again there.
        if self._hold is not None:
            await self.sound.release(self._hold)
            self._hold = None
            self.publisher.changed()
        if self.sound.unclear or self._list_due:  # also with a hold taken over from an earlier exchange
            await self._list()
        self._unanswered = False

    async def _release_overdue(self) -> None:
        """At a stop: what is still waiting to be given back."""
        await self._silenced()
        while self._overdue:
            assert self.sound is not None  # it gave the hold
            await self.sound.release(self._overdue.pop(0))

    async def _silenced(self) -> None:
        if self._silencing is not None:
            await asyncio.wait([self._silencing])

    async def _sound_ready(self) -> None:
        """Wait until the sound output is there for the voice, SOUND_WAIT at most. Without the
        bridge there is nothing to wait for."""
        if self._sound_answered.is_set() and (self._hold is None or not self._giving_way.locked()):
            return
        ready = asyncio.ensure_future(self._gave_way())
        limit = asyncio.ensure_future(self.sleep(SOUND_WAIT))
        try:
            await asyncio.wait([ready, limit], return_when=asyncio.FIRST_COMPLETED)
        finally:
            ready.cancel()
            limit.cancel()

    async def _gave_way(self) -> None:
        await self._sound_answered.wait()
        if self._hold is not None:
            # The players the bridge does not know are paused after it, and other sound ducked.
            async with self._giving_way:
                pass

    async def _duck(self, level: float) -> None:
        # After the pause, which came first: the streams of the players paused are left alone.
        await self.ducker.duck(level, spare=self.media.processes())

    async def _unduck(self) -> None:
        await self._in_order(self.ducker.restore)
        # Outside the order: the players are played again meanwhile, and open their new streams.
        await self.ducker.settle()

    @staticmethod
    async def _end_audio(run: PipelineRun, waiting: bytes) -> None:
        if waiting:
            await run.send_audio(waiting)
        await run.end_audio()

    async def _quietly(self, work: Awaitable[None]) -> None:
        try:
            await work
        except Exception as error:  # the run is over anyway; nothing more to do with it
            log.info("ending a run: %s", type(error).__name__)

    async def _start_run(
        self, turn: int, conversation_id: str | None, hold: bool = False, text: str | None = None
    ) -> None:
        end_stage = "tts" if self.settings.tts else "intent"
        try:
            run = await self.ha.run(
                "stt" if text is None else "intent",
                end_stage,
                pipeline=self.settings.pipeline,
                conversation_id=conversation_id,
                wake_word_phrase=self._phrase,
                hold=hold,
                text=text,
            )
        except Exception as error:
            if self.session.turn == turn:
                self._apply(
                    self.session.update(
                        events.Failed(getattr(error, "code", "unavailable"), ""), self.clock()
                    )
                )
            return
        if self.session.turn != turn:
            # Cancelled while Home Assistant was starting it.
            await self._quietly(run.cancel())
            return
        self._run, self._run_turn = run, turn
        await self._follow(run, turn)

    async def _follow(self, run: PipelineRun, turn: int) -> None:
        """Feed the run's events to the session for as long as `turn` is the session's turn."""
        async for kind, data in run.events():
            if self.session.turn != turn:
                break
            update = events.interpret(kind, data)
            if update is not None:
                if isinstance(update, events.RunStarted):
                    self._captions_reset()
                self._apply(self.session.update(update, self.clock()))
                if isinstance(update, events.IntentDone) and self.session.turn == turn:
                    self._answered = self._key()
                    self._spawn(self._offer_card(self._key(), update))
        if self._run is run:
            self._run, self._run_turn = None, None

    async def _play(self, url: str, turn: int | None) -> None:
        ok = False
        try:
            audio = await self.ha.fetch(url)
            await self._sound_ready()
            if self.session.turn != turn:
                # Interrupted or cancelled while the answer was downloading, or waited for the
                # sound output: it is never heard.
                return
            await self.player.play(audio)
            ok = True
        except Exception as error:
            log.warning("the spoken answer could not be played: %s", error or type(error).__name__)
            if self.session.turn == turn:
                self.publisher.playback("failed")
        finally:
            if self.session.turn == turn:
                self._apply(self.session.playback_finished(self.clock(), ok))

    # Keeping the world in step with the session.

    def _reconcile(self) -> None:
        self.remote.sync()
        state = self.session.state
        if self.session.turns != self._seen_turns:
            # A new turn: nothing of the last exchange is shown or offered. A card it opened stays
            # on Glance, as Glance's own.
            self._seen_turns = self.session.turns
            self._question = self._answer = ""
            self._from = self.session.origin.label
            self._offer = None
            self._expanded = None
            self._clear_recall()
        conditions = self.conditions()
        # A follow-up turn opens only while a turn could start at all.
        self.session.can_listen = policy.activation_refusal(conditions) is None and not self.remote.silent
        hearing = self.session.hearing and not self.session.origin.remote
        active = hearing or self.testing or self._prepared_until is not None
        wanted = policy.capture_wanted(conditions, active=active) and not self._reopen
        if wanted != self.capture.running and self._capturing is None:
            self._capturing = asyncio.create_task(self._set_capture(wanted))
        streaming = self.session.streaming or (self._wake_ready and state == session.IDLE)
        # The mode first, so a watcher of State already knows how the new turn listens.
        mode = self.session.mode or ""
        if mode != self._published_mode:
            self._published_mode = mode
            self.publisher.mode(mode)
        # Before the state too, so the overlay keeps showing a question asked back as it goes idle.
        awaiting = self.session.awaiting_reply
        if awaiting != self._published_awaiting:
            self._published_awaiting = awaiting
            self.publisher.awaiting_reply(awaiting)
        origin = self._from if self.presented else ""
        if origin != self._published_from:
            self._published_from = origin
            self.publisher.origin(origin)
        # Before the state too: a turn that ends with its exchange still on screen stays shown.
        view = (self.presented, self._expanded.experience if self._expanded else "", bool(self._expandable()))
        published_view, self._published_view = self._published_view, view
        if view[0] != published_view[0]:
            self.publisher.presented(view[0])
        if view[1] != published_view[1]:
            self.publisher.expanded(view[1])
        if view[2] != published_view[2]:
            self.publisher.expandable(view[2])
        busy, self._published_busy = self._published_busy, self.remote.busy
        if (view != published_view or busy != self._published_busy) and state == self._published[0]:
            self.publisher.changed()
        if (state, streaming) != self._published:
            if state != self._published[0]:
                self.publisher.state(state)
                if state == session.IDLE and self._published[0] not in ("", session.IDLE):
                    self._spawn(self._update_when_idle())
            if streaming != self._published[1]:
                self.publisher.streaming(streaming)
            self._published = (state, streaming)
        self._arm()
        self._keep_wake_run(conditions)

    # Updates between the nightly runs.

    async def resumed(self) -> None:
        """The computer woke up: look for an update, as after a start of the session."""
        await self._start_update()

    async def _update_when_idle(self) -> None:
        now = self.clock()
        if self.updates.status()["staged"] is None:
            return
        if self._update_tried is not None and now - self._update_tried < UPDATE_RETRY:
            return
        self._update_tried = now
        await self._start_update()

    async def _start_update(self) -> None:
        try:
            if await self.updates.automatic():
                await self.updates.start()
        except OSError as error:
            log.info("the update could not be started: %s", error)

    async def _set_capture(self, wanted: bool) -> None:
        try:
            if wanted:
                await self.capture.start(self._queue.put_nowait, self._capture_stopped)
            else:
                await self.capture.stop()
                self._reopen = False
        finally:
            self._capturing = None
        self._reconcile()

    def _capture_stopped(self, reason: str) -> None:
        log.warning("the microphone stopped: %s", reason)
        self.microphone = False
        self.publisher.changed()
        if self.session.state != session.IDLE and not self.session.origin.remote:
            self._apply(self.session.update(events.Failed("microphone", reason), self.clock()))
        else:
            self._reconcile()

    def _arm(self) -> None:
        deadline = self.session.deadline
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if deadline is not None:
            self._timer = asyncio.create_task(self._wait_for(deadline))

    async def _wait_for(self, deadline: float) -> None:
        await self.sleep(max(0.0, deadline - self.clock()))
        self._timer = None
        self._apply(self.session.tick(self.clock()))

    def _spawn(self, work: Awaitable[Any]) -> asyncio.Future[Any]:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # The microphone's single consumer.

    async def _pump_audio(self) -> None:
        while True:
            chunk = await self._queue.get()
            await self._route(chunk)

    async def _route(self, chunk: bytes, remote: bool = False) -> None:
        """Where a chunk goes: the microphone's, or with `remote` one from the phone that has the
        turn. The microphone's is dropped for as long as a phone has it."""
        if self.remote.active and not remote:
            self._detector_fed = False
            return
        state = self.session.state
        now = self.clock()
        if state in (session.WAKE, session.LISTENING) or (state == session.IDLE and self.testing):
            reading = self._meter.feed(chunk)
            if reading is not None:
                self.publisher.level(reading)
        if state == session.IDLE:
            if self._prepared_until is not None:
                self._pressed.push(chunk)
            await self._idle_audio(chunk, now)
        elif state == session.WAKE:
            if self.session.collecting:
                self._turn_audio.extend(chunk)
        elif state == session.LISTENING and self.session.streaming:
            run = self._run
            # Streaming means the run started, and only the turn's own run can start it.
            assert run is not None
            if self._turn_audio:
                waiting, self._turn_audio = bytes(self._turn_audio), bytearray()
                await self._send(run, waiting)
            await self._send(run, chunk)
            await self._caption(chunk)

    async def _send(self, run: PipelineRun, pcm: bytes) -> None:
        try:
            await run.send_audio(pcm)
        except Exception as error:
            turn = self.session.turn
            if turn is not None and self._run is run:
                self._apply(
                    self.session.update(
                        events.Failed(getattr(error, "code", "connection-lost"), ""), self.clock()
                    )
                )

    async def _idle_audio(self, chunk: bytes, now: float) -> None:
        mode = self.conditions().wake_word
        if mode == "home_assistant":
            if self._wake_run is not None and self._wake_ready:
                try:
                    await self._wake_run.send_audio(chunk)
                except Exception as error:
                    log.info("the wake run lost its connection: %s", type(error).__name__)
            return
        if mode != "local" or not self.session.accepts_wake_word(now):
            self._detector_fed = False
            return
        detector = self._wake_detector(self.settings)
        if detector is None:
            self.publisher.changed()  # the state says off from now on, and the microphone closes
            self._reconcile()
            return
        self._ring.push(chunk)
        if not self._detector_fed:
            # Feeding resumes (after a turn, the assistant's speech or a lock): forget the past.
            await self._executor(detector.reset)
            self._detector_fed = True
        if await self._executor(lambda: detector.feed(chunk)):
            self._detector_fed = False
            # The command may follow the wake word in the same breath: keep the last moment before
            # the detection, then everything after it.
            self._ring.keep_tail(bytes_for(self.settings.wake_word_lead_ms))
            lead = self._ring.drain()
            if self.session.state == session.IDLE and policy.activation_refusal(self.conditions()) is None:
                self._begin_turn("wake_word")
                self._turn_audio.extend(lead)

    async def _caption(self, chunk: bytes) -> None:
        text = await self.guess(chunk)
        if text is not None:
            self._apply(self.session.caption(text))

    async def guess(self, chunk: bytes) -> str | None:
        """What the local recogniser makes of the turn so far; None without one."""
        engine = self._partials_engine() if self.settings.captions else None
        if engine is None:
            return None
        return await self._executor(lambda: engine.feed(chunk))

    def _captions_reset(self) -> None:
        engine = self._partials_engine() if self.settings.captions else None
        if engine is not None:
            engine.reset()

    def _no_detector(self) -> bool:
        """The settings want the local wake word, and it was found not to load here (the log says why)."""
        tried = self._detector_model == self.settings.wake_word_model and self._detector is None
        return tried and self.settings.wake_word_enabled and self.settings.wake_word_mode == "local"

    def _why_no_detector(self) -> str:
        reason = self._unavailable["wake_word"]
        if reason == "not_installed":
            return "the local wake word needs the wakeword extra"
        return f"the local wake word cannot be used here ({reason})"

    def _wake_detector(self, settings: Settings) -> WakeWord | None:
        if self._detector_model != settings.wake_word_model:
            self._detector = None
            self._unavailable.pop("wake_word", None)
            try:
                self._detector = self._make_wake_word(settings.wake_word_model)
            except Unavailable as error:
                self._unavailable["wake_word"] = error.reason
            self._detector_model = settings.wake_word_model
            self._detector_fed = False
        return self._detector

    @property
    def has_partials(self) -> bool:
        return self._partials_engine() is not None

    def _partials_engine(self) -> Partials | None:
        if not self._captions_loaded:
            try:
                self._captions = self._make_partials()
            except Unavailable as error:
                self._unavailable["captions"] = error.reason
            self._captions_loaded = True
        return self._captions

    # Home Assistant's wake word mode.

    def _keep_wake_run(self, conditions: policy.Conditions) -> None:
        wanted = (
            conditions.wake_word == "home_assistant"
            and self.capture.running
            and self.session.state == session.IDLE
            and self.session.accepts_wake_word(self.clock())
            and not self.remote.active
        )
        if wanted and self._wake_task is None:
            self._wake_task = asyncio.create_task(self._wake_loop())
        elif wanted and self._wake_run is not None and self._wake_device != self.ha.device_id:
            # Opened before Home Assistant said the television's device: timers said after the
            # wake word would not be the television's. Opened again with it.
            self._wake_device = self.ha.device_id
            self._spawn(self._renew_wake_run())
        elif not wanted and self._wake_task is not None and self.session.state == session.IDLE:
            self._spawn(self._close_wake_run())

    async def _close_wake_run(self) -> None:
        task, self._wake_task = self._wake_task, None
        run, self._wake_run = self._wake_run, None
        self._wake_ready = False
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if run is not None and run is not self._run:
            await self._quietly(run.cancel())

    async def _renew_wake_run(self) -> None:
        await self._close_wake_run()
        self._reconcile()

    async def _wake_loop(self) -> None:
        try:
            while True:
                code = await self._wake_once()
                if code is None:
                    return  # became a turn
                if code in WAKE_UNSUPPORTED:
                    log.warning("Home Assistant cannot detect a wake word with this pipeline (%s)", code)
                    self._ha_wake_unsupported = True
                    self.publisher.changed()
                    return
                self._wake_failures = self._wake_failures + 1 if code != "ended" else 1
                delay = WAKE_BACKOFF[min(self._wake_failures, len(WAKE_BACKOFF)) - 1]
                await self.sleep(delay)
        finally:
            if self._wake_task is asyncio.current_task():
                self._wake_task = None
                self._wake_ready = False
                self._wake_run = None
                self._reconcile()

    async def _wake_once(self) -> str | None:
        """One wake run: None when it became a turn, else why it ended ("ended" or a code)."""
        self._wake_device = self.ha.device_id
        try:
            run = await self.ha.run(
                "wake_word",
                "tts" if self.settings.tts else "intent",
                pipeline=self.settings.pipeline,
                conversation_id=None,
                buffer_seconds=self.settings.wake_word_lead_ms / 1000,
            )
        except Exception as error:
            return str(getattr(error, "code", "unavailable"))
        self._wake_run = run
        async for kind, data in run.events():
            if kind == "run-start":
                self._wake_ready = True
                self._reconcile()
            update = events.interpret(kind, data)
            if isinstance(update, events.WakeWordDetected):
                if self.session.state != session.IDLE:
                    break
                self._wake_failures = 0
                self._wake_run, self._wake_ready = None, False
                self._apply(self.session.heard_by_home_assistant(self.clock()))
                turn = self.session.turn
                assert turn is not None
                self._run, self._run_turn = run, turn
                self._wake_task = None
                self._spawn(self._follow(run, turn))
                return None
            if isinstance(update, events.Failed):
                self._wake_run, self._wake_ready = None, False
                return update.code
        self._wake_run, self._wake_ready = None, False
        return "ended"
