"""The PipeWire adapters against stub pw-record, pw-play, pw-dump and wpctl (tests/fixtures/bin)."""

import asyncio
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from plasma_assist.adapters import pipewire
from plasma_assist.adapters.pipewire import (
    Capture,
    Ducker,
    PlaybackFailed,
    Player,
    microphone_present,
    tool,
)
from tests.helpers import until

BIN = Path(__file__).parent.parent / "fixtures" / "bin"


def record(tmp_path):
    """Where the ducked volumes are written down: kept across a reboot."""
    return tmp_path / "state" / "plasma-assist" / "ducked.json"


@pytest.fixture
def stubs(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("STUB_PW_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"volumes": {}, "nodes": [], "sources": ["@DEFAULT_AUDIO_SOURCE@"]}))

    class Stubs:
        def calls(self, name=None):
            log = tmp_path / "log.jsonl"
            lines = log.read_text().splitlines() if log.exists() else []
            return [json.loads(line) for line in lines if name is None or json.loads(line)["tool"] == name]

        def state(self, **changes):
            data = json.loads(state.read_text())
            data.update(changes)
            state.write_text(json.dumps(data))
            return data

    return Stubs()


async def test_capture_streams_whole_samples_and_stops(stubs, tmp_path, monkeypatch):
    audio = bytes(range(256)) * 50  # 12800 bytes
    (tmp_path / "in.raw").write_bytes(audio)
    monkeypatch.setenv("STUB_AUDIO", str(tmp_path / "in.raw"))
    monkeypatch.setenv("STUB_SPEED", "50")
    capture = Capture(target="alsa_input.usb")
    got, stops = [], []
    await capture.start(got.append, stops.append)
    await capture.start(got.append, stops.append)  # already running: nothing more
    assert capture.running
    await until(lambda: sum(map(len, got)) >= len(audio) + 3200)
    assert all(len(chunk) % 2 == 0 for chunk in got)
    assert b"".join(got)[: len(audio)] == audio
    await capture.stop()
    await capture.stop()
    assert not capture.running
    assert stops == []
    (call,) = stubs.calls("pw-record")
    assert call["argv"][:5] == [
        "--raw",
        "--rate=16000",
        "--channels=1",
        "--format=s16",
        "--media-category=Capture",
    ]
    assert call["argv"][-2:] == ["--target=alsa_input.usb", "-"]


async def test_capture_reports_when_the_recorder_ends(stubs, tmp_path, monkeypatch):
    (tmp_path / "in.raw").write_bytes(b"\x01")
    monkeypatch.setenv("STUB_AUDIO", str(tmp_path / "in.raw"))
    monkeypatch.setenv("STUB_RECORD_EXIT", "1")
    capture = Capture()
    got, stops = [], []
    await capture.start(got.append, stops.append)
    await until(lambda: stops)
    assert stops == ["pw-record stopped (exit code 3)"]
    assert got == []  # the odd byte never made a whole sample
    assert not capture.running
    assert "--target" not in " ".join(stubs.calls("pw-record")[0]["argv"])


async def test_capture_without_the_tool(stubs):
    stops = []
    await Capture(program="/nonexistent/pw-record").start(print, stops.append)
    assert stops and "cannot be started" in stops[0]


async def test_a_recorder_that_ignores_terminate_is_killed(stubs, tmp_path, monkeypatch):
    stubborn = tmp_path / "stubborn"
    stubborn.write_text("#!/bin/sh\ntrap '' TERM\nwhile :; do sleep 0.05; done\n")
    stubborn.chmod(0o755)
    monkeypatch.setattr(pipewire, "STOP_GRACE", 0.2)
    capture = Capture(program=str(stubborn))
    await capture.start(print, print)
    await asyncio.sleep(0.1)
    await capture.stop()
    assert not capture.running


async def test_microphone_present(stubs):
    assert await microphone_present(None)
    assert not await microphone_present("alsa_input.missing")


async def test_a_chosen_microphone_is_found_by_its_name(stubs):
    # The real wpctl inspects an id or @DEFAULT_AUDIO_SOURCE@ only: it refuses a node name, so a
    # chosen microphone is looked up among the sources instead.
    source = {"media.class": "Audio/Source", "node.name": "alsa_input.usb", "node.description": "USB"}
    sink = {"media.class": "Audio/Sink", "node.name": "alsa_output.hdmi"}
    stubs.state(nodes=[{"id": 62, "props": source}, {"id": 59, "props": sink}])
    assert await microphone_present("alsa_input.usb")
    assert not await microphone_present("alsa_output.hdmi")
    assert not await microphone_present("alsa_input.unplugged")
    assert stubs.calls("wpctl") == []


async def test_tool_missing_or_hanging(stubs, tmp_path):
    assert await tool("/nonexistent/tool") == (127, "")
    assert await tool("sleep", "5", limit=0.1) == (124, "")


async def test_player_plays_from_a_private_file_and_cleans_up(stubs, tmp_path):
    player = Player()
    await player.play(b"ID3 answer")
    (call,) = stubs.calls("pw-play")
    assert call["size"] == len(b"ID3 answer")
    assert call["argv"][0] == "--media-role=Assistant"
    directory = tmp_path / "plasma-assist"
    assert directory.stat().st_mode & 0o777 == 0o700
    assert list(directory.iterdir()) == []


async def test_player_stop_ends_playback(stubs, monkeypatch):
    monkeypatch.setenv("STUB_PLAY_SECONDS", "30")
    player = Player()
    playing = asyncio.create_task(player.play(b"x"))
    await until(lambda: player._process is not None)
    await player.stop()
    await asyncio.wait_for(playing, 5)
    await player.stop()


async def test_player_without_the_tool(stubs, tmp_path):
    with pytest.raises(PlaybackFailed, match="cannot be started"):
        await Player(program="/nonexistent/pw-play", directory=tmp_path / "p").play(b"x")


async def test_player_reports_a_file_that_could_not_be_played(stubs, monkeypatch, tmp_path):
    # An answer pw-play cannot decode, or no output to play it on: not a silent success.
    monkeypatch.setenv("STUB_PLAY_EXIT", "1")
    with pytest.raises(PlaybackFailed, match="exit code 1"):
        await Player().play(b"not audio")
    assert list((tmp_path / "plasma-assist").iterdir()) == []


async def test_player_stopped_on_purpose_is_not_a_failure(stubs, monkeypatch):
    monkeypatch.setenv("STUB_PLAY_SECONDS", "30")
    player = Player()
    playing = asyncio.create_task(player.play(b"x"))
    await until(lambda: player._process is not None)
    await player.stop()
    await asyncio.wait_for(playing, 5)


@pytest.fixture
def slow_spawn(monkeypatch):
    """pw-play takes a moment to start: `spawned` has every process, `starting` is set meanwhile."""

    slow = SimpleNamespace(starting=asyncio.Event(), spawned=[])
    spawn = asyncio.create_subprocess_exec

    async def delayed(*argv, **options):
        if argv[0] != "pw-play":
            return await spawn(*argv, **options)
        slow.starting.set()
        await asyncio.sleep(0.3)
        process = await spawn(*argv, **options)
        slow.spawned.append(process)
        return process

    monkeypatch.setattr(pipewire.asyncio, "create_subprocess_exec", delayed)
    return slow


async def test_player_stop_while_it_starts_waits_until_it_is_stopped(
    stubs, monkeypatch, slow_spawn, tmp_path
):
    monkeypatch.setenv("STUB_PLAY_SECONDS", "30")
    player = Player()
    playing = asyncio.create_task(player.play(b"x"))
    await slow_spawn.starting.wait()
    await player.stop()
    (process,) = slow_spawn.spawned
    assert process.returncode is not None
    await asyncio.wait_for(playing, 5)  # stopped on purpose: not a failure
    assert list((tmp_path / "plasma-assist").iterdir()) == []


async def test_player_stop_before_it_starts_starts_nothing(stubs, slow_spawn):
    player = Player()
    playing = asyncio.create_task(player.play(b"x"))
    await asyncio.sleep(0)  # the answer is being written to its file
    await player.stop()
    await asyncio.wait_for(playing, 5)
    assert slow_spawn.spawned == []
    await player.play(b"y")  # the next answer is heard
    assert len(slow_spawn.spawned) == 1


async def test_cancel_during_spawn_stops_the_voice_before_end(stubs, monkeypatch, slow_spawn):
    """The real player in the service: the sound output is given back only once pw-play, still being
    started when the turn was cancelled, is gone."""
    from tests.fakes import World
    from tests.unit.test_service_pause import answered

    monkeypatch.setenv("STUB_PLAY_SECONDS", "30")
    w = World(sound=True)
    player = w.service.player = Player()
    stop, release = player.stop, w.sound.release

    async def logged_stop() -> None:
        await stop()
        w.order.append("stop confirmed")

    async def logged_release(hold) -> None:
        assert [process.returncode is not None for process in slow_spawn.spawned] == [True]
        await release(hold)

    player.stop = logged_stop  # type: ignore[method-assign]
    w.sound.release = logged_release  # type: ignore[method-assign]
    await w.start()
    try:
        await answered(w)
        await asyncio.wait_for(slow_spawn.starting.wait(), 5)
        await w.execute("cancel")
        await until(lambda: "release" in w.order)
        assert w.order.index("stop confirmed") < w.order.index("release")
        assert w.sound.released == ["i1"]
    finally:
        World.started.remove(w)
        await w.service.stop()


def node(node_id, name, media_class="Stream/Output/Audio"):
    return {"id": node_id, "props": {"media.class": media_class, "node.name": name}}


async def test_ducking_and_restoring(stubs):
    stubs.state(
        nodes=[
            node(41, "Firefox"),
            node(42, "mpv"),
            node(43, "plasma-assist-speech"),
            node(44, "alsa_input", "Audio/Source"),
            node(45, "silent"),
            node(46, "gone"),
        ],
        volumes={"41": 0.8, "42": 1.0, "43": 1.0, "45": 0.0},
    )
    ducker = Ducker()
    assert [stream.node for stream in await ducker.streams()] == [41, 42, 45, 46]
    await ducker.duck(0.3)
    await ducker.duck(0.3)  # already ducked: not lowered twice
    assert stubs.state()["volumes"] == {"41": 0.24, "42": 0.3, "43": 1.0, "45": 0.0}
    # The person turns mpv up meanwhile: that stays.
    stubs.state(volumes={"41": 0.24, "42": 0.9, "43": 1.0, "45": 0.0})
    await ducker.restore()
    assert stubs.state()["volumes"] == {"41": 0.8, "42": 0.9, "43": 1.0, "45": 0.0}
    await ducker.restore()
    assert [call["argv"][0] for call in stubs.calls("wpctl")].count("set-volume") == 3


async def test_ducking_when_the_stream_list_is_unreadable(stubs, monkeypatch):
    ducker = Ducker()
    stubs.state(dump="not json")
    assert await ducker.streams() == []
    stubs.state(dump=json.dumps({"not": "a list"}))
    assert await ducker.streams() == []
    stubs.state(
        dump=json.dumps(
            ["x", {"type": "PipeWire:Interface:Node", "id": "7", "info": {"props": node(7, "a")["props"]}}]
        )
    )
    assert await ducker.streams() == []
    monkeypatch.setenv("PATH", "/nonexistent")
    assert await ducker.streams() == []
    assert await ducker.volume(1) is None


async def test_ducking_skips_streams_it_cannot_set(stubs, tmp_path):
    stubs.state(nodes=[node(41, "a")], volumes={"41": 0.5})
    failing = tmp_path / "bin"
    failing.mkdir()
    ducker = Ducker()
    original = pipewire.tool

    async def refusing(*argv, **kwargs):
        if argv[:2] == ("wpctl", "set-volume"):
            return 1, ""
        return await original(*argv, **kwargs)

    pipewire.tool = refusing
    try:
        await ducker.duck(0.5)
    finally:
        pipewire.tool = original
    assert ducker._ducked == []


async def test_capture_asks_for_low_latency(stubs):
    capture = Capture()
    await capture.start(lambda chunk: None, print)
    await until(lambda: stubs.calls("pw-record"))
    await capture.stop()
    assert "--latency=20ms" in stubs.calls("pw-record")[0]["argv"]


async def test_ducked_streams_are_recovered_after_a_crash(stubs, tmp_path):
    stubs.state(nodes=[node(41, "a"), node(42, "b")], volumes={"41": 0.5, "42": 1.0})
    await Ducker().duck(0.5)  # this service "dies" here, before it restores
    assert record(tmp_path).exists()
    stubs.state(volumes={"41": 0.25, "42": 0.8})  # b was turned up meanwhile
    await Ducker().recover()
    assert stubs.state()["volumes"] == {"41": 0.5, "42": 0.8}
    sets = [call["argv"] for call in stubs.calls("wpctl") if call["argv"][0] == "set-volume"]
    assert sets.count(["set-volume", "41", "0.50"]) == 1
    assert not record(tmp_path).exists()
    await Ducker().recover()  # nothing written down: nothing to do


async def test_a_damaged_record_is_ignored(stubs, tmp_path):
    written = record(tmp_path)
    written.parent.mkdir(parents=True)
    written.write_text('[{"node": "x"}]')
    await Ducker().recover()
    assert not written.exists()


async def test_recover_in_the_same_run_restores_what_it_ducked(stubs):
    stubs.state(nodes=[node(41, "a")], volumes={"41": 0.5})
    ducker = Ducker()
    await ducker.duck(0.5)
    await ducker.recover()
    assert stubs.state()["volumes"] == {"41": 0.5}


async def test_sources_lists_the_microphones_only(stubs):
    def node(number, media_class, name, description=None):
        props = {"media.class": media_class, "node.name": name}
        if description is not None:
            props["node.description"] = description
        return {"id": number, "props": props}

    stubs.state(
        nodes=[
            node(1, "Audio/Source", "alsa_input.usb", "USB microphone"),
            node(2, "Audio/Sink", "alsa_output.hdmi", "HDMI"),
            node(3, "Audio/Source", "alsa_input.pci", 7),
            node(4, "Audio/Source", "plasma-assist-capture", "ours"),
            node(5, "Audio/Source", "bad\nname"),
            node(6, "Audio/Source", ""),
            {"id": 7, "props": {"media.class": "Audio/Source", "node.name": 9}},
        ]
    )
    assert await pipewire.sources() == [
        {"name": "alsa_input.usb", "description": "USB microphone"},
        {"name": "alsa_input.pci", "description": "alsa_input.pci"},
    ]


async def test_sources_without_pipewire(stubs, monkeypatch):
    stubs.state(dump="not json")
    assert await pipewire.sources() == []
    monkeypatch.setenv("PATH", "/nonexistent")
    assert await pipewire.sources() == []


def app_node(node_id, app, process, binary="python3.13"):
    props = {
        "media.class": "Stream/Output/Audio",
        "node.name": "alsa_playback.python3.13",
        "application.name": app,
        "application.process.binary": binary,
        "application.process.id": process,
    }
    return {"id": node_id, "props": props}


SENDSPIN = "ALSA plug-in [python3.13]"


async def test_the_streams_of_paused_players_are_not_ducked(stubs):
    stubs.state(
        nodes=[app_node(70, SENDSPIN, 270), app_node(71, "Firefox", "1200", "firefox")],
        volumes={"70": 0.2, "71": 0.8},
    )
    ducker = Ducker()
    await ducker.duck(0.2, spare={270})
    assert stubs.state()["volumes"] == {"70": 0.2, "71": 0.16}
    await ducker.restore()
    assert stubs.state()["volumes"] == {"70": 0.2, "71": 0.8}


async def test_a_duck_does_not_outlive_its_stream(stubs, tmp_path):
    """The player closes its stream once paused; WirePlumber gives its next stream the ducked
    volume. That one is put back when it appears, and the next turn does not duck it lower."""
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.2})
    ducker = Ducker()
    await ducker.duck(0.2)
    assert stubs.state()["volumes"] == {"70": 0.04}
    stubs.state(nodes=[], volumes={})  # paused: the stream is gone
    await ducker.restore()
    assert record(tmp_path).exists()  # still looked for

    async def played_again():
        await asyncio.sleep(0.05)
        # Another program of the same name, at another volume, is not touched.
        stubs.state(
            nodes=[app_node(80, SENDSPIN, 300), app_node(81, SENDSPIN, 270)],
            volumes={"80": 0.5, "81": 0.04},
        )

    await asyncio.gather(played_again(), ducker.settle(every=0.02))
    assert stubs.state()["volumes"] == {"80": 0.5, "81": 0.2}
    assert not record(tmp_path).exists()
    await ducker.settle()  # nothing looked for: returns at once


