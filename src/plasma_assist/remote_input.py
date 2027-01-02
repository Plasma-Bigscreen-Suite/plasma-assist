"""Turns that Couchloom Cast hands over: a phone as the microphone, or a typed request.

`RemoteInput` belongs to the service and does what a turn from a stream needs besides an ordinary one:

- It answers `Open`, starts the turn, moves the caller's audio to the turn's run, and tells the caller
  how the turn goes (core/remote.py `Relay`), up to exactly one last event.
- Destination `tv`: the turn is one of the service's own session, so the overlay, the voice and cards
  work as for any turn. Other programs are turned down, but what plays goes on (session.py).
- Destination `silent`: the turn has a session of its own that nothing publishes. The service's session
  is not touched, so no property changes and no signal is emitted but `StateChanged` for
  `remote_input.busy`.
- One turn at a time, whoever started it. The television wins: its `cancel`, `back` and `toggle` end a
  phone's turn, and a phone never ends anything but an answer that is only still shown.
- Audio waits here only until Home Assistant takes it: at most MAX_WAITING bytes, in memory. The end
  of the audio waits in the same queue, so it never overtakes what was said before it.
- The caller's end closing while the turn listens cancels it: a broken stream is never the end of the
  speech. After the end of the audio, or with a typed request, the turn runs on without a listener.

The log has one line per turn: its id, input, mode, destination, duration, bytes and outcome. Never
what was said, typed or answered, nor the conversation."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from .core import events, policy, protocol, remote, session
from .core.audio import BYTES_PER_SECOND
from .core.protocol import Refusal
from .core.session import Session
from .ports import CallerStream, PipelineRun

if TYPE_CHECKING:
    from .service import Service

log = logging.getLogger(__name__)

# The phone's start buffer (2 s, sent at once), and 3 s of speech while Home Assistant starts the run.
MAX_WAITING = 5 * BYTES_PER_SECOND


class RemoteTurn:
    """One turn, its stream and what waits between them."""

    def __init__(
        self, request: remote.OpenRequest, stream: CallerStream, own: Session, spoken: bool, now: float
    ) -> None:
        assert own.turn is not None
        self.request = request
        self.stream = stream
        self.session = own
        self.number = own.turn
        self.relay = remote.Relay(request, spoken=spoken)
        self.since = now
        self.reason = remote.TELEVISION
        self.received = 0
        self.waiting = 0
        # Audio, and None for its end.
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.ended = False
        self.told = False
        # Set at every change of the session: the run may take audio now.
        self.moved = asyncio.Event()
        self.pump: asyncio.Task[None] | None = None
        # A silent turn's own run and timer.
        self.run: PipelineRun | None = None
        self.timer: asyncio.Task[None] | None = None

    @property
    def silent(self) -> bool:
        return self.request.origin.destination == remote.SILENT

    @property
    def over(self) -> bool:
        return self.session.turn != self.number

    @property
    def listens(self) -> bool:
        return not self.over and self.session.hearing


class RemoteInput:
    def __init__(self, service: "Service") -> None:
        self._service = service
        self._turn: RemoteTurn | None = None

    # What the service asks.

    @property
    def active(self) -> bool:
        """Whether a phone has the turn: the television's microphone is not listened to."""
        return self._turn is not None

    @property
    def silent(self) -> bool:
        return self._turn is not None and self._turn.silent

    @property
    def busy(self) -> bool:
        """Whether a turn runs, whoever started it; one whose answer is only still shown does not."""
        own = self._service.session
        return self.silent or (own.state != session.IDLE and not own.showing)

    def status(self) -> dict[str, Any]:
        """`remote_input` of `get_state`."""
        service = self._service
        settings = service.settings
        possible = policy.remote_refusal(service.conditions()) is None
        return {
            "protocol": remote.PROTOCOL,
            "audio": possible,
            "text": possible,
            "busy": self.busy,
            "destinations": list(remote.DESTINATIONS),
            "live_transcription": settings.captions and service.has_partials,
            "listen_timeout": settings.listen_timeout,
            "max_hold": settings.max_hold,
            "reply_window": settings.reply_window,
            "conversation_window": settings.conversation_window,
            "max_text": remote.MAX_TEXT,
        }

    def cancel(self, reason: str) -> bool:
        """End the phone's turn, if there is one, and tell its caller why. Whether there was one."""
        turn = self._turn
        if turn is None:
            return False
        turn.reason = reason
        self._apply(turn, turn.session.cancel(self._service.clock()))
        return True

    async def close(self) -> None:
        """The service stops."""
        turn = self._turn
        if turn is None:
            return
        run, turn.run = turn.run, None
        self.cancel(remote.SHUTDOWN)
        await turn.stream.stop()
        if run is not None:
            await self._service._quietly(run.cancel())

    # Open.

    async def open(self, raw: str, stream: CallerStream, trusted: Callable[[], Awaitable[bool]]) -> str:
        """The reply to `Open`. `trusted`: whether the caller is Couchloom Cast now. After an error the
        stream is closed and nothing has changed. Never raises."""
        request_id = ""
        try:
            request = remote.parse(raw)
            request_id = request.id
            if not await trusted():
                raise Refusal("untrusted", "only Couchloom Cast may open an input")
            turn = self._begin(request, stream)
        except Refusal as refusal:
            await stream.stop()
            return protocol.error(refusal.request_id or request_id, refusal.code, refusal.message)
        except Exception as error:  # a bug, or the bus went away: say which kind, never what it carried
            log.error("Open failed: %s", type(error).__name__)
            await stream.stop()
            return protocol.error(request_id, "internal", f"{type(error).__name__} in Open")
        try:
            await stream.start(
                lambda pcm: self._audio(turn, pcm),
                lambda reason: self._gone(turn, reason),
            )
        except OSError:
            self._gone(turn, "closed")
        return protocol.ok(request.id, {"state": turn.relay.first})

    def _begin(self, request: remote.OpenRequest, stream: CallerStream) -> RemoteTurn:
        """Start the turn, or raise the Refusal. Without a pause: what was checked still holds."""
        service = self._service
        if not service.started:
            raise Refusal("not_ready", "the assistant is starting")
        if not service.ha.connected:
            service.ha.poke()
        refusal = policy.remote_refusal(service.conditions())
        if refusal is None and self.busy:
            refusal = Refusal("busy", "another turn is running")
        if refusal is not None:
            raise refusal
        now = service.clock()
        service.make_way()
        if request.origin.destination == remote.SILENT:
            # Nothing is spoken and no other program gives way.
            own = Session(replace(service.settings, tts=False, ducking=False, pause_playback=False))
        else:
            own = service.session
        effects = own.open(request, now)
        turn = RemoteTurn(request, stream, own, service.settings.tts, now)
        stream.on_control = lambda kind: self._control(turn, kind)
        self._turn = turn
        turn.pump = asyncio.create_task(self._pump(turn))
        self._apply(turn, effects)
        return turn

    # What comes from the caller.

    def _audio(self, turn: RemoteTurn, pcm: bytes) -> None:
        if turn.ended or not turn.listens:
            return  # on its way when the turn stopped listening
        turn.received += len(pcm)
        turn.waiting += len(pcm)
        if turn.waiting > MAX_WAITING:
            self._fail(turn, remote.OVERFLOW)
        else:
            turn.queue.put_nowait(pcm)

    def _control(self, turn: RemoteTurn, kind: str) -> None:
        if turn is not self._turn:
            return
        if kind == remote.CANCEL:
            self.cancel(remote.CALLER)
        elif not turn.ended:
            turn.ended = True
            turn.queue.put_nowait(None)

    def _gone(self, turn: RemoteTurn, reason: str) -> None:
        """The caller's end closed, or sent what is no frame (then this end closes as well)."""
        if turn is self._turn and (reason != "closed" or (turn.listens and not turn.ended)):
            self.cancel(remote.CALLER)

    async def _pump(self, turn: RemoteTurn) -> None:
        """The caller's audio, in order, to the turn's run once that has started."""
        while True:
            pcm = await turn.queue.get()
            while turn.session.state == session.WAKE:
                turn.moved.clear()
                await turn.moved.wait()
            if pcm is None:
                self._apply(turn, turn.session.end_audio(self._service.clock()))
                continue
            turn.waiting -= len(pcm)
            if not turn.session.streaming:
                continue
            if turn.silent:
                await self._send(turn, pcm)
            else:
                await self._service._route(pcm, remote=True)

    # The turn.

    def sync(self) -> None:
        """Tell the caller what changed. Called after every change of the turn's session."""
        turn = self._turn
        if turn is None:
            return
        progress = None if turn.over else turn.session.progress
        news = turn.relay.cancelled(turn.reason) if progress is None else turn.relay.progress(progress)
        for event in news:
            self._quietly(turn.stream.send, event)
        turn.moved.set()
        if turn.relay.outcome is not None and not turn.told:
            turn.told = True
            self._quietly(turn.stream.finish)
            if turn.pump is not None:
                turn.pump.cancel()
            origin = turn.request.origin
            log.info(
                "turn %r from cast: %s, mode %s, to %s, %.1f s, %d bytes, %s",
                turn.request.id,
                origin.input,
                turn.request.mode,
                origin.destination,
                self._service.clock() - turn.since,
                turn.received,
                turn.relay.outcome,
            )
        if progress is None:
            self._turn = None

    @staticmethod
    def _quietly(work: Callable[..., None], *arguments: Any) -> None:
        """A stream that fails takes nothing with it: the turn goes on, and it ends when it ends."""
        try:
            work(*arguments)
        except Exception as error:  # which kind, never what it carried
            log.error("the stream of a turn failed: %s", type(error).__name__)

    def _apply(self, turn: RemoteTurn, effects: list[session.Effect]) -> None:
        service = self._service
        if not turn.silent:
            service._apply(effects)
            return
        for effect in effects:
            if isinstance(effect, session.StartRun):
                service._spawn(self._follow(turn, effect))
            elif isinstance(effect, session.EndAudio):
                assert turn.run is not None  # only a run that started listens
                service._spawn(service._quietly(turn.run.end_audio()))
            elif isinstance(effect, session.CancelRun) and turn.run is not None:
                run, turn.run = turn.run, None
                service._spawn(service._quietly(run.cancel()))
            # Captions and answers go to the caller only (sync).
        self.sync()
        if turn.session.showing:
            # There is nobody to read the answer on the television: the turn is over.
            turn.session.cancel(service.clock())
            self.sync()
        self._arm(turn)
        service._reconcile()

    def _fail(self, turn: RemoteTurn, code: str) -> None:
        self._apply(turn, turn.session.update(events.Failed(code, ""), self._service.clock()))

    # A silent turn's run and timer: what the service does for its own session.

    async def _follow(self, turn: RemoteTurn, start: session.StartRun) -> None:
        service = self._service
        try:
            run = await service.ha.run(
                "stt" if start.text is None else "intent",
                "intent",
                pipeline=service.settings.pipeline,
                conversation_id=start.conversation_id,
                hold=start.hold,
                text=start.text,
            )
        except Exception as error:
            if not turn.over:
                self._fail(turn, getattr(error, "code", "unavailable"))
            return
        if turn.over:
            await service._quietly(run.cancel())
            return
        turn.run = run
        async for kind, data in run.events():
            if turn.over:
                break
            update = events.interpret(kind, data)
            if update is not None:
                if isinstance(update, events.RunStarted):
                    service._captions_reset()
                self._apply(turn, turn.session.update(update, service.clock()))

    async def _send(self, turn: RemoteTurn, pcm: bytes) -> None:
        assert turn.run is not None  # only a run that started takes audio
        try:
            await turn.run.send_audio(pcm)
        except Exception as error:
            self._fail(turn, getattr(error, "code", "connection-lost"))
            return
        guess = await self._service.guess(pcm)
        if guess is not None:
            self._apply(turn, turn.session.caption(guess))

    def _arm(self, turn: RemoteTurn) -> None:
        if turn.timer is not None:
            turn.timer.cancel()
            turn.timer = None
        if turn.session.deadline is not None:
            turn.timer = asyncio.create_task(self._wait_for(turn, turn.session.deadline))

    async def _wait_for(self, turn: RemoteTurn, deadline: float) -> None:
        service = self._service
        await service.sleep(max(0.0, deadline - service.clock()))
        turn.timer = None
        self._apply(turn, turn.session.tick(service.clock()))
