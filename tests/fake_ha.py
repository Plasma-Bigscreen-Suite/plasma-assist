"""A fake Home Assistant: the WebSocket API of `websocket_api` and `assist_pipeline`, written from
Home Assistant's source (websocket_api/http.py, connection.py, messages.py, auth.py;
assist_pipeline/websocket_api.py, run.py, default_pipeline.py, pipeline.py), and the TTS proxy.

What it checks like Home Assistant does: the auth handshake, increasing message ids, the schema of
`assist_pipeline/run` (unknown keys refused, `input.sample_rate` required for audio stages),
binary frames addressed to a registered handler (handler id = index + 1), the empty frame that
ends the audio, `unsubscribe_events`; `input.no_vad`, which Home Assistant reads for runs that
start at `stt` too (the `AudioSettings` built for both audio stages) although its schema names it
only for `wake_word`: then the audio ends only with the end frame (`Behaviour.stt_no_vad` False
refuses it there, as a stricter schema would). What it simplifies: voice activity detection is "N bytes of
audio heard", speech to text returns a scripted text, the conversation agent a scripted answer
(`script` gives one per run, in order; the last one repeats).

A typed request: a run that starts at `intent` takes `input: {"text": ...}` and nothing else, has no
binary handler, and goes from `run-start` straight to `intent-start` (websocket_api.py and pipeline.py
of 2025.12.0 and 2026.12.0).

For cards: `get_states` (websocket_api/commands.py) answers `states`; `call_service` with
`return_response` answers `{"context", "response"}` as Home Assistant does for a service that
returns data, here `weather.get_forecasts` (weather/services.py: `{entity_id: {"forecast": [...]}}`
per target), and is refused as Home Assistant refuses it without `return_response`
(`service_validation_error`). `intent-end` names the `targets` in `response.data.success`, as
`IntentResponse.as_dict` does (helpers/intent.py).

Voice timers, as Home Assistant's Bigscreen integration adds them (ha-bigscreen-bridge `timers.py`):
with `timers`, `bigscreen_bridge/timers/subscribe` (optional `bridge_id`, which must be the
television's, else `not_found`) is answered with `null`, then a snapshot event, then one event per
change; without, it is an `unknown_command`, as for a Home Assistant without the integration. A
scripted turn with `timer` (`{"seconds", "name"}`) starts a timer, as `HassStartTimer` does, only
for a run whose `device_id` is the television's; otherwise the answer is Home Assistant's
`no_timer_support` sentence. The `started` event goes out before `intent-end`, as the timer
handler is called inside `start_timer`.

Run as a program for the integration tests: `python -m tests.fake_ha SCENARIO.json` prints
`PORT <n>` and serves until killed; it writes what it received to `<SCENARIO>.log.json` on
every change, and the audio of each run to `<SCENARIO>.log.json.audio-<run id>.raw`."""

import asyncio
import json
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web
from dbus_fast import Message, MessageType
from dbus_fast.aio import MessageBus

STAGES = ("wake_word", "stt", "intent", "tts")
RUN_KEYS = {
    "id",
    "type",
    "start_stage",
    "end_stage",
    "input",
    "pipeline",
    "conversation_id",
    "device_id",
    "timeout",
}
STT_INPUT = {"sample_rate", "wake_word_phrase"}
WAKE_INPUT = {
    "sample_rate",
    "timeout",
    "audio_seconds_to_buffer",
    "noise_suppression_level",
    "auto_gain_dbfs",
    "volume_multiplier",
    "no_vad",
}
TTS_BODY = b"ID3fake-mp3-answer"
# A longer answer, sent in pieces by the streaming endpoint.
STREAMED_BODY = b"ID3" + bytes(range(256)) * 64
STREAMED_PIECE = 1000
TIMERS = "bigscreen_bridge/timers/subscribe"
TELEVISION = "4f1d0c3a9b8e4d7f8a6b5c4d3e2f1a0b"
NOT_PLAYING = "No device is playing"
NO_TIMERS = "Sorry, timers are not supported on this device"