async def test_a_program_that_comes_back_after_the_settle_time_is_still_put_back(
    stubs, tmp_path, monkeypatch
):
    """A player opens its stream again minutes later, at the volume WirePlumber stored for it: the
    ducked one. It is put back then, however long it took."""
    monkeypatch.setattr(pipewire, "SETTLE", 0.05)
    stubs.state(nodes=[app_node(70, "VacuumTube", 270, "vacuumtube")], volumes={"70": 1.0})
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(nodes=[], volumes={})  # the stream closed during the turn
    await ducker.restore()
    watching = asyncio.create_task(ducker.settle(every=0.01, then=0.02))
    await asyncio.sleep(0.2)  # well past the settle time
    assert not watching.done()
    assert record(tmp_path).exists()
    stubs.state(nodes=[app_node(71, "VacuumTube", 280, "vacuumtube")], volumes={"71": 0.2})
    await asyncio.wait_for(watching, 5)
    assert stubs.state()["volumes"] == {"71": 1.0}
    assert not record(tmp_path).exists()


async def test_one_look_at_a_time(stubs, monkeypatch):
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.2})
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(nodes=[], volumes={})
    await ducker.restore()
    first = asyncio.create_task(ducker.settle(every=0.01))
    await asyncio.sleep(0.03)
    await asyncio.wait_for(ducker.settle(every=0.01), 1)  # the first one looks: returns at once
    assert not first.done()
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)
    stubs.state(nodes=[app_node(71, SENDSPIN, 270)], volumes={"71": 0.04})
    await asyncio.wait_for(ducker.settle(every=0.01), 1)  # a cancelled look does not block the next
    assert stubs.state()["volumes"] == {"71": 0.2}


