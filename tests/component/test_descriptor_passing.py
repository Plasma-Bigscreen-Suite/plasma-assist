"""A socket handed over in a D-Bus call: what Couchloom Cast's `Open` stands on.

Checked twice with dbus-fast on both sides: straight over the bus, and through xdg-dbus-proxy started
with the filter Flatpak gives it for `--talk-name=org.bigscreen.Assist`, which is how a call from the
Couchloom Cast sandbox travels. The second needs the program (Linux only); CI has it."""

import asyncio
import os
import shutil
import socket

import pytest
from dbus_fast import Message, MessageType
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, method

NAME = "org.bigscreen.Assist"
PATH = "/org/bigscreen/Assist"
PROXY = shutil.which("xdg-dbus-proxy")
# D-Bus signatures: dbus-fast reads them from the annotations.
TEXT, STREAM = "s", "h"


class Greeter(ServiceInterface):
    def __init__(self) -> None:
        super().__init__("org.bigscreen.Assist.Check")

    @method()
    def Greet(self, name: TEXT, stream: STREAM) -> TEXT:
        with socket.socket(fileno=stream) as end:
            end.sendall(b"hello " + name.encode())
        return "sent"


@pytest.fixture
async def greeter():
    bus = await MessageBus(negotiate_unix_fd=True).connect()
    bus.export(PATH, Greeter())
    await bus.request_name(NAME)
    yield bus
    bus.disconnect()
    await bus.wait_for_disconnect()


async def greet(address: str) -> bytes:
    bus = await MessageBus(bus_address=address, negotiate_unix_fd=True).connect()
    ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        reply = await asyncio.wait_for(
            bus.call(
                Message(
                    destination=NAME,
                    path=PATH,
                    interface="org.bigscreen.Assist.Check",
                    member="Greet",
                    signature="sh",
                    body=["phone", 0],
                    unix_fds=[theirs.fileno()],
                )
            ),
            5,
        )
        theirs.close()
        assert reply.message_type == MessageType.METHOD_RETURN, reply.body
        assert reply.body == ["sent"]
        ours.setblocking(False)
        loop = asyncio.get_running_loop()
        heard = b""
        while piece := await asyncio.wait_for(loop.sock_recv(ours, 64), 5):
            heard += piece
        return heard
    finally:
        ours.close()
        theirs.close()
        bus.disconnect()


async def test_a_socket_passes_over_the_bus(greeter):
    assert await greet(os.environ["DBUS_SESSION_BUS_ADDRESS"]) == b"hello phone"


@pytest.mark.skipif(PROXY is None and "CI" not in os.environ, reason="xdg-dbus-proxy is not installed")
async def test_a_socket_passes_through_the_proxy_of_a_flatpak(greeter, tmp_path):
    assert PROXY is not None, "CI installs xdg-dbus-proxy"
    ours, theirs = os.pipe()
    path = tmp_path / "bus"
    proxy = await asyncio.create_subprocess_exec(
        PROXY, f"--fd={theirs}", os.environ["DBUS_SESSION_BUS_ADDRESS"], str(path),
        "--filter", f"--talk={NAME}", pass_fds=[theirs],
    )  # fmt: skip
    os.close(theirs)
    try:
        # The proxy writes one byte when it listens.
        assert await asyncio.wait_for(asyncio.to_thread(os.read, ours, 1), 5) == b"x"
        assert await greet(f"unix:path={path}") == b"hello phone"
    finally:
        os.close(ours)  # the proxy ends when its descriptor closes
        await asyncio.wait_for(proxy.wait(), 5)