@dataclass
class Behaviour:
    token: str = "t" * 40
    pipelines: list[dict[str, Any]] = field(
        default_factory=lambda: [{"id": "01kitchen", "name": "Kitchen"}, {"id": "01default", "name": "Home"}]
    )
    preferred: str = "01default"
    # Speech: Home Assistant's VAD hears the end of speech after this much audio.
    vad_bytes: int = 32000
    transcript: str = "turn on the lights"
    answer: str = "Turned on the lights"
    deltas: list[str] = field(default_factory=list)
    action: bool = True
    continue_conversation: bool = False
    # With continue_conversation: only this many runs ask a question back (None: every run).
    ask_back_runs: int | None = None
    tts: bool = True
    # Failures.
    refuse: str | None = None  # error code of the result
    error: str | None = None  # error event code after run-start
    # Error event code once the answer is there (after intent-end), in place of its speech.
    late_error: str | None = None
    drop_after_bytes: int | None = None  # close the connection after this much audio
    hold: bool = False  # never answer after the audio: for cancellation
    # Home Assistant's own pipeline timeout: the cancelled run sends run-end, then the WebSocket
    # layer sends error{timeout} after it.
    timeout_after: bool = False
    wake_after_bytes: int = 16000  # wake_word stage: detect after this much audio
    ha_version: str = "2026.12.0"
    # Whether a run that starts at stt takes input.no_vad (push-to-talk) or is refused for it.
    stt_no_vad: bool = True
    # Entity ids the answer is about (intent-end's response.data.success).
    targets: list[str] = field(default_factory=list)
    # Keys `intent-end` has besides Home Assistant's own, at each of its levels.
    intent_extra: dict[str, Any] = field(default_factory=dict)
    # One turn per run, in order, each a dict of the fields above that change (transcript, answer,
    # action, continue_conversation, targets); the last one repeats.
    script: list[dict[str, Any]] = field(default_factory=list)
    # The conversation id the agent gives a new conversation (None: one per run).
    conversation: str | None = None
    # Error codes of a run that fails at speech to text, or at the agent.
    stt_error: str | None = None
    intent_error: str | None = None
    # Seconds before `run-start`: a Home Assistant that is slow to start a run.
    start_delay: float = 0.0
    # A request about what plays: this MPRIS call goes to the player with this bus name, if it plays.
    # Else the agent answers NOT_PLAYING: HassMediaPause and HassMediaNext match only a player that
    # plays (media_player/intent.py), which the bridge reports from its PlaybackStatus.
    media_player: str | None = None
    media_call: str = "Pause"
    # get_states.
    states: list[dict[str, Any]] = field(default_factory=list)
    # weather.get_forecasts: entity id -> hourly forecast.
    forecasts: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # Voice timers: whether the integration is there, the bridge id it knows the television by
    # (None: it is the only one), a refusal of the subscription, and the timer a turn starts.
    timers: bool = False
    bridge_id: str | None = None
    timers_refuse: str | None = None
    timer: dict[str, Any] | None = None


@dataclass
class Received:
    runs: list[dict[str, Any]] = field(default_factory=list)
    run_ids: list[int] = field(default_factory=list)  # the message id of each run, in order
    audio: dict[int, bytearray] = field(default_factory=dict)  # run id -> bytes
    ended: dict[int, int] = field(default_factory=dict)  # run id -> end frames
    unsubscribed: list[int] = field(default_factory=list)
    stray_frames: int = 0
    stray_ends: int = 0  # end frames among the stray frames (the run had already finished)
    tts_fetches: int = 0
    auths: int = 0
    # Commands other than runs: get_states, call_service.
    commands: list[dict[str, Any]] = field(default_factory=list)
    # bigscreen_bridge/timers/subscribe requests, and the television's timers by id.
    subscriptions: list[dict[str, Any]] = field(default_factory=list)
    timers: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Timer events sent, as (type, timer id).
    timer_events: list[list[str]] = field(default_factory=list)


