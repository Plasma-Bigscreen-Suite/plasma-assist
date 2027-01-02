"""`plasma-assist`, the command line, and `plasma-assist-voice`, the service. Wiring only.

Exit codes of `plasma-assist`: 0 done, 1 the assistant (or Home Assistant) refused, 2 usage,
3 the assistant is not running. `plasma-assist-voice` exits with 78 when the credentials file can
be read by other users.
"""

import argparse
import asyncio
import contextlib
import getpass
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .adapters import client, files, recognisers
from .core import credentials, urls
from .core.protocol import Refusal

log = logging.getLogger("plasma_assist")

OK, REFUSED, USAGE, UNREACHABLE = 0, 1, 2, 3
CONFIG_ERROR = 78  # EX_CONFIG
CAPTIONS_LOCK = Path(__file__).parent / "requirements" / "partials.txt"


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="plasma-assist", description="Talk to Home Assistant from the TV.")
    commands = top.add_subparsers(dest="command", required=True, metavar="COMMAND")
    commands.add_parser("activate", help="start listening")
    commands.add_parser("cancel", help="stop listening or speaking")
    commands.add_parser("toggle", help="start listening when idle, else stop (as a press of the button)")
    commands.add_parser("back", help="close the card, else take the assistant off the screen (as Back)")
    commands.add_parser("expand", help="open the answer's card on Glance")
    commands.add_parser("state", help="print the state as JSON")
    commands.add_parser("mute", help="close the microphone")
    commands.add_parser("unmute", help="open the microphone again")
    wake = commands.add_parser("wake-word", help="listen for the wake word, or stop")
    wake.add_argument("switch", choices=["on", "off"])
    wake.add_argument("--mode", choices=["local", "home_assistant"])
    commands.add_parser("settings", help="open the settings window on the television")
    setup = commands.add_parser("setup", help="enter the Home Assistant address and access token")
    setup.add_argument("--url", help="for example https://homeassistant.local:8123")
    setup.add_argument("--captions", action="store_true", help="also install live captions")
    link = commands.add_parser("open-url", help="carry out a plasma-assist:// link")
    link.add_argument("url")
    commands.add_parser("version", help="print the version")
    commands.add_parser("update", help="install a newer release when there is one (the timer runs it)")
    return top


def request_for(arguments: argparse.Namespace) -> dict[str, Any]:
    command = arguments.command
    if command in ("activate", "toggle"):
        return {"command": command, "source": "cli"}
    if command == "state":
        return {"command": "get_state"}
    if command in ("mute", "unmute"):
        return {"command": "set_muted", "muted": command == "mute"}
    if command == "wake-word":
        request: dict[str, Any] = {"command": "set_wake_word", "enabled": arguments.switch == "on"}
        if arguments.mode:
            request["mode"] = arguments.mode
        return request
    if command == "open-url":
        return urls.request(arguments.url)
    return {"command": command}


def send(request: dict[str, Any], *, pretty: bool = False) -> int:
    try:
        reply = asyncio.run(client.call({"id": uuid.uuid4().hex, **request}))
    except client.Unreachable as error:
        print(f"plasma-assist: {error}", file=sys.stderr)
        return UNREACHABLE
    if not reply.get("ok"):
        problem = reply.get("error") or {}
        print(f"{problem.get('code', 'internal')}: {problem.get('message', '')}", file=sys.stderr)
        return REFUSED
    print(json.dumps(reply.get("result"), indent=2 if pretty else None, sort_keys=pretty))
    return OK


