"""The stream of a turn from Couchloom Cast: the socket passed in `org.bigscreen.Assist.Input.Open`.

Frames in, events out (core/remote.py has the codec). The port is ports.py `CallerStream`. The socket
is private to the two ends; nothing here opens, names or listens on one.

The end of a turn: after the last event this end is shut down for writing, what the caller still sends
is read and dropped, and the socket closes when the caller closes its end, or after LINGER. Closing
at once with audio unread would reset the connection, and the caller could lose the last event."""

import asyncio
import logging
import os
import socket
from collections.abc import Awaitable, Callable
from typing import Any

from ..core import protocol, remote
from ..core.protocol import Refusal

log = logging.getLogger(__name__)

LINGER = 1.0
# A caller that does not read its events: dropped once this much waits for it.
MAX_UNREAD = 256 * 1024


Trusted = Callable[[], Awaitable[bool]]


async def open_stream(
    service: Callable[[str, "StreamInput", Trusted], Awaitable[str]],
    request: str,
    descriptor: int,
    trusted: Trusted,
) -> str:
    """The reply to `Open`: the service's, once `descriptor` is a stream."""
    try:
        stream = StreamInput(descriptor)
    except ValueError as error:
        try:
            request_id = remote.parse(request).id
        except Refusal as refusal:
            request_id = refusal.request_id
        return protocol.error(request_id, "invalid_request", str(error))
    return await service(request, stream, trusted)


class StreamInput(asyncio.Protocol):
    def __init__(self, descriptor: int) -> None:
        """Takes `descriptor` over. ValueError, with it closed, when it is not a stream socket of the
        local machine."""
        try:
            self._socket = socket.socket(fileno=descriptor)
        except OSError:
            os.close(descriptor)
            raise ValueError("the stream is not a socket") from None
        if self._socket.family != socket.AF_UNIX or self._socket.type != socket.SOCK_STREAM:
            self._socket.close()
            raise ValueError("the stream is not a local stream socket")
        self.on_control: Callable[[str], None] = lambda kind: None
        self._on_audio: Callable[[bytes], None] = lambda pcm: None
        self._on_stop: Callable[[str], None] = lambda reason: None
        self._decoder = remote.Decoder()
        self._transport: asyncio.Transport | None = None
        # Events sent before `start`.
        self._early: list[bytes] = []
        self._finished = False
        self._stopped = False
        self._linger: asyncio.TimerHandle | None = None

    @property
    def running(self) -> bool:
        return self._transport is not None and not self._finished

    async def start(self, on_audio: Callable[[bytes], None], on_stop: Callable[[str], None]) -> None:
        self._on_audio, self._on_stop = on_audio, on_stop
        if not self._stopped:
            await asyncio.get_running_loop().create_unix_connection(lambda: self, sock=self._socket)

    async def stop(self) -> None:
        """Close this end now."""
        self._finished = self._stopped = True
        if self._transport is not None:
            self._transport.close()
        else:
            self._socket.close()

    def send(self, event: dict[str, Any]) -> None:
        if self._finished:
            return
        frame = remote.encode_event(event)
        if self._transport is None:
            self._early.append(frame)
        elif self._transport.get_write_buffer_size() > MAX_UNREAD:
            log.info("the caller of a turn does not read its events; its stream is closed")
            self._transport.abort()
        else:
            self._transport.write(frame)

    def finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        if self._transport is not None:
            self._end(self._transport)

    def _end(self, transport: asyncio.Transport) -> None:
        if not transport.is_closing():
            try:
                transport.write_eof()
            except OSError:  # the caller closed its end already: nobody reads the last event
                transport.close()
                return
            self._linger = asyncio.get_running_loop().call_later(LINGER, transport.close)

    # asyncio.Protocol.

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        assert isinstance(transport, asyncio.Transport)
        self._transport = transport
        for frame in self._early:
            transport.write(frame)
        self._early.clear()
        if self._finished:
            self._end(transport)

    def data_received(self, data: bytes) -> None:
        if self._finished:
            return
        try:
            for frame in self._decoder.feed(data):
                if isinstance(frame, bytes):
                    self._on_audio(frame)
                else:
                    self.on_control(remote.control(frame))
        except remote.FrameError as error:
            log.info("the caller of a turn sent no frame: %s", error)
            self._on_stop("malformed")

    def connection_lost(self, error: Exception | None) -> None:
        if self._linger is not None:
            self._linger.cancel()
        if not self._finished:
            self._finished = True
            self._on_stop("closed")