class FakeHomeAssistant:
    def __init__(self, behaviour: Behaviour | None = None, log: Path | None = None) -> None:
        self.behaviour = behaviour or Behaviour()
        self.received = Received()
        self.connections: list[web.WebSocketResponse] = []
        self.links: list[_Connection] = []
        self._log = log
        self._runner: web.AppRunner | None = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/api/websocket", self._websocket)
        app.router.add_get("/api/tts_proxy/{name}", self._tts)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        for ws in list(self.connections):
            await ws.close()
        if self._runner:
            await self._runner.cleanup()

    async def drop(self) -> None:
        """Close every connection, as a restart of Home Assistant would."""
        for ws in list(self.connections):
            await ws.close()

    def _write_log(self) -> None:
        if self._log is None:
            return
        data = {
            "runs": [
                {**run, "id": run_id}
                for run, run_id in zip(self.received.runs, self.received.run_ids, strict=True)
            ],
            "audio": {str(key): len(value) for key, value in self.received.audio.items()},
            "ended": {str(key): value for key, value in self.received.ended.items()},
            "unsubscribed": self.received.unsubscribed,
            "stray_frames": self.received.stray_frames,
            "stray_ends": self.received.stray_ends,
            "tts_fetches": self.received.tts_fetches,
            "auths": self.received.auths,
            "commands": self.received.commands,
            "subscriptions": self.received.subscriptions,
            "timers": self.received.timers,
            "timer_events": self.received.timer_events,
        }
        for run, audio in self.received.audio.items():
            Path(f"{self._log}.audio-{run}.raw").write_bytes(audio)
        temporary = Path(f"{self._log}.tmp")
        temporary.write_text(json.dumps(data))
        temporary.replace(self._log)  # a reader never sees half a log

    async def timer_event(self, kind: str, timer: dict[str, Any]) -> None:
        """A change of one of the television's timers, to every subscription."""
        if kind in ("cancelled", "finished"):
            self.received.timers.pop(timer["id"], None)
            timer = {**timer, "seconds_left": 0, "active": False, "ends_at": None}
        else:
            self.received.timers[timer["id"]] = timer
        self.received.timer_events.append([kind, timer["id"]])
        self._write_log()
        for link in list(self.links):
            await link.timer_event({"type": kind, "device_id": TELEVISION, "timer": timer})

    async def snapshot(self) -> None:
        """Every timer again, as the integration sends after it reloads."""
        for link in list(self.links):
            await link.timer_event(self.timers_snapshot())

    def timers_snapshot(self) -> dict[str, Any]:
        return {"type": "timers", "device_id": TELEVISION, "timers": list(self.received.timers.values())}

    async def _tts(self, request: web.Request) -> web.StreamResponse:
        self.received.tts_fetches += 1
        self._write_log()
        name = request.match_info["name"]
        if name.startswith("streamed") and name.endswith(".mp3"):
            # Home Assistant's streaming text to speech: the answer arrives as it is spoken, in
            # pieces, with no length given beforehand.
            response = web.StreamResponse(headers={"Content-Type": "audio/mpeg"})
            await response.prepare(request)
            for start in range(0, len(STREAMED_BODY), STREAMED_PIECE):
                await response.write(STREAMED_BODY[start : start + STREAMED_PIECE])
                await asyncio.sleep(0.01)
            await response.write_eof()
            return response
        if not name.endswith(".mp3"):
            raise web.HTTPNotFound()
        return web.Response(body=TTS_BODY, content_type="audio/mpeg")

    async def _websocket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.connections.append(ws)
        try:
            await self._session(ws)
        finally:
            self.connections.remove(ws)
        return ws

    async def _session(self, ws: web.WebSocketResponse) -> None:
        behaviour = self.behaviour
        await ws.send_json({"type": "auth_required", "ha_version": behaviour.ha_version})
        message = await ws.receive()
        if message.type != WSMsgType.TEXT:
            return
        auth = json.loads(message.data)
        self.received.auths += 1
        self._write_log()
        if auth.get("type") != "auth" or auth.get("access_token") != behaviour.token:
            await ws.send_json({"type": "auth_invalid", "message": "Invalid access token or password"})
            await ws.close()
            return
        await ws.send_json({"type": "auth_ok", "ha_version": behaviour.ha_version})
        connection = _Connection(self, ws)
        self.links.append(connection)
        try:
            async for message in ws:
                if message.type == WSMsgType.BINARY:
                    if len(message.data) < 1:
                        break  # Home Assistant disconnects on an empty binary message
                    connection.binary(message.data[0], message.data[1:])
                elif message.type == WSMsgType.TEXT:
                    await connection.text(json.loads(message.data))
        finally:
            self.links.remove(connection)
        for task in connection.tasks.values():
            task.cancel()