def main(argv: list[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    if arguments.command == "version":
        print(__version__)
        return OK
    if arguments.command == "setup":
        return setup(arguments.url, arguments.captions, sys.stdin)
    if arguments.command == "update":
        return update()
    if arguments.command == "settings":
        return open_settings()
    try:
        request = request_for(arguments)
    except Refusal as refusal:
        print(f"plasma-assist: {refusal.message}", file=sys.stderr)
        return USAGE
    return send(request, pretty=arguments.command == "state")


def open_settings() -> int:
    try:
        asyncio.run(client.open_settings())
    except client.Refused as refused:
        print(f"plasma-assist: {refused}", file=sys.stderr)
        return REFUSED
    except client.Unreachable as error:
        print(f"plasma-assist: {error}", file=sys.stderr)
        return UNREACHABLE
    return OK


# Update.


def ask(request: dict[str, Any]) -> dict[str, Any] | None:
    """The service's reply, or None when it is not running."""
    try:
        return asyncio.run(client.call({"id": uuid.uuid4().hex, **request}))
    except client.Unreachable:
        return None


def update() -> int:
    from . import update as updater
    from .adapters import github

    try:
        updater.run(
            installed=__version__,
            latest=lambda: github.latest(updater.LATEST),
            fetch=github.fetch,
            runner=lambda argv, **options: subprocess.run(argv, check=False, **options),
            call=ask,
            data=files.data_dir(),
            sleep=time.sleep,
            say=print,
        )
    except updater.UpdateError as error:
        print(f"plasma-assist update: {error}", file=sys.stderr)
        return REFUSED
    return OK


# Setup.


def read_token(stdin: TextIO) -> str:
    """From a prompt that does not echo on a terminal, else the first line of standard input. Never
    from the command line, where other users and the shell history would see it."""
    if stdin.isatty():
        return getpass.getpass("Long-lived access token (input is hidden): ")
    return stdin.readline()


def setup(url: str | None, captions: bool, stdin: TextIO) -> int:
    from .adapters.homeassistant import Client, HomeAssistantError

    if url is None:
        print("Home Assistant address (for example https://homeassistant.local:8123): ", end="", flush=True)
        url = stdin.readline().strip()
    try:
        target = credentials.target(url)
        token = credentials.token(read_token(stdin))
    except credentials.Invalid as error:
        print(f"plasma-assist: {error}", file=sys.stderr)
        return REFUSED
    if target.plain:
        print(f"Warning: {credentials.PLAIN_WARNING}", file=sys.stderr)
    try:
        version = asyncio.run(Client(lambda: None).check(target, token))
    except HomeAssistantError as error:
        print(f"plasma-assist: Home Assistant: {error.code}: {error.message}", file=sys.stderr)
        return REFUSED
    files.CredentialsFile().save(target.base, token)
    print(f"Connected to Home Assistant {version or ''} and saved the access token.".replace("  ", " "))
    with contextlib.suppress(client.Unreachable):
        # The running service reads the new file within a few seconds; this checks it is there.
        asyncio.run(client.call({"id": uuid.uuid4().hex, "command": "get_state"}))
    if captions:
        return install_captions()
    return OK


def install_captions() -> int:
    """The `partials` extra in this program's own environment, and the model it needs."""
    files.ExtrasFile().add("partials")
    installed = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet",
         "--require-hashes", "--only-binary", ":all:", "-r", str(CAPTIONS_LOCK)],
        check=False,
    )  # fmt: skip
    if installed.returncode != 0:
        print("plasma-assist: the caption engine could not be installed", file=sys.stderr)
        return REFUSED
    model = recognisers.CAPTIONS
    print(f"Downloading {model.name} ({model.size // 1_000_000} MB, {model.licence})")

    def progress(done: int, total: int) -> None:
        print(f"\r{done * 100 // max(total, 1):3d}%", end="", flush=True)

    try:
        recognisers.download(model, files.data_dir() / "models", progress=progress)
    except (OSError, recognisers.DownloadError) as error:
        print(f"\nplasma-assist: the caption model could not be downloaded: {error}", file=sys.stderr)
        return REFUSED
    print("\nLive captions are installed; they start with the next restart of the assistant.")
    return OK


# The service.


def program(name: str, variable: str) -> str:
    """$variable (set by the systemd unit), else the program `name` installed beside this release's
    environment, else the one on PATH."""
    named = os.environ.get(variable)
    if named:
        return named
    beside = Path(sys.prefix).parent / "bin" / name
    if beside.is_file():
        return str(beside)
    return shutil.which(name) or name


def overlay_program() -> str:
    return program("plasma-assist-overlay", "PLASMA_ASSIST_OVERLAY")


