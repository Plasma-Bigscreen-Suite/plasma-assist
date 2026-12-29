"""The stream of a turn from Couchloom Cast on a real socket pair, and its D-Bus object."""

import asyncio
import errno
import json
import os
import socket

import pytest
from dbus_next.aio import MessageBus

from plasma_assist.adapters import input_stream
from plasma_assist.adapters.dbus_api import (
    CALLER,
    CAST,
    INPUT,
    AssistObject,
    InputObject,
    owner,
    serve,
)
from plasma_assist.adapters.input_stream import StreamInput, open_stream
from plasma_assist.core import remote
from tests.fake_cast import CastStream, FakeCast
from tests.helpers import until
from tests.input_fixtures import load


class Heard:
    def __init__(self) -> None:
        self.audio: list[bytes] = []
        self.control: list[str] = []
        self.stops: list[str] = []


async def pair(start: bool = True) -> tuple[StreamInput, CastStream, Heard]:
    ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    stream, heard = StreamInput(theirs.detach()), Heard()
    stream.on_control = heard.control.append
    if start:
        await stream.start(heard.audio.append, heard.stops.append)
    return stream, CastStream(ours), heard


async def test_audio_and_control_in_events_out():
    stream, cast, heard = await pair()
    assert stream.running
    sent = await cast.audio(6400)
    await cast.message({"type": "end"})
    await until(lambda: heard.control == ["end"])
    assert b"".join(heard.audio) == sent
    stream.send({"type": "state", "state": "processing"})
    assert await cast.read() == {"type": "state", "state": "processing"}
    cast.close()
    await until(lambda: heard.stops == ["closed"])
    assert not stream.running
    stream.send({"type": "state", "state": "responding"})  # nobody is there: dropped
    stream.finish()


async def test_the_last_event_arrives_although_audio_is_still_coming():
    stream, cast, heard = await pair()
    stream.send({"type": "cancelled", "reason": "tv"})
    stream.finish()
    stream.finish()
    await cast.audio(3200)
    assert await cast.rest() == [{"type": "cancelled", "reason": "tv"}]
    cast.close()
    await asyncio.sleep(0.05)
    assert heard.audio == [] and heard.stops == []


async def test_a_caller_that_closed_its_end_already():
    stream, cast, heard = await pair()
    cast.close()  # not noticed here yet
    stream.send({"type": "cancelled", "reason": "caller"})
    stream.finish()
    await until(lambda: stream._socket.fileno() == -1)
    assert heard.stops == []


async def test_a_socket_that_cannot_be_shut_down_any_more_is_closed(monkeypatch):
    """As macOS answers for a caller that is gone (ENOTCONN), whenever that is noticed."""
    stream, cast, heard = await pair()

    def gone() -> None:
        raise OSError(errno.ENOTCONN, "Socket is not connected")

    monkeypatch.setattr(stream._transport, "write_eof", gone)
    stream.finish()
    assert await cast.rest() == []
    cast.close()
    assert heard.stops == []


async def test_a_caller_that_does_not_close_is_closed_after_a_while(monkeypatch):
    monkeypatch.setattr(input_stream, "LINGER", 0.05)
    stream, cast, _ = await pair()
    stream.finish()
    assert await cast.rest() == []
    await asyncio.sleep(0.15)
    with pytest.raises(OSError):
        await cast.audio(3200)
    cast.close()


@pytest.mark.parametrize("data", [b"\x07\x00\x00", remote.encode_event({"type": "stop"})])
async def test_what_is_no_frame_of_the_protocol(data):
    _, cast, heard = await pair()
    await cast.send(data)
    await until(lambda: heard.stops == ["malformed"])
    cast.close()


async def test_events_sent_before_the_start_and_a_stop_before_it():
    stream, cast, heard = await pair(start=False)
    stream.send({"type": "cancelled", "reason": "caller"})
    stream.finish()
    await stream.start(heard.audio.append, heard.stops.append)
    assert await cast.rest() == [{"type": "cancelled", "reason": "caller"}]
    cast.close()
    stream, cast, heard = await pair(start=False)
    await stream.stop()
    await stream.start(heard.audio.append, heard.stops.append)
    assert not stream.running
    assert await cast.rest() == []
    cast.close()


