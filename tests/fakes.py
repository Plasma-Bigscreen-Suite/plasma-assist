"""Fakes of every port, for the service's unit tests. No I/O, no real time."""

import asyncio
from dataclasses import dataclass, field
from typing import Any, ClassVar

from plasma_assist.core.cards import Card
from plasma_assist.core.settings import Settings
from plasma_assist.ports import GlanceError, Hold, Unavailable
from plasma_assist.service import Service


async def settle(rounds: int = 30) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self._waiters: list[tuple[float, asyncio.Future[None]]] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        future = asyncio.get_running_loop().create_future()
        self._waiters.append((self.now + seconds, future))
        await future

    @property
    def sleeping(self) -> list[float]:
        return sorted(when - self.now for when, future in self._waiters if not future.done())

    async def advance(self, seconds: float) -> None:
        target = self.now + seconds
        await settle()
        while True:
            due = [(when, f) for when, f in self._waiters if not f.done() and when <= target]
            if not due:
                break
            when, future = min(due, key=lambda item: item[0])
            self.now = max(self.now, when)
            future.set_result(None)
            await settle()
        self.now = target
        self._waiters = [(when, f) for when, f in self._waiters if not f.done()]
        await settle()


class Unreachable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class FakeRun:
    def __init__(self, number: int) -> None:
        self.number = number
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.audio: list[bytes] = []
        self.ended = 0
        self.cancelled = False

    def emit(self, kind: str, data: Any = None) -> None:
        self.queue.put_nowait((kind, data))

    async def events(self):
        while True:
            kind, data = await self.queue.get()
            yield kind, data
            if kind in ("run-end", "error"):
                return

    async def send_audio(self, pcm: bytes) -> None:
        self.audio.append(pcm)

    async def end_audio(self) -> None:
        self.ended += 1

    async def cancel(self) -> None:
        self.cancelled = True
        self.queue.put_nowait(("run-end", None))


class FakeHomeAssistant:
    def __init__(self) -> None:
        self.configured = True
        self.connected = True
        self.runs: list[FakeRun] = []
        self.requests: list[dict[str, Any]] = []
        self.refuse: str | None = None
        self.pokes = 0
        self.fetched: list[str] = []
        self.version: str | None = "2025.12.0"
        self.device_id: str | None = None
        self.pipeline_list: list[dict[str, Any]] = [{"id": "p1", "name": "Home"}]
        self.preferred: str | None = "p1"
        self.reloads = 0
        # While set and not open, fetching the spoken answer waits (a slow download).
        self.fetch_gate: asyncio.Event | None = None

    async def run(
        self,
        start_stage,
        end_stage,
        *,
        pipeline,
        conversation_id,
        wake_word_phrase=None,
        buffer_seconds=0,
        hold=False,
    ):
        self.requests.append(
            {
                "start": start_stage,
                "end": end_stage,
                "pipeline": pipeline,
                "conversation_id": conversation_id,
                "phrase": wake_word_phrase,
                "buffer": buffer_seconds,
            }
        )
        if hold:
            self.requests[-1]["hold"] = True
        if self.refuse:
            raise Unreachable(self.refuse)
        run = FakeRun(len(self.runs) + 1)
        self.runs.append(run)
        return run

    async def fetch(self, path: str) -> bytes:
        self.fetched.append(path)
        if self.fetch_gate is not None:
            await self.fetch_gate.wait()
        return b"ID3 answer"

    def poke(self) -> None:
        self.pokes += 1

    async def pipelines(self):
        if self.refuse:
            raise Unreachable(self.refuse)
        return self.pipeline_list, self.preferred

    async def reload(self) -> None:
        self.reloads += 1

    @property
    def audio(self) -> bytes:
        return b"".join(b"".join(run.audio) for run in self.runs)


class FakeCapture:
    def __init__(self) -> None:
        self.target: str | None = None
        self.running = False
        self.starts = 0
        self._on_audio = None
        self._on_stop = None

    async def start(self, on_audio, on_stop) -> None:
        self.running = True
        self.starts += 1
        self._on_audio, self._on_stop = on_audio, on_stop

    async def stop(self) -> None:
        self.running = False

    def emit(self, pcm: bytes) -> None:
        assert self.running, "audio from a microphone that is not open"
        self._on_audio(pcm)

    def fail(self, reason: str) -> None:
        self.running = False
        self._on_stop(reason)


