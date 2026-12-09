"""The PipeWire adapters against stub pw-record, pw-play, pw-dump and wpctl (tests/fixtures/bin)."""

import asyncio
import json
import os
from pathlib import Path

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


@pytest.fixture
def stubs(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("STUB_PW_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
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
    assert (tmp_path / "plasma-assist" / "ducked.json").exists()
    stubs.state(volumes={"41": 0.25, "42": 0.8})  # b was turned up meanwhile
    await Ducker().recover()
    assert stubs.state()["volumes"] == {"41": 0.5, "42": 0.8}
    sets = [call["argv"] for call in stubs.calls("wpctl") if call["argv"][0] == "set-volume"]
    assert sets.count(["set-volume", "41", "0.50"]) == 1
    assert not (tmp_path / "plasma-assist" / "ducked.json").exists()
    await Ducker().recover()  # nothing written down: nothing to do


async def test_a_damaged_record_is_ignored(stubs, tmp_path):
    record = tmp_path / "plasma-assist" / "ducked.json"
    record.parent.mkdir(exist_ok=True)
    record.write_text('[{"node": "x"}]')
    await Ducker().recover()
    assert not record.exists()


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
    assert (tmp_path / "plasma-assist" / "ducked.json").exists()  # still looked for

    async def played_again():
        await asyncio.sleep(0.05)
        # Another program of the same name, at another volume, is not touched.
        stubs.state(
            nodes=[app_node(80, SENDSPIN, 300), app_node(81, SENDSPIN, 270)],
            volumes={"80": 0.5, "81": 0.04},
        )

    await asyncio.gather(played_again(), ducker.settle(wait=2.0, every=0.02))
    assert stubs.state()["volumes"] == {"80": 0.5, "81": 0.2}
    assert not (tmp_path / "plasma-assist" / "ducked.json").exists()
    await ducker.settle()  # nothing looked for: returns at once


async def test_a_program_that_never_comes_back_is_forgotten(stubs, tmp_path):
    stubs.state(nodes=[app_node(70, SENDSPIN, 270)], volumes={"70": 0.2})
    ducker = Ducker()
    await ducker.duck(0.2)
    stubs.state(nodes=[app_node(72, "other", 9)], volumes={"72": 0.04})
    await ducker.restore()
    await ducker.settle(wait=0.05, every=0.02)
    assert stubs.state()["volumes"] == {"72": 0.04}
    assert not (tmp_path / "plasma-assist" / "ducked.json").exists()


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
    assert not (tmp_path / "plasma-assist" / "ducked.json").exists()


async def test_an_old_record_without_programs_still_restores_its_nodes(stubs, tmp_path):
    record = tmp_path / "plasma-assist" / "ducked.json"
    record.parent.mkdir(exist_ok=True)
    record.write_text(
        json.dumps([{"node": 41, "before": 0.5, "set_to": 0.25}, {"node": 9, "before": 1, "set_to": 0.5}])
    )
    stubs.state(nodes=[node(41, "a")], volumes={"41": 0.25})
    await Ducker().recover()
    assert stubs.state()["volumes"] == {"41": 0.5}
    assert not record.exists()
