"""Home Assistant's WebSocket API: authentication, pipeline runs with binary audio, reconnection.

Shapes follow Home Assistant's `websocket_api` and `assist_pipeline` components: after
`auth_required` the client sends `{"type": "auth", "access_token": ...}` and gets `auth_ok` or
`auth_invalid`; `assist_pipeline/run` is answered with a `result`, then `event` messages whose
`event` is `{"type", "data", "timestamp"}`; audio goes in binary frames of one handler-id byte
(from `run-start`'s `runner_data.stt_binary_handler_id`) and raw PCM; a frame of the handler byte
alone ends the audio; `unsubscribe_events` with the run's id cancels it.

Order of the end of a run: an `error` event is always followed by `run-end`, except for Home
Assistant's own pipeline timeout, where the cancelled run sends `run-end` and the WebSocket layer
then sends `error{"code": "timeout"}`. A run's events stop at the first `run-end` or `error`, so
the late one is dropped.

Push-to-talk (`hold`): the documented way to end a run's audio is the frame of the handler byte
alone, which is sent when the button is let go. So that Home Assistant does not end the audio
itself at the first pause, the run also asks for `input.no_vad`: Home Assistant's
`assist_pipeline/run` reads it for runs that start at `stt` as well as `wake_word`
(`AudioSettings.is_vad_enabled`), but documents it nowhere and lists it only in the schema of the
`wake_word` stage. If a Home Assistant refuses it (`invalid_format`), the run is asked for again
without it: the turn still works, and Home Assistant may then end it at a long pause.

A typed request (`text`) is a run that starts at `intent` with `input: {"text": ...}` and takes no
audio: `run-start` then has no `stt_binary_handler_id`, and the first event after it is
`intent-start` (read in websocket_api.py of Home Assistant 2025.12.0 and 2026.12.0).

A rejected token is not tried again until the credentials change or `poke()` is called: Home
Assistant counts failed logins and can ban the address.

Voice timers: on every connection the client sends `bigscreen_bridge/timers/subscribe` once
(Home Assistant's Bigscreen integration, ha-bigscreen-bridge `timers.py`), with the bridge's own
device id when the bridge says it. The subscription's events give the television's device id in
Home Assistant, which then goes into every `assist_pipeline/run` (`device_id`), so that Home
Assistant starts timers for the television, and every change of its timers, which go to
`on_timer`. A Home Assistant without the integration, or one that refuses (`unknown_command`,
`not_found`, anything), has no timers: runs go without `device_id`, as before, and it is asked
again only on the next connection.

The token is read from the credentials file on every connection attempt (so `plasma-assist setup`
takes effect without a restart) and never logged. TLS certificates are always verified."""

import asyncio
import itertools
import json
import logging
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import aiohttp

from ..core import credentials, redact
from ..core.audio import SAMPLE_RATE
from ..core.credentials import Target
from ..core.timers import DEVICE_ID

log = logging.getLogger(__name__)

BACKOFF = (1.0, 2.0, 5.0, 10.0, 30.0, 60.0)
UNCONFIGURED_POLL = 5.0
COMMAND_TIMEOUT = 10.0
MAX_MESSAGE = 4 * 1024 * 1024
MAX_FETCH = 16 * 1024 * 1024
# A run that streams for the wake word stays open this long before it is started again.
WAKE_RUN_TIMEOUT = 3600
CONNECT = aiohttp.ClientTimeout(total=None, connect=10, sock_connect=10, sock_read=None)
TIMERS = "bigscreen_bridge/timers/subscribe"

Credentials = tuple[Target, str]


async def _no_bridge() -> str | None:
    return None


