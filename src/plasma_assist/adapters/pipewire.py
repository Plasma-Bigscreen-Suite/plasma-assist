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
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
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
# A program whose ducked stream is gone is looked for every SETTLE_EVERY seconds for SETTLE seconds
# after the volumes come back (a player played again opens its new stream then), then every
# WATCH_EVERY seconds until it opens one, for FORGET_AFTER at most.
SETTLE = 10.0
SETTLE_EVERY = 0.5
WATCH_EVERY = 5.0
FORGET_AFTER = 30 * 24 * 3600.0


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
        # An answer that is about to be heard: set once it is, or never will be.
        self._starting: asyncio.Event | None = None

    def _write(self, audio: bytes) -> Path:
        self.directory.mkdir(mode=0o700, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix="answer-", dir=self.directory)
        with os.fdopen(handle, "wb") as file:
            file.write(audio)
        return Path(name)

    async def play(self, audio: bytes) -> None:
        starting = self._starting = asyncio.Event()
        try:
            await self._play(audio, starting)
        finally:
            starting.set()

    async def _play(self, audio: bytes, starting: asyncio.Event) -> None:
        path = await asyncio.to_thread(self._write, audio)
        try:
            if self._starting is not starting:
                return  # stopped before it began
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
            if self._starting is not starting:
                await _end(process)  # stopped while pw-play was being started
                return
            self._starting = None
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
        """Returns once nothing plays, also when pw-play was only being started."""
        starting, self._starting = self._starting, None
        process, self._process = self._process, None
        if starting is not None:
            await starting.wait()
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


@dataclass(eq=False)
class _Ducked:
    node: int
    before: float
    set_to: float
    app: str | None = None
    binary: str | None = None
    # When it was ducked (wall clock, seconds): a record is kept for FORGET_AFTER at most.
    since: float = 0.0
    # The streams there when it was put back, not written down: a stream of the program that is
    # not one of them is a new one, which WirePlumber gave the program's stored volume.
    known: frozenset[int] = field(default=frozenset())

    def written(self) -> dict[str, object]:
        return {
            "node": self.node,
            "before": self.before,
            "set_to": self.set_to,
            "app": self.app,
            "binary": self.binary,
            "since": self.since,
        }


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _process(value: object) -> int | None:
    if type(value) is int:
        return value
    return int(value) if isinstance(value, str) and value.isdigit() else None


def _names(items: "Collection[Stream | _Ducked]") -> str:
    """The programs, for the log: their names only, never what they play."""
    names = {
        "".join(c for c in (item.app or item.binary or "unnamed") if c.isprintable())[:64] for item in items
    }
    return ", ".join(sorted(names, key=str.casefold))


def _streams(count: int) -> str:
    return f"{count} stream" if count == 1 else f"{count} streams"


def _state_dir() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")


