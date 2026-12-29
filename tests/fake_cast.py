"""A fake Couchloom Cast: a connection that owns org.bigscreen.Cast, hands turns over with
`org.bigscreen.Assist.Input.Open`, and records everything Assist publishes meanwhile."""

import asyncio
import contextlib
import json
import socket
import uuid
from typing import Any

from dbus_next import Message, MessageType
from dbus_next.aio import MessageBus

from plasma_assist.core import remote

NAME = "org.bigscreen.Assist"
PATH = "/org/bigscreen/Assist"
CAST = "org.bigscreen.Cast"


class CastStream:
    """The caller's end of one turn's stream."""

    def __init__(self, end: socket.socket) -> None:
        end.setblocking(False)
        self._end = end
        self._decoder = remote.Decoder()
        self._frames: list[Any] = []
        self.closed = False

    async def send(self, data: bytes) -> None:
        await asyncio.get_running_loop().sock_sendall(self._end, data)

    async def audio(self, size: int) -> bytes:
        """`size` bytes of audio, in frames of at most MAX_AUDIO; what was sent."""
        pcm = (b"\x00\x10\x00\xf0" * (size // 4 + 1))[:size]
        for at in range(0, size, remote.MAX_AUDIO):
            await self.send(remote.encode(remote.AUDIO_FRAME, pcm[at : at + remote.MAX_AUDIO]))
        return pcm

    async def message(self, value: dict[str, Any]) -> None:
        await self.send(remote.encode_event(value))

    async def read(self, limit: float = 10) -> dict[str, Any] | None:
        """The next event, or None when Assist closed its end."""
        while not self._frames:
            data = await asyncio.wait_for(asyncio.get_running_loop().sock_recv(self._end, 65536), limit)
            if not data:
                self.closed = True
                return None
            self._frames.extend(self._decoder.feed(data))
        return self._frames.pop(0)

    async def rest(self, limit: float = 10) -> list[dict[str, Any]]:
        """Every event up to the close."""
        events = []
        while (event := await self.read(limit)) is not None:
            events.append(event)
        return events

    def close(self) -> None:
        self._end.close()


class FakeCast:
    def __init__(self) -> None:
        self.bus: MessageBus | None = None
        self.streams: list[CastStream] = []
        # Signals of Assist: (member, body), PropertiesChanged as (member, {name: value}).
        self.heard: list[tuple[str, Any]] = []

    async def connect(self, *, own: bool = True) -> "FakeCast":
        self.bus = await MessageBus(negotiate_unix_fd=True).connect()
        self.bus.add_message_handler(self._signal)
        await self._bus_call("AddMatch", "s", [f"type='signal',path='{PATH}'"])
        if own:
            await self.bus.request_name(CAST)
        return self

    async def _bus_call(self, member: str, signature: str, body: list[Any]) -> Message:
        name = "org.freedesktop.DBus"
        path = "/org/freedesktop/DBus"
        return await self.bus.call(
            Message(
                destination=name, path=path, interface=name, member=member, signature=signature, body=body
            )
        )

    def _signal(self, message: Message) -> None:
        if message.message_type != MessageType.SIGNAL or message.path != PATH:
            return
        body: Any = message.body
        if message.member == "PropertiesChanged":
            body = {name: value.value for name, value in message.body[1].items()}
        self.heard.append((message.member, body))

    def close(self) -> None:
        for stream in self.streams:
            stream.close()
        self.bus.disconnect()

    async def call(self, member: str, signature: str, body: list[Any], fds: list[int], interface: str):
        return await asyncio.wait_for(
            self.bus.call(
                Message(
                    destination=NAME, path=PATH, interface=interface, member=member,
                    signature=signature, body=body, unix_fds=fds,
                )
            ),
            10,
        )  # fmt: skip

    async def open(self, request: dict[str, Any]) -> tuple[dict[str, Any], CastStream]:
        """The reply, and this end of the stream."""
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        with theirs:
            reply = await self.call(
                "Open", "sh", [json.dumps(request), 0], [theirs.fileno()], f"{NAME}.Input"
            )
        assert reply.message_type == MessageType.METHOD_RETURN, reply.body
        stream = CastStream(ours)
        self.streams.append(stream)
        return json.loads(reply.body[0]), stream

    async def execute(self, command: str, **arguments: Any) -> dict[str, Any]:
        request = {"id": uuid.uuid4().hex, "command": command, **arguments}
        reply = await self.call("Execute", "s", [json.dumps(request)], [], NAME)
        return json.loads(reply.body[0])

    async def state(self) -> dict[str, Any]:
        return (await self.execute("get_state"))["result"]

    async def until(self, condition, *, what: str, limit: float = 15.0) -> dict[str, Any]:
        state: dict[str, Any] = {}
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(limit):
                while not condition(state := await self.state()):
                    await asyncio.sleep(0.05)
                return state
        raise AssertionError(f"timed out waiting for {what}; last state {state}")
