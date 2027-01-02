"""Whole turns through the real programs (see conftest.py)."""

import asyncio
import itertools
import json
import struct
import sys
import time
import wave

import pytest
from dbus_fast.aio import MessageBus

from tests.fake_ha import TTS_BODY
from tests.integration.conftest import AUDIO, TOKEN, alive

CHUNK = 640


def pcm(name: str) -> bytes:
    with wave.open(str(AUDIO / name), "rb") as wav:
        return wav.readframes(wav.getnframes())


async def test_full_turn_from_activate_to_idle(harness):
    url = await harness.home_assistant(vad_bytes=32000)
    harness.credentials(url)
    harness.pw(
        volumes={"50": 0.8},
        nodes=[{"id": 50, "props": {"media.class": "Stream/Output/Audio", "node.name": "film"}}],
        sources=["@DEFAULT_AUDIO_SOURCE@"],
    )
    harness.settings(colors=["#102030", "#405060"], motion="reduced")
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    await harness.start()
    code, out, _ = await harness.command("activate")
    assert (code, out.strip()) == (0, "{}")
    seen = await harness.states_until_idle()
    assert "processing" in seen or "executing" in seen
    state = await harness.state()
    assert state["last_outcome"] == "done"
    fake = harness.fake()
    (run,) = fake["runs"]
    assert run["start_stage"] == "stt" and run["end_stage"] == "tts"
    # At most one end frame: none when the run had already finished by the time the end of speech
    # reached the service (the fake answers at once), and a late one Home Assistant logs and drops.
    assert fake["ended"].get(str(run["id"]), 0) + fake["stray_ends"] <= 1
    sent = harness.run_audio(run["id"])
    command = pcm("command.wav")
    assert len(sent) >= 32000
    assert command.find(sent[:32000]) == 0  # from the start of the recording, contiguous
    assert fake["tts_fetches"] == 1
    (play,) = harness.stubs("pw-play")
    assert play["size"] == len(TTS_BODY)

    def volumes() -> list[list[str]]:
        return [entry["argv"] for entry in harness.stubs("wpctl") if entry["argv"][0] == "set-volume"]

    for _ in range(50):  # the volume comes back up after the state goes idle
        if len(volumes()) == 2:
            break
        await asyncio.sleep(0.1)
    assert volumes() == [["set-volume", "50", "0.24"], ["set-volume", "50", "0.80"]]
    (overlay,) = harness.stubs("plasma-assist-overlay")
    assert overlay["argv"][:4] == ["--colors", "#102030,#405060", "--intensity", "0.8"]
    assert "reduced" in overlay["argv"]
    assert await harness.stop() == 0


async def test_players_pause_for_the_turn_and_play_again_after_the_spoken_answer(harness):
    from tests.fake_mpris import serve

    url = await harness.home_assistant(vad_bytes=32000)
    harness.credentials(url)
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    harness.env["STUB_PLAY_SECONDS"] = "0.5"
    film_bus, film = await serve("Sendspin.integration")
    idle_bus, idle = await serve("mpv", status="Paused")
    try:
        await harness.start()
        assert film.called == []  # nothing was paused by an earlier run: nothing to play again
        await harness.command("activate")
        await harness.states_until_idle()
        for _ in range(100):
            if film.called == ["Pause", "Play"]:
                break
            await asyncio.sleep(0.1)
        assert film.called == ["Pause", "Play"]
        assert film.status == "Playing"
        assert idle.called == []
        (play,) = harness.stubs("pw-play")
        assert play["size"] == len(TTS_BODY)  # the mp3 answer, spoken while the film was paused
        (paused_at, played_at) = (at for _, at in film.calls)
        assert paused_at < play["at"]
        assert played_at >= play["at"] + 0.5  # only once the answer was spoken to its end
        assert await harness.stop() == 0
    finally:
        film_bus.disconnect()
        idle_bus.disconnect()