async def test_a_program_whose_new_streams_start_at_another_volume_is_forgotten(stubs, tmp_path):
    """Its remembered volume is no longer the ducked one (the person set it): nothing to put back."""
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.5})
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(nodes=[app_node(72, "other", 9)], volumes={"72": 0.1})
    await ducker.restore()
    stubs.state(nodes=[app_node(72, "other", 9), app_node(71, SENDSPIN, 280)], volumes={"72": 0.1, "71": 0.7})
    await asyncio.wait_for(ducker.settle(every=0.01), 1)
    assert stubs.state()["volumes"] == {"72": 0.1, "71": 0.7}
    assert not record(tmp_path).exists()


async def test_a_stream_seen_once_at_another_volume_is_not_proof(stubs, tmp_path):
    """A new stream may show up a moment before WirePlumber gives it its stored volume."""
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.5})
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(nodes=[], volumes={})
    await ducker.restore()
    stubs.state(nodes=[app_node(71, SENDSPIN, 280)], volumes={"71": 1.0})
    await ducker.restore()  # a look: 71 is new, at a volume not yet its own
    stubs.state(volumes={"71": 0.1})
    await ducker.restore()
    assert stubs.state()["volumes"] == {"71": 0.5}
    assert not record(tmp_path).exists()


async def test_a_record_too_old_is_forgotten_without_touching_anything(stubs, tmp_path):
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.5})
    now = [1000.0]
    await Ducker(clock=lambda: now[0]).duck(0.2)  # the service dies here
    now[0] += pipewire.FORGET_AFTER + 1
    stubs.state(nodes=[app_node(71, SENDSPIN, 280)], volumes={"71": 0.1})
    await Ducker(clock=lambda: now[0]).recover()
    assert stubs.state()["volumes"] == {"71": 0.1}
    assert not record(tmp_path).exists()