async def test_a_stop_closes_at_once():
    stream, cast, heard = await pair()
    await stream.stop()
    assert await cast.rest() == []
    assert heard.stops == []
    cast.close()


async def test_a_caller_that_reads_nothing_is_dropped(monkeypatch):
    monkeypatch.setattr(input_stream, "MAX_UNREAD", 1000)
    stream, cast, heard = await pair()
    for _ in range(1000):
        stream.send({"type": "response", "text": "a" * 4000, "final": False})
        if not stream.running:
            break
        await asyncio.sleep(0)
    await until(lambda: heard.stops == ["closed"])
    cast.close()


async def never(*_):
    raise AssertionError("not asked")


async def test_a_descriptor_that_is_no_local_stream():
    reading, writing = os.pipe()
    request = load("open-text")
    reply = json.loads(await open_stream(never, json.dumps(request), writing, never))
    assert (reply["id"], reply["error"]["code"]) == (request["id"], "invalid_request")
    assert os.read(reading, 1) == b""  # closed
    os.close(reading)
    end = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    reply = json.loads(await open_stream(never, "{}", end.detach(), never))
    assert (reply["id"], reply["error"]["code"]) == ("", "invalid_request")


@pytest.fixture
async def assist():
    bus = await MessageBus(negotiate_unix_fd=True).connect()
    source = InputObject()
    published = AssistObject("1", never)
    await serve(bus, published, None, lambda name: None, source)
    yield bus, source, published
    bus.disconnect()
    await bus.wait_for_disconnect()


@pytest.fixture
async def cast():
    fake = await FakeCast().connect()
    yield fake
    fake.close()


async def test_open_over_the_bus(assist, cast):
    bus, source, _ = assist
    reply, stream = await cast.open({"id": "a"})
    assert reply["error"]["code"] == "not_ready"
    assert await stream.read() is None
    callers = []

    async def answer(request: str, descriptor: int) -> str:
        callers.append(CALLER.get())
        with socket.socket(fileno=descriptor) as end:
            end.sendall(remote.encode_event({"type": "end"}))
        return json.dumps({"echo": json.loads(request)})

    source.open = answer
    reply, stream = await cast.open({"id": "b"})
    assert reply == {"echo": {"id": "b"}}
    assert await stream.rest() == [{"type": "end"}]
    assert callers == [cast.bus.unique_name] == [await owner(bus, CAST)]
    assert await owner(bus, "org.bigscreen.Nobody") is None


async def test_descriptors_of_nobody_are_closed(assist, cast):
    _, source, _ = assist
    source.open = never
    for member, signature, body, count, error in (
        ("Open", "sh", ["{}", 0], 2, "InvalidArgs"),
        ("Open", "sh", ["{}", 1], 1, "InvalidArgs"),
        ("Open", "sh", ["{}", 0], 0, "InvalidArgs"),
        ("Open", "s", ["{}"], 1, "UnknownMethod"),
        ("Close", "sh", ["{}", 0], 1, "UnknownMethod"),
    ):
        reading, writing = os.pipe()
        try:
            reply = await cast.call(member, signature, body, [writing] * count, INPUT)
            assert error in reply.error_name
        finally:
            os.close(writing)
        os.set_blocking(reading, False)
        assert os.read(reading, 1) == b""  # nobody holds the other end any more
        os.close(reading)


async def test_the_origin_property(assist, cast):
    _, _, published = assist
    published.origin("Pixel 8")
    published.origin("Pixel 8")
    published.origin("")
    await until(lambda: len([m for m, _ in cast.heard if m == "PropertiesChanged"]) == 2)
    assert [b for m, b in cast.heard if m == "PropertiesChanged"] == [{"Origin": "Pixel 8"}, {"Origin": ""}]
    proxy = cast.bus.get_proxy_object(
        "org.bigscreen.Assist",
        "/org/bigscreen/Assist",
        await cast.bus.introspect("org.bigscreen.Assist", "/org/bigscreen/Assist"),
    )
    assert await proxy.get_interface("org.bigscreen.Assist").get_origin() == ""