async def test_the_answer_waits_for_the_bridge_to_free_the_sound_output(harness):
    """A film the bridge pauses and plays again, and a player it does not know."""
    from tests.fake_bridge import FakeBridge, Interruptions
    from tests.fake_mpris import serve

    url = await harness.home_assistant(vad_bytes=32000)
    harness.credentials(url)
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    harness.env["STUB_PLAY_SECONDS"] = "0.5"
    interruptions = Interruptions()
    interruptions.active["left"] = ("assist", "assist_speech")  # by a run that crashed
    gate = interruptions.hold_begin = asyncio.Event()
    bridge = await FakeBridge(interruptions=interruptions).start()
    film_bus, film = await serve("io.github.shreyasajj.StremioTV", status="Paused")
    other_bus, other = await serve("mpv")
    try:
        await harness.start()
        assert interruptions.ended == ["left"]
        assert (await harness.state())["sound"] is None
        await harness.command("activate")
        # The question is heard and answered meanwhile: only the voice waits.
        await harness.until(lambda state: state["state"] in ("responding", "executing"), what="the answer")
        assert other.called == harness.stubs("pw-play") == []
        gate.set()
        opened = time.time()
        state = await harness.until(lambda state: state["sound"] is not None, what="the sound output")
        assert state["sound"] == "free" and state["features"] == ["sound_takeover"]
        await harness.until(lambda state: state["state"] == "idle" and state["sound"] is None, what="idle")
        (play,) = harness.stubs("pw-play")
        assert play["at"] >= opened
        assert other.called == ["Pause", "Play"] and film.called == []
        assert [begun[:2] for begun in interruptions.begun] == [("assist", "assist_speech")]
        assert interruptions.ended == ["left", "i1"]
        assert interruptions.ended_at[-1] >= play["at"] + 0.5
        assert await harness.stop() == 0
        assert interruptions.ended == ["left", "i1"]
    finally:
        for bus in (film_bus, other_bus):
            bus.disconnect()
        bridge.stop()


@pytest.mark.parametrize("released", [True, False])
async def test_a_turn_over_a_film_that_has_the_television(harness, released):
    """Its picture stays for the turn. The answer is spoken when the film let go of the sound output,
    and only shown when a film that sends its sound untouched did not."""
    from tests.fake_bridge import FakeBridge, Interruptions
    from tests.fake_display import FakeDisplay

    harness.credentials(await harness.home_assistant(vad_bytes=32000))
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    harness.env["STUB_PLAY_SECONDS"] = "0.2"
    interruptions = Interruptions()
    interruptions.released = [released]
    bridge = await FakeBridge(interruptions=interruptions).start()
    display = await FakeDisplay("passthrough").start()
    try:
        await harness.start()
        await harness.command("activate")
        await harness.until(lambda state: interruptions.ended == ["i1"], what="the sound given back")
        assert [json.loads(options) for _, _, options in interruptions.begun] == [
            {"release_audio": True, "resume": True, "display": "keep"}
        ]
        assert len(harness.stubs("pw-play")) == released
        assert ("shown, not spoken" in harness.service_log()) != released
        assert await harness.stop() == 0
    finally:
        display.stop()
        bridge.stop()


async def test_cancel_during_an_unanswered_begin_is_carried_out(harness):
    """The bridge still waits for a player to close the sound output: the person need not."""
    from tests.fake_bridge import FakeBridge, Interruptions

    url = await harness.home_assistant(vad_bytes=32000)
    harness.credentials(url)
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    interruptions = Interruptions()
    gate = interruptions.hold_begin = asyncio.Event()
    bridge = await FakeBridge(interruptions=interruptions).start()
    try:
        await harness.start()
        assert (await harness.command("activate"))[0] == 0
        for _ in range(50):
            if interruptions.begun:
                break
            await asyncio.sleep(0.05)
        assert set(interruptions.active) == {"i1"}
        # An answer is ready, and only its voice waits for the bridge.
        await harness.until(lambda state: state["state"] in ("responding", "executing"), what="the answer")
        asked = time.monotonic()
        code, _, err = await harness.command("cancel")
        assert (code, err) == (0, "")
        assert time.monotonic() - asked < 3  # most of it the command's own start
        assert (await harness.state())["state"] == "idle"
        assert interruptions.ended == []
        gate.set()
        for _ in range(50):
            if interruptions.ended:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(1)
        assert interruptions.ended == ["i1"] and interruptions.active == {}
        assert harness.stubs("pw-play") == []
        assert (await harness.state())["sound"] is None
        assert await harness.stop() == 0
        assert interruptions.ended == ["i1"]
    finally:
        bridge.stop()