async def test_a_reboot_mid_turn_does_not_keep_a_program_turned_down(stubs, tmp_path):
    """The record outlives a reboot (which empties XDG_RUNTIME_DIR); the program, started again
    after the assistant, opens its stream at the ducked volume WirePlumber stored."""
    stubs.state(nodes=[app_node(70, "VacuumTube", 270, "vacuumtube")], volumes={"70": 1.0})
    await Ducker().duck(0.2)  # the computer restarts mid-turn
    for leftover in (tmp_path / "plasma-assist").glob("*"):
        leftover.unlink()
    stubs.state(nodes=[], volumes={})
    ducker = Ducker()
    await ducker.recover()  # the assistant starts first
    assert record(tmp_path).exists()

    async def autostarted():
        await asyncio.sleep(0.05)
        stubs.state(nodes=[app_node(30, "VacuumTube", 900, "vacuumtube")], volumes={"30": 0.2})

    await asyncio.gather(autostarted(), asyncio.wait_for(ducker.settle(every=0.01), 5))
    assert stubs.state()["volumes"] == {"30": 1.0}
    assert not record(tmp_path).exists()


async def test_a_stop_while_restoring_loses_nothing(stubs, tmp_path):
    """The service stops mid-turn: its putting back is cancelled half-way, then done again."""
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.5})
    ducker = Ducker()
    await ducker.duck(0.2)
    looking, held = asyncio.Event(), asyncio.Event()
    original = ducker.streams

    async def slow_streams():
        looking.set()
        await held.wait()
        return await original()

    ducker.streams = slow_streams  # type: ignore[method-assign]
    restoring = asyncio.create_task(ducker.restore())
    await looking.wait()
    restoring.cancel()
    await asyncio.gather(restoring, return_exceptions=True)
    ducker.streams = original  # type: ignore[method-assign]
    assert record(tmp_path).exists()
    await ducker.restore()
    assert stubs.state()["volumes"] == {"70": 0.5}
    assert not record(tmp_path).exists()


