"""Sound through PipeWire's own tools, without native libraries: `pw-record` for the microphone,
`pw-play` for the spoken answer, `pw-dump` and `wpctl` to turn other programs down meanwhile.

Muted means no `pw-record` process at all. Ducking changes only what it can restore: a stream is
put back to its old volume only if its volume is still the one set here; a stream whose volume the
person (or another program) changed meanwhile is left as it is."""

import asyncio
import contextlib
import json
import logging
import os
import re
import tempfile
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

from ..core.audio import SAMPLE_RATE, SAMPLE_WIDTH

log = logging.getLogger(__name__)

NODE_PREFIX = "plasma-assist"
CHUNK = 640  # 20 ms, one PipeWire period at the latency asked for
STOP_GRACE = 2.0
TOOL_TIMEOUT = 5.0
VOLUME = re.compile(r"Volume:\s*([0-9]*\.?[0-9]+)")
# Two volumes closer than this are the same: wpctl prints two decimals.
SAME = 0.006
# How long a program whose ducked stream is gone is waited for to open its new one, in seconds.
SETTLE = 10.0
SETTLE_EVERY = 0.5


async def tool(*argv: str, limit: float = TOOL_TIMEOUT) -> tuple[int, str]:
    """Run a short tool; its exit code and output. A tool that is missing or hangs is code 127/124."""
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            stdin=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return 127, ""
    try:
        output, _ = await asyncio.wait_for(process.communicate(), limit)
    except TimeoutError:
        process.kill()
        await process.wait()
        return 124, ""
    return process.returncode or 0, output.decode("utf-8", errors="replace")


async def _end(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), STOP_GRACE)
        except TimeoutError:
            process.kill()
            await process.wait()


class Capture:
    """The microphone, as 16 kHz mono s16 from `pw-record` on stdout."""

    def __init__(self, target: str | None = None, program: str = "pw-record") -> None:
        self.target = target
        self.program = program
        self._process: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._process is not None

    def argv(self) -> list[str]:
        argv = [
            self.program,
            "--raw",
            f"--rate={SAMPLE_RATE}",
            "--channels=1",
            "--format=s16",
            "--media-category=Capture",
            "--media-role=Communication",
            # The default 100 ms would hold the level meter to 10 readings a second.
            "--latency=20ms",
            f'--properties={{ node.name = {NODE_PREFIX}-capture node.description = "Plasma Assist" }}',
        ]
        if self.target:
            argv.append(f"--target={self.target}")
        return [*argv, "-"]

    async def start(self, on_audio: Callable[[bytes], None], on_stop: Callable[[str], None]) -> None:
        if self._process is not None:
            return
        try:
            process = await asyncio.create_subprocess_exec(
                *self.argv(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                stdin=asyncio.subprocess.DEVNULL,
            )
        except OSError as error:
            on_stop(f"{self.program} cannot be started: {error.strerror}")
            return
        self._process = process
        self._reader = asyncio.create_task(self._read(process, on_audio, on_stop))

    async def _read(
        self,
        process: asyncio.subprocess.Process,
        on_audio: Callable[[bytes], None],
        on_stop: Callable[[str], None],
    ) -> None:
        assert process.stdout is not None
        carry = b""
        while chunk := await process.stdout.read(CHUNK):
            chunk = carry + chunk
            whole = len(chunk) - len(chunk) % SAMPLE_WIDTH
            carry = chunk[whole:]
            if whole:
                on_audio(chunk[:whole])
        code = await process.wait()
        if self._process is process:
            self._process = None
            self._reader = None
            on_stop(f"{self.program} stopped (exit code {code})")

    async def stop(self) -> None:
        process, reader = self._process, self._reader
        self._process = self._reader = None
        if process is None:
            return
        await _end(process)
        assert reader is not None  # set together with the process
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)


async def _nodes() -> list[tuple[object, dict]]:
    """The id and properties of every node in PipeWire's graph."""
    code, output = await tool("pw-dump")
    if code != 0:
        return []
    try:
        objects = json.loads(output)
    except ValueError:
        return []
    found = []
    for item in objects if isinstance(objects, list) else []:
        if isinstance(item, dict) and item.get("type") == "PipeWire:Interface:Node":
            found.append((item.get("id"), (item.get("info") or {}).get("props") or {}))
    return found