async def test_wake_word_turn_with_pre_roll(harness):
    pytest.importorskip("pymicro_wakeword")
    from plasma_assist.adapters.recognisers import MicroWakeWord

    audio = pcm("wake-command.wav")
    detector = MicroWakeWord("okay_nabu")
    detected_at = next(
        end for end in range(CHUNK, len(audio), CHUNK) if detector.feed(audio[end - CHUNK : end])
    )
    url = await harness.home_assistant(vad_bytes=24000)
    harness.credentials(url)
    harness.settings(wake_word_enabled=True, wake_word_mode="local")
    harness.env["STUB_AUDIO"] = str(AUDIO / "wake-command.wav")
    harness.env["STUB_SPEED"] = "1"
    await harness.start()
    await harness.until(lambda state: state["last_outcome"] is not None, what="the turn", limit=30)
    fake = harness.fake()
    (run,) = fake["runs"]
    assert run["input"]["wake_word_phrase"] == "Okay Nabu"
    sent = harness.run_audio(run["id"])
    start = audio.find(sent[: CHUNK * 4])
    # The microphone's chunks do not fall where this test's do, so the detection can come up to a
    # chunk apart: the lead is 200 ms, and at most 250 ms before the detection.
    assert detected_at - 8000 <= start <= detected_at - 6400 + CHUNK
    within = min(len(sent), len(audio) - start)
    assert sent[:within] == audio[start : start + within]  # contiguous: the command after it too
    assert start + within > detected_at + 16000
    await harness.stop()


async def test_cancel_mid_turn(harness):
    url = await harness.home_assistant(hold=True, vad_bytes=6400)
    harness.credentials(url)
    await harness.start()
    await harness.command("activate")
    await harness.until(lambda state: state["state"] == "processing", what="processing")
    code, _, _ = await harness.command("cancel")
    assert code == 0
    state = await harness.until(lambda state: state["state"] == "idle", what="idle")
    assert state["last_outcome"] == "cancelled"
    fake = harness.fake()
    assert fake["unsubscribed"] == [fake["runs"][0]["id"]]
    await harness.stop()


async def test_home_assistant_down(harness):
    harness.credentials("http://127.0.0.1:9")
    await harness.start(connected=False)
    code, _, err = await harness.command("activate")
    assert code == 1
    assert err.startswith("unavailable:")
    await harness.stop()


async def test_token_rejected(harness):
    url = await harness.home_assistant()
    harness.credentials(url, token="r" * 64)
    await harness.start(connected=False)
    await asyncio.sleep(5.5)
    state = await harness.state()
    assert state["home_assistant"] == {"configured": True, "connected": False}
    assert harness.fake()["auths"] == 1
    assert "r" * 64 not in harness.service_log()
    await harness.stop()


async def test_mute(harness):
    url = await harness.home_assistant()
    harness.credentials(url)
    harness.settings(wake_word_enabled=True)
    await harness.start()
    await harness.until(lambda state: harness.stubs("pw-record"), what="the microphone to open")
    (record,) = harness.stubs("pw-record")
    code, out, _ = await harness.command("mute")
    assert (code, out.strip()) == (0, '{"muted": true}')
    for _ in range(100):
        if not alive(record["pid"]):
            break
        await asyncio.sleep(0.05)
    assert not alive(record["pid"])
    code, _, err = await harness.command("activate")
    assert code == 1 and err.startswith("unavailable:")
    assert len(harness.stubs("pw-record")) == 1
    await harness.stop()


async def test_lock_refusal(harness):
    from tests.component.test_lock import NAME, PATH, FakeScreenSaver

    bus = await MessageBus().connect()
    bus.export(PATH, FakeScreenSaver(active=True))
    await bus.request_name(NAME)
    try:
        url = await harness.home_assistant()
        harness.credentials(url)
        await harness.start()
        code, _, err = await harness.command("activate")
        assert code == 1 and err.startswith("locked:")
        await harness.stop()
    finally:
        bus.disconnect()