async def test_a_duck_cancelled_after_setting_a_volume_still_knows_it(stubs, tmp_path):
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.5})
    ducker = Ducker()
    original = pipewire.tool

    async def cancelled_after_setting(*argv, **kwargs):
        result = await original(*argv, **kwargs)
        if argv[:2] == ("wpctl", "set-volume"):
            # Written down before the volume was set: a crash here loses nothing either.
            assert json.loads(record(tmp_path).read_text())[0]["set_to"] == 0.1
            raise asyncio.CancelledError
        return result

    pipewire.tool = cancelled_after_setting
    try:
        with pytest.raises(asyncio.CancelledError):
            await ducker.duck(0.2)
    finally:
        pipewire.tool = original
    assert stubs.state()["volumes"] == {"70": 0.1}
    await ducker.restore()
    assert stubs.state()["volumes"] == {"70": 0.5}


async def test_every_stream_of_a_ducked_program_is_put_back(stubs, tmp_path):
    """A stream the program opens during the turn starts at the ducked volume WirePlumber stored."""
    stubs.state(nodes=[app_node(70, "stremio-tv", 270, "stremio")], volumes={"70": 1.0})
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(
        nodes=[app_node(70, "stremio-tv", 270, "stremio"), app_node(71, "stremio-tv", 270, "stremio")],
        volumes={"70": 0.2, "71": 0.2},
    )
    await ducker.restore()
    assert stubs.state()["volumes"] == {"70": 1.0, "71": 1.0}
    assert not record(tmp_path).exists()