class Ducker:
    """Turns other programs' playback streams down, and back up only where nothing changed.

    WirePlumber stores the volume of a program's stream and gives it to the program's next streams
    (restore-stream, `stream.restore-props`); no documented way sets another program's volume
    without that. So a duck must never outlive its turn, even where its stream does not: the
    streams of the players paused for the turn are not ducked at all (they are silent anyway, and
    some close their stream when paused), and what is ducked is written down (in
    `$XDG_STATE_HOME`, which a reboot keeps) before its volume is set. When the volumes come back,
    every stream of a ducked program that still has the ducked volume is put back, also one it
    opened during the turn. A program whose ducked stream is gone is looked for (`settle`) until
    it opens a stream again, however long that takes and across restarts of the service and of the
    computer: its new stream, at the ducked volume WirePlumber stored, is put back then. It is
    forgotten when its new streams start at another volume (the person set one since), or after
    FORGET_AFTER."""

    def __init__(
        self,
        record: Path | None = None,
        legacy: Path | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._ducked: list[_Ducked] = []
        # Put back as far as could be, but some of their programs' streams were gone: looked for.
        self._pending: list[_Ducked] = []
        # Between a duck and its restore: streams are left down, also those of pending records.
        self._ducking = False
        self._watching = False
        # The streams of the last look, and until when to look often (just after a restore).
        self._seen: set[int] = set()
        self._hurry_until = 0.0
        self.clock = clock
        self.record = record or _state_dir() / "plasma-assist" / "ducked.json"
        runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        # Where earlier releases wrote it (lost at a reboot): read by `recover`, then removed.
        self.legacy = legacy or Path(runtime) / "plasma-assist" / "ducked.json"

    def _write(self) -> None:
        items = self._ducked + self._pending
        if not items:
            self.record.unlink(missing_ok=True)
            return
        self.record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Whole or not at all, also when the power goes mid-write.
        handle, name = tempfile.mkstemp(prefix=".ducked-", dir=self.record.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(json.dumps([item.written() for item in items]))
                file.flush()
                os.fsync(file.fileno())
            os.replace(name, self.record)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise

    def _read(self, path: Path) -> list[_Ducked]:
        try:
            items = json.loads(path.read_text())
            return [
                _Ducked(
                    int(item["node"]),
                    float(item["before"]),
                    float(item["set_to"]),
                    _text(item.get("app")),
                    _text(item.get("binary")),
                    float(item.get("since") or self.clock()),
                )
                for item in items
            ]
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return []

    async def recover(self) -> None:
        """Restore what an earlier run of the service, or the computer before it restarted,
        ducked and never restored, also on the new stream of a program whose ducked stream is
        gone. `settle` looks for those still missing."""
        if not self._ducked and not self._pending:
            self._ducked = await asyncio.to_thread(self._read, self.record)
            self._ducked += await asyncio.to_thread(self._read, self.legacy)
        await self.restore()
        await asyncio.to_thread(self.legacy.unlink, missing_ok=True)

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

    def _drop(self, item: _Ducked) -> None:
        # A duck, a restore and a look may run at the same time: removed once.
        self._pending = [other for other in self._pending if other is not item]

    async def _resolve(self, streams: list[Stream]) -> list[Stream]:
        """Put back every stream that still has a volume ducked here, of the programs pending;
        forget what can no longer be put back. The streams put back."""
        now = self.clock()
        put: list[tuple[Stream, _Ducked]] = []
        taken: set[int] = set()
        for item in list(self._pending):
            if now - item.since > FORGET_AFTER:
                self._drop(item)
                continue
            if item.app is None:
                # Written by an old release: only its own stream can be told.
                mine = [stream for stream in streams if stream.node == item.node]
            else:
                mine = [stream for stream in streams if stream.same_program(item)]
            done = item.app is None or any(
                stream.same_program(item) and abs(other.set_to - item.set_to) <= SAME for stream, other in put
            )
            for stream in mine:
                if stream.node in taken:
                    continue
                volume = await self.volume(stream.node)
                if volume is None:  # gone meanwhile
                    continue
                if abs(volume - item.set_to) <= SAME:
                    await tool("wpctl", "set-volume", str(stream.node), f"{item.before:.2f}")
                    taken.add(stream.node)
                    put.append((stream, item))
                    done = True
                elif stream.node in item.known:
                    # Its own stream, changed by someone else since: theirs to keep.
                    done = done or stream.node == item.node
                elif stream.node in self._seen:
                    # A new stream, past the moment it is given its stored volume, at another
                    # one: the program's stored volume is no longer the ducked one.
                    done = True
            if done:
                self._drop(item)
        self._seen = {stream.node for stream in streams}
        return [stream for stream, _ in put]

    async def duck(self, level: float, spare: Collection[int] = ()) -> None:
        """Turn down the streams of other programs to `level` times their volume, but those of
        the processes in `spare` (players paused for the turn)."""
        self._ducking = True
        streams = await self.streams()
        if self._pending:
            # A program that opened its new stream since: at its own volume before this duck.
            restored = await self._resolve(streams)
            await asyncio.to_thread(self._write)
            if restored:
                log.info("put back %s: %s", _streams(len(restored)), _names(restored))
        if self._ducked:
            return
        for stream in streams:
            if stream.process is not None and stream.process in spare:
                continue
            before = await self.volume(stream.node)
            if before is None or before <= 0:
                continue
            target = round(before * level, 2)
            item = _Ducked(stream.node, before, target, stream.app, stream.binary, self.clock())
            # Written down first: a stop or a crash while it is set loses nothing.
            self._ducked.append(item)
            await asyncio.to_thread(self._write)
            code, _ = await tool("wpctl", "set-volume", str(stream.node), f"{target:.2f}")
            if code != 0:
                self._ducked.remove(item)
        await asyncio.to_thread(self._write)
        if self._ducked:
            log.info("turned down %s: %s", _streams(len(self._ducked)), _names(self._ducked))

    async def restore(self) -> None:
        """Put back what is ducked; what cannot be yet is pending, for `settle`."""
        if not self._ducked and not self._pending:
            self._ducking = False
            await asyncio.to_thread(self._write)
            return
        streams = await self.streams()
        # In one step, after the last wait before it: cancelled anywhere, nothing is lost.
        known = frozenset(stream.node for stream in streams)
        for item in self._ducked:
            item.known = known
        self._pending += self._ducked
        self._ducked = []
        self._ducking = False
        restored = await self._resolve(streams)
        await asyncio.to_thread(self._write)
        self._hurry_until = asyncio.get_running_loop().time() + SETTLE
        line = f"put back {_streams(len(restored))}" + (f": {_names(restored)}" if restored else "")
        if self._pending:
            line += f"; waiting for {len(self._pending)} to come back: {_names(self._pending)}"
        log.info("%s", line)

    async def settle(self, every: float = SETTLE_EVERY, then: float = WATCH_EVERY) -> None:
        """Look for the new streams of programs whose ducked stream was gone, every `every`
        seconds for SETTLE seconds after a restore, then every `then` seconds, until each is put
        back or forgotten. Returns at once while another call looks."""
        if self._watching:
            return
        self._watching = True
        try:
            while self._pending:
                hurry = asyncio.get_running_loop().time() < self._hurry_until
                await asyncio.sleep(every if hurry else then)
                if self._ducking:
                    continue  # a turn is on: its restore looks
                restored = await self._resolve(await self.streams())
                await asyncio.to_thread(self._write)
                if restored:
                    log.info("put back %s: %s", _streams(len(restored)), _names(restored))
        finally:
            self._watching = False