class FakePlayer:
    def __init__(self, order: list[str] | None = None) -> None:
        self.played: list[bytes] = []
        self.stops = 0
        # Raised by play: the answer could not be played.
        self.failure: Exception | None = None
        self.order = order if order is not None else []
        self._done = asyncio.Event()

    async def play(self, audio: bytes) -> None:
        self.played.append(audio)
        if self.failure is not None:
            raise self.failure
        self.order.append("speech")
        self._done = asyncio.Event()
        await self._done.wait()

    def finish(self) -> None:
        self.order.append("speech done")
        self._done.set()

    async def stop(self) -> None:
        self.stops += 1
        self._done.set()


class FakeDucker:
    def __init__(self, order: list[str] | None = None) -> None:
        self.log: list[Any] = []
        self.order = order if order is not None else []
        self.spared: list[set[int]] = []
        self.settled = 0

    async def duck(self, level: float, spare=()) -> None:
        self.log.append(("duck", level))
        self.order.append("duck")
        self.spared.append(set(spare))

    async def settle(self) -> None:
        self.settled += 1

    async def restore(self) -> None:
        self.log.append("restore")
        self.order.append("unduck")

    async def recover(self) -> None:
        self.log.append("recover")
        self.order.append("recover volumes")


class FakeMediaPlayers:
    """The media players: `gate`, when set, holds `pause` until it opens (a player slow to answer)."""

    def __init__(self, order: list[str] | None = None) -> None:
        self.log: list[str] = []
        self.order = order if order is not None else []
        self.gate: asyncio.Event | None = None
        self.paused_processes: set[int] = set()

    def processes(self) -> set[int]:
        return set(self.paused_processes)

    async def pause(self) -> None:
        if self.gate is not None:
            await self.gate.wait()
        self.log.append("pause")
        self.order.append("pause")

    async def resume(self) -> None:
        self.log.append("resume")
        self.order.append("resume")

    async def recover(self) -> None:
        self.log.append("recover")
        self.order.append("recover players")


class FakeSound:
    """The bridge's interruptions. `present` False: no bridge. `gate`, when set, holds `take` until it
    opens (a bridge that waits for a player to close the sound output). `output` None: refused.
    `unanswered`: `take` gives up, and `answer` is the bridge's late answer. `end_gate` holds the
    answer to `release`. `unanswered_ids`: those of a `take` that was cut off or `unanswered`,
    until its answer or `reconcile` comes. `held` has the ids given out and not released, which
    `reconcile` never ends; `released` every id that was ended, by `release` or `reconcile`, and
    `releases` the id of every call of `release`, whether or not it ended anything."""

    def __init__(self, order: list[str]) -> None:
        self.order = order
        self.present = True
        self.watched = 0
        self.gate: asyncio.Event | None = None
        self.end_gate: asyncio.Event | None = None
        self.output: str | None = "free"
        self.failure: Exception | None = None
        self.unanswered = False
        self.unanswered_ids: set[str] = set()
        self.list_fails = False  # `reconcile` learns nothing, and is still to be done
        self.answer: Any = None
        self.reasons: list[str] = []
        self.kept_display: list[bool] = []  # whether each `take` left a film's picture up
        self.active: list[str] = []
        self.held: set[str] = set()
        self.released: list[str] = []
        self.releases: list[str] = []
        self.reconciled: list[set[str]] = []

    @property
    def unclear(self) -> bool:
        return bool(self.unanswered_ids)

    async def watch(self, changed=None) -> None:
        self.watched += 1
        self.changed = changed

    def restart(self) -> None:
        """Another bridge has the name now, and knows of nothing."""
        self.active.clear()
        self.held.clear()
        self.changed()

    async def take(self, reason: str, late=None, wanted=lambda: True, keep_display=False) -> Hold | None:
        self.kept_display.append(keep_display)
        self.wanted = wanted
        self.reasons.append(reason)
        self.order.append("take")
        if self.failure is not None:
            raise self.failure
        hold = Hold(f"i{len(self.reasons)}", options=True, output=self.output or "", players=())
        if self.output is not None:
            self.active.append(hold.interruption_id)
        self.unanswered_ids.add(hold.interruption_id)
        if self.gate is not None:
            await self.gate.wait()
        if self.unanswered:

            def answer() -> None:
                self.unanswered_ids.discard(hold.interruption_id)
                self.held.add(hold.interruption_id)
                late(hold)

            self.answer = answer
            return None
        self.unanswered_ids.discard(hold.interruption_id)
        if self.output is None:
            return None
        self.held.add(hold.interruption_id)
        return hold

    async def release(self, hold: Hold) -> None:
        self.order.append("release")
        self.releases.append(hold.interruption_id)
        self.held.discard(hold.interruption_id)
        if hold.interruption_id in self.active:
            self.active.remove(hold.interruption_id)
            self.released.append(hold.interruption_id)
            if self.end_gate is not None:
                await self.end_gate.wait()

    async def reconcile(self, held: set[str]) -> None:
        self.reconciled.append(set(held))
        if self.list_fails:
            self.unanswered_ids.add("List")
            return
        for interruption_id in [i for i in self.active if i not in held | self.held]:
            self.active.remove(interruption_id)
            self.released.append(interruption_id)
        self.unanswered_ids.clear()

    def ended(self, *again: str) -> list[str]:
        """The ids that were ended, in order. None may have been released twice, but for `again`."""
        twice = [i for n, i in enumerate(self.releases) if i in self.releases[:n]]
        assert twice == list(again), f"released again: {twice}"
        return self.released