async def test_two_gone_streams_of_one_program_are_put_back_once(stubs, tmp_path):
    stubs.state(
        nodes=[app_node(70, "stremio-tv", 270, "stremio"), app_node(71, "stremio-tv", 270, "stremio")],
        volumes={"70": 1.0, "71": 1.0},
    )
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(nodes=[app_node(72, "stremio-tv", 270, "stremio")], volumes={"72": 0.2})
    await ducker.restore()
    assert stubs.state()["volumes"] == {"72": 1.0}
    assert not record(tmp_path).exists()


async def test_no_stream_is_put_back_by_the_watcher_while_a_turn_has_them_down(stubs, tmp_path):
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 1.0})
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(nodes=[], volumes={})
    await ducker.restore()
    watching = asyncio.create_task(ducker.settle(every=0.01))
    await ducker.duck(0.2)  # the next turn: nothing of the program to turn down
    stubs.state(nodes=[app_node(71, SENDSPIN, 280)], volumes={"71": 0.2})  # it starts mid-turn
    await asyncio.sleep(0.1)
    assert stubs.state()["volumes"] == {"71": 0.2}  # down with the rest until the turn ends
    await ducker.restore()
    assert stubs.state()["volumes"] == {"71": 1.0}
    await asyncio.wait_for(watching, 1)