class _Connection:
    def __init__(self, fake: FakeHomeAssistant, ws: web.WebSocketResponse) -> None:
        self.fake = fake
        self.ws = ws
        self.last_id = 0
        self.handlers: list[tuple[int, asyncio.Queue[bytes]] | None] = []
        self.tasks: dict[int, asyncio.Task[None]] = {}
        # The ids of this connection's timer subscriptions.
        self.timer_subscriptions: set[int] = set()

    async def timer_event(self, event: dict[str, Any]) -> None:
        for subscription in sorted(self.timer_subscriptions):
            await self.send({"id": subscription, "type": "event", "event": event})

    async def send(self, message: dict[str, Any]) -> None:
        if not self.ws.closed:
            await self.ws.send_json(message)

    async def event(self, run_id: int, kind: str, data: dict[str, Any] | None = None) -> None:
        await self.send(
            {
                "id": run_id,
                "type": "event",
                "event": {"type": kind, "data": data, "timestamp": "2026-12-05T00:00:00"},
            }
        )

    async def error(self, message_id: int, code: str, text: str) -> None:
        await self.send(
            {"id": message_id, "type": "result", "success": False, "error": {"code": code, "message": text}}
        )

    def binary(self, handler_id: int, payload: bytes) -> None:
        index = handler_id - 1
        entry = self.handlers[index] if 0 <= index < len(self.handlers) else None
        if entry is None:
            self.fake.received.stray_frames += 1  # Home Assistant logs and drops these
            self.fake.received.stray_ends += not payload
            self.fake._write_log()
            return
        run_id, queue = entry
        if payload:
            self.fake.received.audio.setdefault(run_id, bytearray()).extend(payload)
        else:
            self.fake.received.ended[run_id] = self.fake.received.ended.get(run_id, 0) + 1
        self.fake._write_log()
        queue.put_nowait(payload)

    async def text(self, message: dict[str, Any]) -> None:
        message_id = message.get("id")
        if type(message_id) is not int or message_id <= self.last_id:
            await self.error(message_id or 0, "id_reuse", "Identifier values have to increase.")
            return
        self.last_id = message_id
        kind = message.get("type")
        if kind == "assist_pipeline/pipeline/list":
            behaviour = self.fake.behaviour
            result = {"pipelines": behaviour.pipelines, "preferred_pipeline": behaviour.preferred}
            await self.send({"id": message_id, "type": "result", "success": True, "result": result})
        elif kind == TIMERS and self.fake.behaviour.timers:
            await self.subscribe_timers(message)
        elif kind == "unsubscribe_events":
            subscription = message.get("subscription")
            task = self.tasks.pop(subscription, None)
            self.fake.received.unsubscribed.append(subscription)
            self.fake._write_log()
            if subscription in self.timer_subscriptions:
                self.timer_subscriptions.discard(subscription)
                await self.send({"id": message_id, "type": "result", "success": True, "result": None})
                return
            if task is None:
                await self.error(message_id, "not_found", "Subscription not found.")
                return
            task.cancel()
            await self.send({"id": message_id, "type": "result", "success": True, "result": None})
        elif kind == "assist_pipeline/run":
            await self.run(message)
        elif kind in ("get_states", "call_service"):
            self.fake.received.commands.append({key: value for key, value in message.items() if key != "id"})
            self.fake._write_log()
            await self.data(message)
        else:
            await self.error(message_id, "unknown_command", "Unknown command.")

    async def subscribe_timers(self, message: dict[str, Any]) -> None:
        message_id = message["id"]
        behaviour = self.fake.behaviour
        self.fake.received.subscriptions.append({key: value for key, value in message.items() if key != "id"})
        self.fake._write_log()
        if set(message) - {"id", "type", "bridge_id"}:
            await self.error(message_id, "invalid_format", "extra keys not allowed")
            return
        bridge_id = message.get("bridge_id")
        if behaviour.timers_refuse or (bridge_id is not None and bridge_id != behaviour.bridge_id):
            code = behaviour.timers_refuse or "not_found"
            await self.error(message_id, code, "No single television matches")
            return
        self.timer_subscriptions.add(message_id)
        await self.send({"id": message_id, "type": "result", "success": True, "result": None})
        await self.send({"id": message_id, "type": "event", "event": self.fake.timers_snapshot()})

    async def start_timer(self, message: dict[str, Any], timer: dict[str, Any]) -> bool:
        """`HassStartTimer`: a timer for the device of the run, if it is the television."""
        if not self.fake.behaviour.timers or message.get("device_id") != TELEVISION:
            return False
        number = len(self.fake.received.timer_events) + 1
        seconds = timer["seconds"]
        state = {
            "id": f"01JTIMER{number:018d}",
            "name": timer.get("name"),
            "seconds_left": seconds,
            "total_seconds": seconds,
            "active": True,
            "ends_at": round(time.time() + seconds, 3),
            "language": "en",
        }
        await self.fake.timer_event("started", state)
        return True

    async def data(self, message: dict[str, Any]) -> None:
        message_id = message["id"]
        behaviour = self.fake.behaviour
        if message["type"] == "get_states":
            await self.send({"id": message_id, "type": "result", "success": True, "result": behaviour.states})
            return
        if (message.get("domain"), message.get("service")) != ("weather", "get_forecasts"):
            await self.error(message_id, "not_found", "Service not found.")
            return
        if not message.get("return_response"):
            await self.error(message_id, "service_validation_error", "The service requires responses")
            return
        entity = (message.get("target") or {}).get("entity_id")
        if entity not in behaviour.forecasts:
            await self.error(message_id, "home_assistant_error", "Weather entity does not support forecasts")
            return
        response = {entity: {"forecast": behaviour.forecasts[entity]}}
        result = {"context": {"id": "01ctx"}, "response": response}
        await self.send({"id": message_id, "type": "result", "success": True, "result": result})

    def turn(self) -> Behaviour:
        """The behaviour for the run just received: the scripted turn for it over the rest."""
        behaviour = self.fake.behaviour
        if not behaviour.script:
            return behaviour
        index = min(len(self.fake.received.runs), len(behaviour.script)) - 1
        return replace(behaviour, **behaviour.script[index])

    async def run(self, message: dict[str, Any]) -> None:
        message_id = message["id"]
        problem = self.check(message)
        if problem:
            await self.error(message_id, "invalid_format", problem)
            return
        behaviour = self.fake.behaviour
        pipeline = message.get("pipeline")
        if pipeline is not None and pipeline not in [item["id"] for item in behaviour.pipelines]:
            await self.error(message_id, "pipeline-not-found", f"Pipeline not found: id={pipeline}")
            return
        if behaviour.refuse:
            await self.error(message_id, behaviour.refuse, "refused")
            return
        self.fake.received.runs.append({key: value for key, value in message.items() if key != "id"})
        self.fake.received.run_ids.append(message_id)
        self.fake._write_log()
        queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.handlers.append((message_id, queue))
        handler_id = len(self.handlers)
        await self.send({"id": message_id, "type": "result", "success": True, "result": None})
        self.tasks[message_id] = asyncio.create_task(self.pipeline(message, handler_id, queue, self.turn()))

    def check(self, message: dict[str, Any]) -> str | None:
        if set(message) - RUN_KEYS:
            return f"extra keys not allowed: {sorted(set(message) - RUN_KEYS)}"
        if message.get("start_stage") not in STAGES or message.get("end_stage") not in STAGES:
            return "invalid stage"
        audio_input = message.get("input")
        if message["start_stage"] in ("wake_word", "stt"):
            allowed = WAKE_INPUT if message["start_stage"] == "wake_word" else STT_INPUT
            if message["start_stage"] == "stt" and self.fake.behaviour.stt_no_vad:
                allowed = STT_INPUT | {"no_vad"}
            if not isinstance(audio_input, dict) or type(audio_input.get("sample_rate")) is not int:
                return "required key not provided @ data['input']['sample_rate']"
            if set(audio_input) - allowed:
                return "extra keys not allowed in input"
        elif message["start_stage"] == "intent":
            # PipelineStage.INTENT: {Required("input"): {"text": str}}
            if not isinstance(audio_input, dict) or set(audio_input) != {"text"}:
                return "expected {'text': str} in input"
            if not isinstance(audio_input["text"], str):
                return "expected str @ data['input']['text']"
        conversation = message.get("conversation_id")
        if conversation is not None and not isinstance(conversation, str):
            return "conversation_id must be a string"
        device = message.get("device_id")
        if device is not None and not isinstance(device, str):
            return "device_id must be a string"
        return None

    async def pipeline(
        self, message: dict[str, Any], handler_id: int, queue: asyncio.Queue[bytes], behaviour: Behaviour
    ) -> None:
        run_id = message["id"]
        conversation = message.get("conversation_id") or behaviour.conversation or f"01conversation{run_id}"
        typed = message["start_stage"] == "intent"
        try:
            await asyncio.sleep(behaviour.start_delay)
            await self.event(
                run_id,
                "run-start",
                {
                    "pipeline": message.get("pipeline", behaviour.preferred),
                    "language": "en",
                    "conversation_id": conversation,
                    "runner_data": {
                        "stt_binary_handler_id": None if typed else handler_id,
                        "timeout": message.get("timeout", 300),
                    },
                    "tts_output": {
                        "token": "abcdefghijklmnopqrstuv.mp3",
                        "url": "/api/tts_proxy/abcdefghijklmnopqrstuv.mp3",
                        "mime_type": "audio/mpeg",
                        "stream_response": False,
                    },
                },
            )
            if behaviour.error:
                await self.event(run_id, "error", {"code": behaviour.error, "message": "scripted failure"})
                await self.event(run_id, "run-end", None)
                return
            heard = 0
            if message["start_stage"] == "wake_word":
                await self.event(run_id, "wake_word-start", {"entity_id": "wake_word.fake", "metadata": {}})
                while heard < behaviour.wake_after_bytes:
                    chunk = await queue.get()
                    if not chunk:
                        return
                    heard += len(chunk)
                output = {"wake_word_id": "okay_nabu", "wake_word_phrase": "Okay Nabu", "timestamp": 500}
                await self.event(run_id, "wake_word-end", {"wake_word_output": output})
                heard = 0
            if not typed:
                await self.event(run_id, "stt-start", {"engine": "stt.fake", "metadata": {}})
            ended = typed
            # Without VAD only the end frame ends the audio, however much of it comes.
            vad = not message["input"].get("no_vad", False)
            while not typed and (not vad or heard < behaviour.vad_bytes):
                chunk = await queue.get()
                if not chunk:
                    ended = True
                    break
                if heard == 0:
                    await self.event(run_id, "stt-vad-start", {"timestamp": 0})
                heard += len(chunk)
                if behaviour.drop_after_bytes is not None and heard >= behaviour.drop_after_bytes:
                    await self.ws.close()
                    return
            if not ended:
                await self.event(run_id, "stt-vad-end", {"timestamp": heard // 32})
            if behaviour.hold:
                await asyncio.Event().wait()
            if behaviour.timeout_after:
                await self.event(run_id, "run-end", None)
                await self.event(run_id, "error", {"code": "timeout", "message": "Timeout running pipeline"})
                return
            if behaviour.stt_error and not typed:
                await self.event(
                    run_id, "error", {"code": behaviour.stt_error, "message": "scripted failure"}
                )
                await self.event(run_id, "run-end", None)
                return
            if not typed:
                await self.event(run_id, "stt-end", {"stt_output": {"text": behaviour.transcript}})
            await self.event(
                run_id, "intent-start", {"engine": "conversation.home_assistant", "intent_input": ""}
            )
            if behaviour.intent_error:
                code = behaviour.intent_error
                await self.event(run_id, "error", {"code": code, "message": "scripted failure"})
                await self.event(run_id, "run-end", None)
                return
            if behaviour.deltas:
                await self.event(run_id, "intent-progress", {"chat_log_delta": {"role": "assistant"}})
                for delta in behaviour.deltas:
                    await self.event(run_id, "intent-progress", {"chat_log_delta": {"content": delta}})
            answer = behaviour.answer
            if behaviour.timer is not None and not await self.start_timer(message, behaviour.timer):
                answer = NO_TIMERS
            if behaviour.media_player and not await media(behaviour.media_player, behaviour.media_call):
                answer = NOT_PLAYING
            response = {
                "speech": {"plain": {"speech": answer, "extra_data": None}},
                "card": {},
                "language": "en",
                "response_type": "action_done" if behaviour.action else "query_answer",
                "data": {
                    "targets": [],
                    "success": [{"type": "entity", "name": name, "id": name} for name in behaviour.targets],
                    "failed": [],
                    **behaviour.intent_extra,
                },
            }
            output = {
                **behaviour.intent_extra,
                "response": response,
                "conversation_id": conversation,
                "continue_conversation": behaviour.continue_conversation
                and (
                    behaviour.ask_back_runs is None or len(self.fake.received.runs) <= behaviour.ask_back_runs
                ),
            }
            await self.event(
                run_id,
                "intent-end",
                {**behaviour.intent_extra, "processed_locally": True, "intent_output": output},
            )
            if behaviour.late_error:
                await self.event(
                    run_id, "error", {"code": behaviour.late_error, "message": "scripted failure"}
                )
                await self.event(run_id, "run-end", None)
                return
            if behaviour.tts and message["end_stage"] == "tts":
                await self.event(run_id, "tts-start", {"engine": "tts.fake", "tts_input": behaviour.answer})
                tts_output = {
                    "media_id": "media-source://tts/fake",
                    "token": "abcdefghijklmnopqrstuv.mp3",
                    "url": "/api/tts_proxy/abcdefghijklmnopqrstuv.mp3",
                    "mime_type": "audio/mpeg",
                }
                await self.event(run_id, "tts-end", {"tts_output": tts_output})
            await self.event(run_id, "run-end", None)
        finally:
            self.handlers[handler_id - 1] = None
            self.tasks.pop(run_id, None)


async def media(name: str, member: str) -> bool:  # pragma: no cover - only in the program below
    """What the bridge does for a media action: whether the player played, and was called."""
    bus = await MessageBus().connect()

    async def call(interface: str, member: str, signature: str = "", body: list[Any] | None = None) -> Any:
        path = "/org/mpris/MediaPlayer2"
        reply = await bus.call(Message(name, path, interface, member, signature=signature, body=body or []))
        assert reply.message_type == MessageType.METHOD_RETURN, reply.body
        return reply.body

    try:
        player = "org.mpris.MediaPlayer2.Player"
        properties = "org.freedesktop.DBus.Properties"
        (status,) = await call(properties, "Get", "ss", [player, "PlaybackStatus"])
        if status.value != "Playing":
            return False
        await call(player, member)
        return True
    finally:
        bus.disconnect()


async def main(path: str) -> None:  # pragma: no cover - the integration tests run it as a program
    scenario = Path(path)
    fake = FakeHomeAssistant(Behaviour(**json.loads(scenario.read_text())), Path(f"{path}.log.json"))
    await fake.start()
    print(f"PORT {fake.port}", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(main(sys.argv[1]))