class FakeDisplay:
    """The television. `sound` None: no film has it."""

    def __init__(self) -> None:
        self.sound: str | None = None

    async def film_sound(self) -> str | None:
        return self.sound


class FakeLock:
    def __init__(self, locked: bool = False) -> None:
        self.locked = locked
        self._on_change = None

    async def watch(self, on_change) -> bool:
        self._on_change = on_change
        return self.locked

    async def set(self, locked: bool) -> None:
        self.locked = locked
        await self._on_change(locked)


class FakeOverlay:
    def __init__(self) -> None:
        self.appearance: dict[str, Any] | None = None
        self.stopped = False

    async def start(self, appearance) -> None:
        self.appearance = appearance

    async def stop(self) -> None:
        self.stopped = True


class FakeWindow:
    def __init__(self) -> None:
        self.running = False
        self.opens = 0
        self.raises = 0
        self.closes = 0
        self.missing = False

    async def open(self) -> None:
        if self.missing:
            raise FileNotFoundError(2, "No such file or directory")
        if self.running:
            self.raises += 1
        else:
            self.opens += 1
            self.running = True

    async def close(self) -> None:
        self.closes += 1
        self.running = False


class FakeUpdates:
    """The update unit and timer: a staged release may be waiting; starting the unit is counted."""

    def __init__(self) -> None:
        self.staged: dict[str, Any] | None = None
        self.automatic_on = True
        self.starts = 0
        self.broken = False
        self.switches: list[bool] = []

    def status(self) -> dict[str, Any]:
        return {"staged": self.staged, "checked": None, "result": None, "message": None}

    async def automatic(self) -> bool:
        if self.broken:
            raise OSError("systemd")
        return self.automatic_on

    async def set_automatic(self, on: bool) -> None:
        if self.broken:
            raise OSError("systemd")
        self.switches.append(on)
        self.automatic_on = on

    async def start(self) -> None:
        if self.broken:
            raise OSError("systemd")
        self.starts += 1


@dataclass
class RecordingPublisher:
    states: list[str] = field(default_factory=list)
    changes: int = 0
    streams: list[bool] = field(default_factory=list)
    levels: list[tuple[float, float]] = field(default_factory=list)
    transcripts: list[tuple[str, bool]] = field(default_factory=list)
    responses: list[str] = field(default_factory=list)
    modes: list[str] = field(default_factory=list)
    awaiting: list[bool] = field(default_factory=list)
    playbacks: list[str] = field(default_factory=list)
    presents: list[bool] = field(default_factory=list)
    expansions: list[str] = field(default_factory=list)
    expandables: list[bool] = field(default_factory=list)
    clock: Any = None

    def presented(self, on: bool) -> None:
        self.presents.append(on)

    def expanded(self, experience: str) -> None:
        self.expansions.append(experience)

    def expandable(self, on: bool) -> None:
        self.expandables.append(on)

    def state(self, state: str) -> None:
        self.states.append(state)

    def changed(self) -> None:
        self.changes += 1

    def streaming(self, on: bool) -> None:
        self.streams.append(on)

    def mode(self, mode: str) -> None:
        self.modes.append(mode)

    def awaiting_reply(self, on: bool) -> None:
        self.awaiting.append(on)

    def playback(self, status: str) -> None:
        self.playbacks.append(status)

    def level(self, value: float) -> None:
        self.levels.append((self.clock() if self.clock else 0.0, value))

    def transcript(self, text: str, final: bool) -> None:
        self.transcripts.append((text, final))

    def response(self, text: str) -> None:
        self.responses.append(text)