class HomeAssistantError(Exception):
    """Home Assistant refused something, or could not be reached. `code` is Home Assistant's own
    error code where there is one, else one of: unavailable, connection-lost, timeout,
    not-configured, auth-invalid, insecure."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


async def resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({info[4][0] for info in infos})


class Run:
    """One pipeline run on the current connection."""

    def __init__(self, client: "Client", connection: "_Connection", run_id: int) -> None:
        self._client = client
        self._connection = connection
        self.id = run_id
        self.handler_id: int | None = None
        self._queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.finished = False
        self._audio_ended = False
        self.frames_sent = 0

    def _deliver(self, kind: str, data: Any) -> None:
        if self.finished:
            return
        if kind == "run-start" and isinstance(data, dict):
            handler = (data.get("runner_data") or {}).get("stt_binary_handler_id")
            if type(handler) is int and 1 <= handler <= 255:
                self.handler_id = handler
        self._queue.put_nowait((kind, data))
        if kind in ("run-end", "error"):
            self.finished = True
            self._connection.runs.pop(self.id, None)

    async def events(self) -> AsyncIterator[tuple[str, Any]]:
        while True:
            kind, data = await self._queue.get()
            yield kind, data
            if kind in ("run-end", "error"):
                return

    async def send_audio(self, pcm: bytes) -> None:
        if self.handler_id is None or self._audio_ended or self.finished or not pcm:
            return
        await self._connection.send_bytes(bytes([self.handler_id]) + pcm)
        self.frames_sent += 1

    async def end_audio(self) -> None:
        if self.handler_id is None or self._audio_ended or self.finished:
            return
        self._audio_ended = True
        await self._connection.send_bytes(bytes([self.handler_id]))

    async def cancel(self) -> None:
        if self.finished:
            return
        self.finished = True
        self._connection.runs.pop(self.id, None)
        # Home Assistant sends nothing more for it: whoever follows `events` is let go here.
        self._queue.put_nowait(("run-end", None))
        try:
            await self._connection.command({"type": "unsubscribe_events", "subscription": self.id})
        except HomeAssistantError as error:
            # The run may have ended on its own meanwhile; nothing is left to stop.
            log.debug("cancelling run %s: %s", self.id, error.code)


class _Connection:
    """One authenticated WebSocket connection and what is waiting on it."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        self.ws = ws
        self.ids = itertools.count(1)
        self.results: dict[int, asyncio.Future[Any]] = {}
        self.runs: dict[int, Run] = {}
        # Subscriptions other than runs: message id -> what gets their events.
        self.streams: dict[int, Callable[[Any], None]] = {}
        self.lock = asyncio.Lock()

    async def send_bytes(self, data: bytes) -> None:
        try:
            await self.ws.send_bytes(data)
        except (aiohttp.ClientError, ConnectionError, RuntimeError) as error:
            raise HomeAssistantError("connection-lost", type(error).__name__) from None

    async def command(
        self,
        message: dict[str, Any],
        *,
        register: Run | None = None,
        stream: Callable[[Any], None] | None = None,
    ) -> Any:
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        async with self.lock:
            # Home Assistant wants ids to increase, so taking one and sending it happen together.
            message_id = next(self.ids)
            self.results[message_id] = future
            if register is not None:
                register.id = message_id
                self.runs[message_id] = register
            if stream is not None:
                self.streams[message_id] = stream
            try:
                await self.ws.send_str(json.dumps({"id": message_id, **message}))
            except (aiohttp.ClientError, ConnectionError, RuntimeError) as error:
                self.results.pop(message_id, None)
                self.runs.pop(message_id, None)
                self.streams.pop(message_id, None)
                raise HomeAssistantError("connection-lost", type(error).__name__) from None
        try:
            return await asyncio.wait_for(future, COMMAND_TIMEOUT)
        except BaseException as error:
            # A refused or unanswered subscription gets no events.
            self.streams.pop(message_id, None)
            if isinstance(error, TimeoutError):
                raise HomeAssistantError("timeout", "Home Assistant did not answer") from None
            raise
        finally:
            self.results.pop(message_id, None)

    def dispatch(self, message: Any) -> None:
        if not isinstance(message, dict) or type(message.get("id")) is not int:
            return
        message_id = message["id"]
        if message.get("type") == "result":
            future = self.results.get(message_id)
            if future is None or future.done():
                return
            if message.get("success") is True:
                future.set_result(message.get("result"))
            else:
                error = message.get("error") if isinstance(message.get("error"), dict) else {}
                code = str(error.get("code") or "unknown")[:64]
                future.set_exception(HomeAssistantError(code, str(error.get("message") or "")[:300]))
        elif message.get("type") == "event":
            run = self.runs.get(message_id)
            event = message.get("event")
            if run is not None and isinstance(event, dict):
                run._deliver(str(event.get("type")), event.get("data"))
            elif message_id in self.streams:
                self.streams[message_id](event)

    def lost(self) -> None:
        for future in self.results.values():
            if not future.done():
                future.set_exception(HomeAssistantError("connection-lost", "the connection closed"))
        for run in list(self.runs.values()):
            run._deliver("error", {"code": "connection-lost", "message": "the connection closed"})
        self.runs.clear()
        self.streams.clear()