def settings_program() -> str:
    return program("plasma-assist-settings", "PLASMA_ASSIST_SETTINGS")


async def run_service() -> int:
    from functools import partial

    from dbus_fast.aio import MessageBus

    from .adapters import bridge, pipewire
    from .adapters.cards import HomeAssistantCards
    from .adapters.dbus_api import (
        CALLER,
        CAST,
        AlreadyRunning,
        AssistObject,
        InputObject,
        LocalObject,
        owner,
        serve,
    )
    from .adapters.glance import GlanceClient
    from .adapters.homeassistant import Client
    from .adapters.input_stream import open_stream
    from .adapters.interruptions import Interruptions
    from .adapters.lock import ScreenSaverLock
    from .adapters.logind import watch_wake
    from .adapters.mpris import MediaPlayers
    from .adapters.overlay import OverlayProcess
    from .adapters.systemd import UpdateUnit
    from .adapters.window import SettingsProcess
    from .local import Local
    from .service import Service

    store = files.SettingsFile()
    keys = files.CredentialsFile()
    settings = store.load()
    # Descriptors: Couchloom Cast hands over a phone's audio as a socket.
    bus = await MessageBus(negotiate_unix_fd=True).connect()
    holder: list[Service] = []

    async def execute(request: str) -> str:
        return await holder[0].execute(request, CALLER.get())

    def gone(name: str) -> None:
        if holder:
            holder[0].caller_gone(name)

    assist = AssistObject(__version__, execute)
    local = LocalObject()
    source = InputObject()
    try:
        # The name first: it is the single-instance lock, and the bridge looks for it.
        await serve(bus, assist, local, gone, source)
    except AlreadyRunning as error:
        log.error("%s", error)
        bus.disconnect()
        return REFUSED
    ha = Client(
        keys.load,
        stamp=keys.stamp,
        on_change=lambda: holder[0].on_home_assistant_changed(),
        bridge_id=partial(bridge.device_id, bus),
        on_timer=lambda event: holder[0].timer_event(event),
    )
    models = files.data_dir() / "models"
    service = Service(
        store=store,
        ha=ha,
        capture=pipewire.Capture(settings.microphone),
        player=pipewire.Player(),
        ducker=pipewire.Ducker(),
        media=MediaPlayers(bus),
        sound=Interruptions(bus),
        lock=ScreenSaverLock(bus),
        overlay=OverlayProcess(overlay_program()),
        publisher=assist,
        window=SettingsProcess(settings_program(), on_raise=local.Raise),
        updates=UpdateUnit(bus, files.data_dir()),
        glance=GlanceClient(bus),
        cards=HomeAssistantCards(ha),
        wake_word=recognisers.wake_word,
        partials=lambda: recognisers.captions(models / recognisers.CAPTIONS.name),
        microphone_present=pipewire.microphone_present,
        version=__version__,
    )
    holder.append(service)
    local.local = Local(
        service,
        ha,
        keys,
        check=lambda target, token: Client(lambda: None).check(target, token),
        microphones=pipewire.sources,
    )

    async def open_input(request: str, descriptor: int) -> str:
        caller = CALLER.get()

        async def trusted() -> bool:
            return caller is not None and caller == await owner(bus, CAST)

        return await open_stream(service.remote.open, request, descriptor, trusted)

    source.open = open_input
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stopping.set)
    connection = asyncio.create_task(ha.serve())
    await service.start()
    await watch_wake(service.resumed)
    log.info("plasma-assist %s is running", __version__)
    await stopping.wait()
    log.info("stopping")
    await service.stop()
    connection.cancel()
    await asyncio.gather(connection, return_exceptions=True)
    bus.disconnect()
    return OK


def voice() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    try:
        files.CredentialsFile().check()
    except files.LooseMode as error:
        log.error("%s (chmod 700 the directory and 600 the file, or run plasma-assist setup)", error)
        return CONFIG_ERROR
    return asyncio.run(run_service())


if __name__ == "__main__":
    sys.exit(voice() if sys.argv[1:2] == ["voice"] else main())