class FakeGlance:
    """Glance: what it shows, what it was asked, and a way to close what it shows (its own Back).
    `present` False: not on the bus. `queue_behind`: an experience it shows and never preempts.
    It refuses a presentation an experience does not have, as Glance does; `presentations` None
    is a Glance that does not list them in its state."""

    EXPERIENCES = ("camera", "video", "weather", "timer")
    PRESENTATIONS: ClassVar[dict[str, list[str]]] = {
        "camera": ["passive", "interactive", "fullscreen"],
        "video": ["passive", "interactive", "fullscreen"],
        "weather": ["interactive", "fullscreen"],
        "timer": ["interactive", "fullscreen"],
    }

    def __init__(self) -> None:
        self.present = True
        self.experiences = list(self.EXPERIENCES)
        self.presentations: dict[str, list[str]] | None = {
            name: list(names) for name, names in self.PRESENTATIONS.items()
        }
        self.active: dict[str, Any] | None = None
        self.opened: list[tuple[str, dict[str, Any], str]] = []
        self.dismissed: list[str] = []
        self.refuse: str | None = None
        self.queue_behind: str | None = None
        # While set and not open, `open` waits (Glance is slow to answer).
        self.gate: asyncio.Event | None = None
        self._on_change = None
        self._ids = 0

    def state(self) -> dict[str, Any] | None:
        if not self.present:
            return None
        fullscreen = self.active is not None and self.active["presentation"] == "fullscreen"
        listed = []
        for name in self.experiences:
            item: dict[str, Any] = {"id": name, "params": []}
            if self.presentations is not None:
                item["presentations"] = self.presentations[name]
            listed.append(item)
        return {
            "state": self.active["presentation"] if self.active else "idle",
            "capabilities": ["show", "open", "expand", "minimize", "dismiss", "toggle", "get_state"],
            "active": self.active,
            "experience": self.active["experience"] if fullscreen else None,
            "experiences": listed,
        }

    async def open(self, experience: str, params: dict[str, Any], presentation: str) -> str:
        if self.gate is not None:
            await self.gate.wait()
        if not self.present:
            raise GlanceError("unavailable", "org.bigscreen.Glance is not on the bus")
        if self.refuse:
            raise GlanceError(self.refuse, "refused")
        if presentation not in self.PRESENTATIONS[experience]:
            raise GlanceError("invalid_request", "presentation is not supported by this experience")
        self._ids += 1
        overlay_id = f"o{self._ids}"
        self.opened.append((experience, params, presentation))
        if self.queue_behind is None:
            self.active = {"overlay_id": overlay_id, "experience": experience, "presentation": presentation}
        self.changed()
        return overlay_id

    async def dismiss(self, overlay_id: str) -> None:
        self.dismissed.append(overlay_id)
        if self.active and self.active["overlay_id"] == overlay_id:
            self.active = None
            self.changed()

    async def watch(self, on_change) -> None:
        self._on_change = on_change

    def changed(self) -> None:
        if self._on_change is not None:
            self._on_change()

    def back(self) -> None:
        """Glance's own Back, while its experience has the keyboard."""
        self.active = None
        self.changed()


class FakeGlanceAdapter:
    """FakeGlance behind the port's async `state`."""

    def __init__(self, fake: FakeGlance) -> None:
        self.fake = fake

    async def state(self):
        return self.fake.state()

    def __getattr__(self, name):
        return getattr(self.fake, name)