async def sources() -> list[dict[str, str]]:
    """The microphones to choose from: `{"name"}` is the node name the `microphone` setting takes,
    `{"description"}` what to show. Reads the graph; records nothing."""
    found = []
    for _, props in await _nodes():
        name = props.get("node.name")
        if props.get("media.class") != "Audio/Source" or not isinstance(name, str):
            continue
        if not 1 <= len(name) <= 256 or not name.isprintable() or name.startswith(NODE_PREFIX):
            continue
        description = props.get("node.description")
        if not isinstance(description, str) or not description.isprintable():
            description = name
        found.append({"name": name, "description": description[:200]})
    return found


async def microphone_present(target: str | None) -> bool:
    """Whether the source to record from exists. Reads the graph; records nothing.

    A chosen microphone is a node name, which `wpctl inspect` refuses (it takes an id or
    `@DEFAULT_AUDIO_SOURCE@`), so it is looked up among the sources by that name."""
    if target:
        return any(source["name"] == target for source in await sources())
    code, _ = await tool("wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@")
    return code == 0


class PlaybackFailed(Exception):
    """The spoken answer could not be played: the tool is missing, or it could not decode the
    file or reach an output. Not raised when the playback was stopped on purpose."""


class Player:
    """Plays the spoken answer with `pw-play` from a private temporary file."""

    def __init__(self, program: str = "pw-play", directory: Path | None = None) -> None:
        self.program = program
        runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        self.directory = directory or Path(runtime) / "plasma-assist"
        self._process: asyncio.subprocess.Process | None = None

    def _write(self, audio: bytes) -> Path:
        self.directory.mkdir(mode=0o700, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix="answer-", dir=self.directory)
        with os.fdopen(handle, "wb") as file:
            file.write(audio)
        return Path(name)

    async def play(self, audio: bytes) -> None:
        path = await asyncio.to_thread(self._write, audio)
        try:
            try:
                process = await asyncio.create_subprocess_exec(
                    self.program,
                    "--media-role=Assistant",
                    f"--properties={{ node.name = {NODE_PREFIX}-speech }}",
                    str(path),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            except OSError as error:
                raise PlaybackFailed(f"{self.program} cannot be started: {error.strerror}") from None
            self._process = process
            try:
                code = await process.wait()
            finally:
                await _end(process)
                stopped = self._process is not process
                if not stopped:
                    self._process = None
            if code != 0 and not stopped:
                raise PlaybackFailed(f"{self.program} stopped (exit code {code})")
        finally:
            await asyncio.to_thread(path.unlink, missing_ok=True)

    async def stop(self) -> None:
        process = self._process
        self._process = None
        if process is not None:
            await _end(process)


@dataclass(frozen=True)
class Stream:
    """A playback stream of another program, and what says whose it is."""

    node: int
    app: str | None = None  # application.name
    binary: str | None = None  # application.process.binary
    process: int | None = None  # application.process.id

    def same_program(self, other: "Stream | _Ducked") -> bool:
        return self.app is not None and (self.app, self.binary) == (other.app, other.binary)


@dataclass
class _Ducked:
    node: int
    before: float
    set_to: float
    app: str | None = None
    binary: str | None = None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _process(value: object) -> int | None:
    if type(value) is int:
        return value
    return int(value) if isinstance(value, str) and value.isdigit() else None


class Ducker:
    """Turns other programs' playback streams down, and back up only where nothing changed.

    WirePlumber stores the volume of a program's stream and gives it to the program's next stream
    (restore-stream, `stream.restore-props`); no documented way sets another program's volume
    without that. So a duck must never outlive its stream: the streams of the players paused for
    the turn are not ducked at all (they are silent anyway, and some close their stream when
    paused), and a ducked stream that is gone by the time it is put back is looked for again as a
    stream of the same program (application.name and application.process.binary) that still has
    the ducked volume, for SETTLE seconds after the volumes come back (a player played again opens
    its new stream only then)."""

    def __init__(self, record: Path | None = None) -> None:
        self._ducked: list[_Ducked] = []
        # Ducked streams that were gone when the volumes came back: looked for until `settle` ends.
        self._orphans: list[_Ducked] = []
        # What is ducked is also written down, so a service that dies mid-turn can put the
        # volumes back when it starts again (`recover`).
        runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        self.record = record or Path(runtime) / "plasma-assist" / "ducked.json"

    def _write(self) -> None:
        items = self._ducked + self._orphans
        if not items:
            self.record.unlink(missing_ok=True)
            return
        self.record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.record.write_text(json.dumps([vars(item) for item in items]))

    def _read(self) -> list[_Ducked]:
        try:
            items = json.loads(self.record.read_text())
            return [
                _Ducked(
                    int(item["node"]),
                    float(item["before"]),
                    float(item["set_to"]),
                    _text(item.get("app")),
                    _text(item.get("binary")),
                )
                for item in items
            ]
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return []

    async def recover(self) -> None:
        """Restore what an earlier run of the service ducked and never restored, also on the new
        stream of a program whose ducked stream is gone."""
        if not self._ducked:
            self._ducked = await asyncio.to_thread(self._read)
        await self.restore()

    async def streams(self) -> list[Stream]:
        """The playback streams of other programs."""
        found = []
        for node, props in await _nodes():
            if props.get("media.class") != "Stream/Output/Audio":
                continue
            if str(props.get("node.name", "")).startswith(NODE_PREFIX):
                continue
            if type(node) is int:
                app, binary = (
                    _text(props.get("application.name")),
                    _text(props.get("application.process.binary")),
                )
                found.append(Stream(node, app, binary, _process(props.get("application.process.id"))))
        return found

    async def volume(self, node: int) -> float | None:
        code, output = await tool("wpctl", "get-volume", str(node))
        found = VOLUME.search(output) if code == 0 else None
        return float(found.group(1)) if found else None

    async def _put_back(self, node: int, item: _Ducked) -> bool:
        """Set `node` back to the volume before the duck if it still has the ducked one."""
        now = await self.volume(node)
        if now is None or abs(now - item.set_to) > SAME:
            # Gone, or changed by someone else since: theirs to keep.
            return False
        await tool("wpctl", "set-volume", str(node), f"{item.before:.2f}")
        return True

    async def _adopt(self, streams: list[Stream], taken: set[int]) -> None:
        """Put back the new streams of the programs whose ducked stream is gone."""
        for item in list(self._orphans):
            for stream in streams:
                if (
                    stream.node not in taken
                    and stream.same_program(item)
                    and await self._put_back(stream.node, item)
                ):
                    taken.add(stream.node)
                    # A settle, a duck and a restore may look at the same time: removed once.
                    self._orphans = [other for other in self._orphans if other is not item]
                    break

    async def duck(self, level: float, spare: Collection[int] = ()) -> None:
        """Turn down the streams of other programs to `level` times their volume, but those of
        the processes in `spare` (players paused for the turn)."""
        streams = await self.streams()
        if self._orphans:
            # A program that opened its new stream since: at its own volume before this duck.
            await self._adopt(streams, set())
            await asyncio.to_thread(self._write)
        if self._ducked:
            return
        for stream in streams:
            if stream.process is not None and stream.process in spare:
                continue
            before = await self.volume(stream.node)
            if before is None or before <= 0:
                continue
            target = round(before * level, 2)
            code, _ = await tool("wpctl", "set-volume", str(stream.node), f"{target:.2f}")
            if code == 0:
                self._ducked.append(_Ducked(stream.node, before, target, stream.app, stream.binary))
        if self._ducked:
            await asyncio.to_thread(self._write)

    async def restore(self) -> None:
        ducked, self._ducked = self._ducked, []
        if not ducked and not self._orphans:
            await asyncio.to_thread(self._write)
            return
        streams = await self.streams()
        present = {stream.node: stream for stream in streams}
        taken: set[int] = set()
        for item in ducked:
            stream = present.get(item.node)
            if stream is not None and (item.app is None or stream.same_program(item)):
                taken.add(item.node)
                await self._put_back(item.node, item)
            elif item.app is not None:
                self._orphans.append(item)
        await self._adopt(streams, taken)
        await asyncio.to_thread(self._write)

    async def settle(self, wait: float = SETTLE, every: float = SETTLE_EVERY) -> None:
        """Look for the new streams of programs whose ducked stream was gone, for `wait` seconds;
        then they are forgotten."""
        mine = list(self._orphans)  # those of a later restore are its own settle's to forget
        waited = 0.0
        while any(item is other for item in mine for other in self._orphans) and waited < wait:
            await asyncio.sleep(every)
            waited += every
            await self._adopt(await self.streams(), set())
        self._orphans = [item for item in self._orphans if all(item is not other for other in mine)]
        await asyncio.to_thread(self._write)