async def test_a_duck_and_its_putting_back_are_logged_without_titles(stubs, caplog):
    playing = app_node(70, "VacuumTube", 270, "vacuumtube")
    playing["props"]["media.name"] = "Some video title"
    stubs.state(nodes=[playing, app_node(71, "stremio-tv", 280, "stremio")], volumes={"70": 1.0, "71": 1.0})
    ducker = Ducker()
    with caplog.at_level(logging.INFO, logger="plasma_assist.adapters.pipewire"):
        await ducker.duck(0.2)
        stubs.state(nodes=[playing], volumes={"70": 0.2})
        await ducker.restore()
        stubs.state(
            nodes=[playing, app_node(72, "stremio-tv", 290, "stremio")], volumes={"70": 1.0, "72": 0.2}
        )
        await asyncio.wait_for(ducker.settle(every=0.01), 1)
    lines = [entry.getMessage() for entry in caplog.records]
    assert lines == [
        "turned down 2 streams: stremio-tv, VacuumTube",
        "put back 1 stream: VacuumTube; waiting for 1 to come back: stremio-tv",
        "put back 1 stream: stremio-tv",
    ]
    assert "title" not in " ".join(lines)


async def test_the_next_turn_puts_back_a_new_stream_before_ducking(stubs):
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.2})
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(nodes=[], volumes={})
    await ducker.restore()
    # The next turn starts before the settle found it: no 0.2 -> 0.04 -> 0.008.
    stubs.state(nodes=[app_node(81, SENDSPIN, 270)], volumes={"81": 0.04})
    await ducker.duck(0.2)
    assert stubs.state()["volumes"] == {"81": 0.04}
    await ducker.restore()
    assert stubs.state()["volumes"] == {"81": 0.2}


async def test_a_reused_node_id_is_not_a_ducked_stream(stubs):
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.2})
    ducker = Ducker()
    await ducker.duck(0.2)
    # The stream closed and PipeWire gave its id to another program's stream at the same volume.
    stubs.state(nodes=[app_node(70, "Firefox", 1200, "firefox")], volumes={"70": 0.04})
    await ducker.restore()
    assert stubs.state()["volumes"] == {"70": 0.04}


async def test_recover_puts_back_the_new_stream_of_a_ducked_program(stubs, tmp_path):
    stubs.state(nodes=[app_node(70, SENDSPIN, "270")], volumes={"70": 0.2})
    await Ducker().duck(0.2)  # this service "dies" here, before it restores
    stubs.state(nodes=[app_node(90, SENDSPIN, 270)], volumes={"90": 0.04})
    await Ducker().recover()
    assert stubs.state()["volumes"] == {"90": 0.2}
    assert not record(tmp_path).exists()


async def test_an_old_record_without_programs_still_restores_its_nodes(stubs, tmp_path):
    """Written by an earlier release, in XDG_RUNTIME_DIR, before an update restarted the service."""
    old = tmp_path / "plasma-assist" / "ducked.json"
    old.parent.mkdir(exist_ok=True)
    old.write_text(
        json.dumps([{"node": 41, "before": 0.5, "set_to": 0.25}, {"node": 9, "before": 1, "set_to": 0.5}])
    )
    stubs.state(nodes=[node(41, "a")], volumes={"41": 0.25})
    await Ducker().recover()
    assert stubs.state()["volumes"] == {"41": 0.5}
    assert not old.exists()
    assert not record(tmp_path).exists()


async def test_a_stream_gone_while_it_is_looked_at_stays_looked_for(stubs, tmp_path):
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.5})
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(nodes=[app_node(71, SENDSPIN, 280)], volumes={})  # listed, but gone when asked
    await ducker.restore()
    assert record(tmp_path).exists()
    stubs.state(volumes={"71": 0.1})
    await ducker.restore()
    assert stubs.state()["volumes"] == {"71": 0.5}


async def test_a_record_that_cannot_be_written_leaves_no_partial_file(stubs, tmp_path):
    place = tmp_path / "records"
    (place / "ducked.json").mkdir(parents=True)  # cannot be replaced by a file
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.5})
    with pytest.raises(OSError):
        await Ducker(record=place / "ducked.json").duck(0.2)
    assert [path.name for path in place.iterdir()] == ["ducked.json"]
    assert stubs.state()["volumes"] == {"70": 0.5}  # not turned down unless written down