class FakeCards:
    """Cards by the answer's text: `cards[text]` is the card of the answer `text`."""

    def __init__(self) -> None:
        self.cards: dict[str, Card] = {}
        self.asked: list[Any] = []
        self.gate: asyncio.Event | None = None

    async def card_for(self, answer) -> Card | None:
        self.asked.append(answer)
        if self.gate is not None:
            await self.gate.wait()
        return self.cards.get(answer.text)


class MemoryStore:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.saved: list[Settings] = []

    def load(self) -> Settings:
        return self.settings

    def save(self, settings: Settings) -> None:
        self.settings = settings
        self.saved.append(settings)


class FakeDetector:
    """Fires on a chunk that starts with WAKE."""

    phrase = "Okay Nabu"

    def __init__(self) -> None:
        self.fed: list[bytes] = []
        self.resets = 0
        self.log: list[str] = []

    def feed(self, pcm: bytes) -> bool:
        self.fed.append(pcm)
        self.log.append("feed")
        return pcm.startswith(b"WAKE")

    def reset(self) -> None:
        self.resets += 1
        self.log.append("reset")


class FakePartials:
    def __init__(self) -> None:
        self.heard = ""
        self.resets = 0

    def feed(self, pcm: bytes) -> str:
        self.heard += pcm[:1].decode("latin-1")
        return self.heard

    def reset(self) -> None:
        self.resets += 1
        self.heard = ""


class World:
    """A service wired to fakes, plus handles on each fake."""

    started: ClassVar[list["World"]] = []

    def __init__(
        self, settings: Settings | None = None, *, detector=True, partials=False, microphone=True, sound=False
    ) -> None:
        self.clock = FakeClock()
        self.store = MemoryStore(settings)
        self.ha = FakeHomeAssistant()
        self.capture = FakeCapture()
        # What the player, the ducker and the media players did, in the order they did it.
        self.order: list[str] = []
        self.player = FakePlayer(self.order)
        self.ducker = FakeDucker(self.order)
        self.media = FakeMediaPlayers(self.order)
        # `sound`: with the bridge's interruptions; else the service is given none.
        self.sound = FakeSound(self.order)
        self.display = FakeDisplay()
        self.lock = FakeLock()
        self.overlay = FakeOverlay()
        self.window = FakeWindow()
        self.updates = FakeUpdates()
        self.glance = FakeGlance()
        self.cards = FakeCards()
        self.publisher = RecordingPublisher(clock=self.clock)
        self.detector = FakeDetector() if detector else None
        self.detector_fails = "not_installed"
        self.partials_fail: str | None = None
        self.partials = FakePartials() if partials else None
        self.microphone = microphone
        self.presence_checks = 0

        async def present(target):
            self.presence_checks += 1
            return self.microphone

        async def immediate(work):
            return work()

        self.service = Service(
            store=self.store,
            ha=self.ha,
            capture=self.capture,
            player=self.player,
            ducker=self.ducker,
            media=self.media,
            sound=self.sound if sound else None,
            display=self.display,
            lock=self.lock,
            overlay=self.overlay,
            publisher=self.publisher,
            window=self.window,
            updates=self.updates,
            glance=FakeGlanceAdapter(self.glance),
            cards=self.cards,
            wake_word=self.make_wake_word,
            partials=self.make_partials,
            microphone_present=present,
            version="0.1.0",
            clock=self.clock,
            sleep=self.clock.sleep,
            executor=immediate,
        )

    def make_wake_word(self, model: str) -> FakeDetector:
        if self.detector is None:
            raise Unavailable(self.detector_fails)
        return self.detector

    def make_partials(self) -> FakePartials | None:
        if self.partials_fail is not None:
            raise Unavailable(self.partials_fail)
        return self.partials

    async def start(self) -> None:
        World.started.append(self)
        await self.service.start()
        await settle()

    async def execute(self, command: str, request_id: str | None = None, **arguments) -> dict[str, Any]:
        import json
        import uuid

        request = {"id": request_id or uuid.uuid4().hex, "command": command, **arguments}
        reply = json.loads(await self.service.execute(json.dumps(request)))
        await settle()
        return reply

    async def audio(self, *chunks: bytes) -> None:
        for chunk in chunks:
            self.capture.emit(chunk)
            await settle()

    @property
    def state(self) -> str:
        return self.service.session.state