async def test_audio_is_sent_once(harness):
    # A recording in which every 4 bytes are their own position: any repeat would show.
    counter = harness.tmp / "counter.raw"
    counter.write_bytes(b"".join(struct.pack("<I", index) for index in range(16000 * 30 // 2)))
    url = await harness.home_assistant(vad_bytes=10**9, hold=True)
    harness.credentials(url)
    harness.settings(wake_word_enabled=True)  # one recording for the whole test
    harness.env["STUB_AUDIO"] = str(counter)
    harness.env["STUB_SPEED"] = "1"
    await harness.start()
    for step in ["activate", "activate", "activate", "cancel", "activate", "cancel", "activate"]:
        await harness.command(step)
    await asyncio.sleep(1)
    await harness.command("cancel")
    await harness.stop()
    fake = harness.fake()
    assert len(fake["runs"]) >= 2
    assert all(count <= 1 for count in fake["ended"].values())
    recording = counter.read_bytes()
    ranges = []
    for run in fake["runs"]:
        sent = harness.run_audio(run["id"])
        if sent:
            start = recording.find(sent)
            assert start >= 0, "a run's audio is not one contiguous piece of the recording"
            ranges.append((start, start + len(sent)))
    assert ranges, "no audio was sent"
    ranges.sort()
    assert all(end <= next_start for (_, end), (next_start, _) in itertools.pairwise(ranges)), (
        "a piece of audio was sent twice"
    )


def test_the_token_is_not_in_the_test_constants():
    assert len(TOKEN) > 32


async def test_a_second_service_is_refused(harness):
    url = await harness.home_assistant()
    harness.credentials(url)
    await harness.start()
    second = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "plasma_assist.cli", "voice", cwd=harness.tmp, env=harness.env,
        stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    _, err = await asyncio.wait_for(second.communicate(), 30)
    assert second.returncode == 1
    assert b"already owned" in err
    assert (await harness.state())["ready"]
    await harness.stop()


async def test_a_turn_that_fails_plays_the_paused_player_again(harness):
    """Sendspin reports Stopped once paused; the run fails; the turn ends after its error shows."""
    from tests.fake_mpris import serve

    url = await harness.home_assistant(error="stt-no-text-recognized")
    harness.credentials(url)
    music_bus, music = await serve("Sendspin.instance270", stopped_when_paused=True)
    try:
        await harness.start()
        code, _, _ = await harness.command("activate")
        assert code == 0
        await harness.until(lambda state: state["state"] == "error", what="the error")
        assert music.called == ["Pause"] and music.status == "Stopped"
        state = await harness.until(lambda state: state["state"] == "idle", what="idle")
        assert state["last_outcome"] == "error"
        for _ in range(50):
            if music.called == ["Pause", "Play"]:
                break
            await asyncio.sleep(0.1)
        assert music.called == ["Pause", "Play"]
        assert not (harness.tmp / "runtime" / "plasma-assist" / "paused.json").exists()
        assert await harness.stop() == 0
    finally:
        music_bus.disconnect()


async def test_a_player_that_closes_its_stream_gets_its_own_volume_back(harness):
    """Sendspin closes its stream once paused and opens a new one on Play; WirePlumber gives the new
    stream the volume the old one had last. Its own volume is back after the turn either way: its
    stream is not ducked (the bus knows its process), or the new stream is put back."""
    import os

    from tests.fake_mpris import serve

    def stream(node: int, volume: float) -> None:
        props = {
            "media.class": "Stream/Output/Audio",
            "node.name": "alsa_playback.python3.13",
            "application.name": "ALSA plug-in [python3.13]",
            "application.process.binary": "python3.13",
            "application.process.id": os.getpid(),
        }
        harness.pw(
            volumes={str(node): volume},
            nodes=[{"id": node, "props": props}],
            sources=["@DEFAULT_AUDIO_SOURCE@"],
        )

    def volumes() -> dict:
        return json.loads(harness.pw_state.read_text())["volumes"]

    stream(70, 0.2)
    url = await harness.home_assistant(error="stt-no-text-recognized")
    harness.credentials(url)
    music_bus, music = await serve("Sendspin.instance270", stopped_when_paused=True)
    remembered: list[float] = []

    def closed() -> None:
        remembered.append(volumes().get("70", 0.2))
        harness.pw(volumes={}, nodes=[], sources=["@DEFAULT_AUDIO_SOURCE@"])

    # Music Assistant stops the player, then the player closes its stream: a moment after Pause.
    music.on_pause = lambda: asyncio.get_running_loop().call_later(1.0, closed)
    music.on_play = lambda: stream(81, remembered[-1])
    try:
        await harness.start()
        assert (await harness.command("activate"))[0] == 0
        await harness.until(
            lambda state: state["state"] == "idle" and state["last_outcome"] == "error", what="the end"
        )
        for _ in range(100):
            if volumes() == {"81": 0.2}:
                break
            await asyncio.sleep(0.1)
        assert music.called == ["Pause", "Play"]
        assert volumes() == {"81": 0.2}
        assert await harness.stop() == 0
    finally:
        music_bus.disconnect()