class Client:
    """Keeps one connection to Home Assistant open and runs pipelines on it."""

    def __init__(
        self,
        load: Callable[[], Credentials | None],
        *,
        session: Callable[[], aiohttp.ClientSession] = lambda: aiohttp.ClientSession(timeout=CONNECT),
        resolver: Callable[[str], Awaitable[list[str]]] = resolve,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        on_change: Callable[[], None] = lambda: None,
        stamp: Callable[[], object] = lambda: None,
        bridge_id: Callable[[], Awaitable[str | None]] = _no_bridge,
        on_timer: Callable[[Any], None] = lambda event: None,
    ) -> None:
        self._load = load
        self._stamp = stamp
        self._session_factory = session
        self._resolver = resolver
        self._sleep = sleep
        self._on_change = on_change
        self._bridge_id = bridge_id
        self._on_timer = on_timer
        self._session: aiohttp.ClientSession | None = None
        self._connection: _Connection | None = None
        self._target: Target | None = None
        self._configured = False
        self._wake = asyncio.Event()
        self.last_error: str | None = None
        self.version: str | None = None
        # The television's device in Home Assistant, from the timer subscription of this
        # connection; None without one.
        self.device_id: str | None = None

    @property
    def configured(self) -> bool:
        return self._configured

    @property
    def connected(self) -> bool:
        return self._connection is not None

    def poke(self) -> None:
        """Try to connect now instead of after the back-off (after setup, or on activation)."""
        self._wake.set()

    async def reload(self) -> None:
        """The credentials changed (in the settings window): close the connection, and `serve`
        reads them again at once and connects with the new ones, or not at all."""
        self._wake.set()
        connection = self._connection
        if connection is not None:
            await connection.ws.close()

    async def serve(self) -> None:
        """Connect, stay connected, reconnect with back-off. Runs until cancelled."""
        failures = 0
        try:
            while True:
                found = self._load()
                if self._configured != (found is not None):
                    self._configured = found is not None
                    self._on_change()
                if found is None:
                    await self._pause(UNCONFIGURED_POLL)
                    continue
                try:
                    await self._connect(*found)
                except HomeAssistantError as error:
                    self.last_error = error.code
                    log.warning("Home Assistant at %s: %s", redact.url(found[0].base), error.code)
                    if error.code == "auth-invalid":
                        # Home Assistant counts every rejected login and may ban this address:
                        # wait for new credentials (setup pokes, or the file changes) instead.
                        await self._await_new_credentials()
                        failures = 0
                        continue
                    failures += 1
                    await self._pause(BACKOFF[min(failures, len(BACKOFF)) - 1])
                    continue
                failures = 0
                self.last_error = None
                assert self._connection is not None
                timers = asyncio.create_task(self._subscribe_timers(self._connection))
                try:
                    await self._listen()
                finally:
                    timers.cancel()
                    await asyncio.gather(timers, return_exceptions=True)
                await self._pause(BACKOFF[0])
        finally:
            await self.close()

    async def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            connection.lost()
            await connection.ws.close()
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def check(self, target: Target, token: str) -> str | None:
        """Log in once with these credentials, then disconnect (for setup). Home Assistant's version,
        or HomeAssistantError. Not to be called while `serve` runs."""
        try:
            await self._connect(target, token)
        finally:
            await self.close()
        return self.version

    async def _await_new_credentials(self) -> None:
        stamp = self._stamp()
        log.warning("The access token was rejected; run plasma-assist setup to enter a new one")
        while not await self._pause(UNCONFIGURED_POLL) and self._stamp() == stamp:
            pass

    async def _pause(self, seconds: float) -> bool:
        """Wait `seconds`, or less if poked. Whether it was poked."""
        if self._wake.is_set():
            self._wake.clear()
            return True
        sleeper = asyncio.ensure_future(self._sleep(seconds))
        waker = asyncio.ensure_future(self._wake.wait())
        try:
            await asyncio.wait((sleeper, waker), return_when=asyncio.FIRST_COMPLETED)
        finally:
            sleeper.cancel()
            waker.cancel()
        poked = self._wake.is_set()
        self._wake.clear()
        return poked

    async def _connect(self, target: Target, token: str) -> None:
        if target.plain:
            try:
                addresses = await self._resolver(target.host)
            except OSError:
                raise HomeAssistantError("unavailable", "the name does not resolve") from None
            if not credentials.plain_allowed(addresses):
                raise HomeAssistantError("insecure", "http:// to an address outside the home")
            log.warning(credentials.PLAIN_WARNING)
        if self._session is None:
            self._session = self._session_factory()
        try:
            ws = await self._session.ws_connect(target.websocket, heartbeat=30, max_msg_size=MAX_MESSAGE)
        except (aiohttp.ClientError, OSError, TimeoutError) as error:
            raise HomeAssistantError("unavailable", type(error).__name__) from None
        try:
            await self._authenticate(ws, token)
        except BaseException:
            await ws.close()
            raise
        self._target = target
        self._connection = _Connection(ws)
        log.info("Connected to Home Assistant %s at %s", self.version or "", redact.url(target.base))
        self._on_change()

    async def _authenticate(self, ws: aiohttp.ClientWebSocketResponse, token: str) -> None:
        async def receive() -> dict[str, Any]:
            try:
                message = await ws.receive(timeout=COMMAND_TIMEOUT)
            except TimeoutError:
                raise HomeAssistantError("timeout", "no answer during authentication") from None
            if message.type != aiohttp.WSMsgType.TEXT:
                raise HomeAssistantError("unavailable", "the connection closed during authentication")
            try:
                decoded = json.loads(message.data)
            except ValueError:
                decoded = None
            if not isinstance(decoded, dict):
                raise HomeAssistantError("unavailable", "not Home Assistant's WebSocket API")
            return decoded

        hello = await receive()
        if hello.get("type") != "auth_required":
            raise HomeAssistantError("unavailable", "not Home Assistant's WebSocket API")
        await ws.send_str(json.dumps({"type": "auth", "access_token": token}))
        answer = await receive()
        if answer.get("type") == "auth_invalid":
            raise HomeAssistantError("auth-invalid", "Home Assistant rejected the access token")
        if answer.get("type") != "auth_ok":
            raise HomeAssistantError("unavailable", "unexpected answer to authentication")
        version = answer.get("ha_version")
        self.version = version[:32] if isinstance(version, str) else None

    async def _subscribe_timers(self, connection: _Connection) -> None:
        """Follow the television's timers on this connection, if Home Assistant has them."""
        message: dict[str, Any] = {"type": TIMERS}
        try:
            bridge_id = await self._bridge_id()
        except Exception as error:  # the bridge is optional: without its id, the only television
            log.debug("the bridge's device id: %s", type(error).__name__)
            bridge_id = None
        if bridge_id is not None:
            message["bridge_id"] = bridge_id
        try:
            await connection.command(message, stream=self._timer_event)
        except HomeAssistantError as error:
            log.info("No voice timers on this Home Assistant (%s)", error.code)

    def _timer_event(self, event: Any) -> None:
        device_id = event.get("device_id") if isinstance(event, dict) else None
        if isinstance(device_id, str) and DEVICE_ID.match(device_id) and device_id != self.device_id:
            self.device_id = device_id
            log.info("Timers are set for this television in Home Assistant")
            # Runs already open (the wake word's) were asked for without it.
            self._on_change()
        self._on_timer(event)

    async def _listen(self) -> None:
        connection = self._connection
        assert connection is not None
        try:
            async for message in connection.ws:
                if message.type != aiohttp.WSMsgType.TEXT:
                    break
                try:
                    decoded = json.loads(message.data)
                except ValueError:
                    continue
                for item in decoded if isinstance(decoded, list) else [decoded]:
                    connection.dispatch(item)
        finally:
            self._connection = None
            self.device_id = None
            connection.lost()
            await connection.ws.close()
            log.warning("The connection to Home Assistant closed")
            self._on_change()

    def _require(self) -> _Connection:
        if self._connection is None:
            code = "not-configured" if not self._configured else "unavailable"
            raise HomeAssistantError(code, "Home Assistant is not connected")
        return self._connection

    async def command(self, message: dict[str, Any]) -> Any:
        """One command on the connection and its result (for the data of a card)."""
        return await self._require().command(message)

    async def pipelines(self) -> tuple[list[dict[str, Any]], str | None]:
        """The pipelines and the id of the preferred one."""
        result = await self._require().command({"type": "assist_pipeline/pipeline/list"})
        if not isinstance(result, dict):
            return [], None
        found = [item for item in result.get("pipelines") or [] if isinstance(item, dict)]
        preferred = result.get("preferred_pipeline")
        return found, preferred if isinstance(preferred, str) else None

    async def pipeline_id(self, wanted: str | None) -> str | None:
        """The id of the pipeline named (or with the id) `wanted`; None means the preferred one."""
        if wanted is None:
            return None
        found, _ = await self.pipelines()
        for pipeline in found:
            if wanted in (pipeline.get("id"), pipeline.get("name")):
                return str(pipeline["id"])
        raise HomeAssistantError("pipeline-not-found", "no such pipeline")

    async def run(
        self,
        start_stage: str,
        end_stage: str,
        *,
        pipeline: str | None = None,
        conversation_id: str | None = None,
        wake_word_phrase: str | None = None,
        buffer_seconds: float = 0,
        hold: bool = False,
        text: str | None = None,
    ) -> Run:
        connection = self._require()
        audio_input: dict[str, Any] = {"sample_rate": SAMPLE_RATE}
        message: dict[str, Any] = {
            "type": "assist_pipeline/run",
            "start_stage": start_stage,
            "end_stage": end_stage,
            "input": audio_input,
        }
        if text is not None:
            message["input"] = {"text": text}
        elif start_stage == "wake_word":
            # Listen until the wake word, however long the room stays quiet; Home Assistant keeps
            # this much audio from before the detection for speech to text.
            audio_input.update(timeout=0, audio_seconds_to_buffer=buffer_seconds)
            message["timeout"] = WAKE_RUN_TIMEOUT
        elif start_stage == "stt" and wake_word_phrase:
            # Lets Home Assistant drop a wake-up that another satellite already took.
            audio_input["wake_word_phrase"] = wake_word_phrase
        pipeline_id = await self.pipeline_id(pipeline)
        if pipeline_id is not None:
            message["pipeline"] = pipeline_id
        if conversation_id is not None:
            message["conversation_id"] = conversation_id
        if self.device_id is not None:
            # Timers said in this run are the television's (and its area is the default one).
            message["device_id"] = self.device_id
        if hold and start_stage == "stt":
            audio_input["no_vad"] = True
            try:
                return await self._start(connection, message)
            except HomeAssistantError as error:
                if error.code != "invalid_format":
                    raise
                log.info("Home Assistant does not take no_vad; it may end a held turn at a pause")
                del audio_input["no_vad"]
        return await self._start(connection, message)

    async def _start(self, connection: _Connection, message: dict[str, Any]) -> Run:
        run = Run(self, connection, 0)
        try:
            await connection.command(message, register=run)
        except HomeAssistantError:
            connection.runs.pop(run.id, None)
            raise
        return run

    async def fetch(self, path: str) -> bytes:
        """The body at `path` on Home Assistant: a relative path, or a URL on the same origin.
        A redirect is an error, as any other answer but 200."""
        target = self._target
        if target is None or self._session is None:
            raise HomeAssistantError("unavailable", "Home Assistant is not connected")
        if path.startswith("/") and not path.startswith("//"):
            url = target.base + path
        elif path.startswith(target.base + "/"):
            url = path
        else:
            raise HomeAssistantError("untrusted", "the answer is not on Home Assistant")
        # A redirect is not followed: it could lead away from Home Assistant, to any server.
        timeout = aiohttp.ClientTimeout(total=30)
        try:
            async with self._session.get(url, timeout=timeout, allow_redirects=False) as response:
                if response.status != 200:
                    raise HomeAssistantError("unavailable", f"HTTP {response.status}")
                # Read to the end: a streamed answer arrives in pieces, and one read returns only
                # what has arrived so far (a truncated file that plays as silence).
                body = bytearray()
                while len(body) <= MAX_FETCH:
                    piece = await response.content.read(MAX_FETCH + 1 - len(body))
                    if not piece:
                        break
                    body.extend(piece)
                body = bytes(body)
        except (aiohttp.ClientError, OSError, TimeoutError) as error:
            raise HomeAssistantError("unavailable", type(error).__name__) from None
        if len(body) > MAX_FETCH:
            raise HomeAssistantError("unavailable", "the answer is too large")
        return body
