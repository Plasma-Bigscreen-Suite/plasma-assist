"""The remote's assistant button against the real service program (see conftest.py): each request
goes over the private session bus from one connection that stays open, as the remote's program
does, and the fake Home Assistant program records what reached it."""

import asyncio
import json
import uuid
import wave

from dbus_next import Message
from dbus_next.aio import MessageBus

from tests.integration.conftest import AUDIO


def pcm(name: str) -> bytes:
    with wave.open(str(AUDIO / name), "rb") as wav:
        return wav.readframes(wav.getnframes())


class Remote:
    """One bus connection that sends Execute requests, as bigscreen-remote's dbus action does."""

    def __init__(self, bus: MessageBus) -> None:
        self.bus = bus

    @classmethod
    async def connect(cls) -> "Remote":
        return cls(await MessageBus().connect())

    async def execute(self, command: str, **arguments) -> dict:
        request = {"id": uuid.uuid4().hex, "command": command, **arguments}
        reply = await self.bus.call(
            Message(
                destination="org.bigscreen.Assist",
                path="/org/bigscreen/Assist",
                interface="org.bigscreen.Assist",
                member="Execute",
                signature="s",
                body=[json.dumps(request)],
            )
        )
        return json.loads(reply.body[0])

    def close(self) -> None:
        self.bus.disconnect()


async def test_hold_to_talk_keeps_the_first_word_and_sends_on_release(harness):
    # Home Assistant's VAD would end the audio after 0.25 s: a held turn asks it not to.
    url = await harness.home_assistant(vad_bytes=8000)
    harness.credentials(url)
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    harness.env["STUB_SPEED"] = "1"
    await harness.start()
    remote = await Remote.connect()
    try:
        assert (await remote.execute("prepare"))["result"] == {"prepared": True}  # button down
        await asyncio.sleep(0.6)  # the remote's hold time
        assert (await remote.execute("activate", source="remote", mode="hold"))["ok"]
        state = await harness.state()
        assert (state["state"], state["mode"]) in (("wake", "hold"), ("listening", "hold"))
        await asyncio.sleep(1.4)
        assert harness.fake()["ended"] == {}  # still held: nothing has ended the audio
        assert (await remote.execute("finish"))["result"] == {"finished": "sent"}  # button up
        seen = await harness.states_until_idle()
        assert "processing" in seen or "executing" in seen
    finally:
        remote.close()
    state = await harness.state()
    assert state["last_outcome"] == "done"
    fake = harness.fake()
    (run,) = fake["runs"]
    assert run["input"] == {"sample_rate": 16000, "no_vad": True}
    assert fake["ended"] == {str(run["id"]): 1}
    sent = harness.run_audio(run["id"])
    # About two seconds from the moment the button went down, from the start of the recording.
    assert 1.5 * 32000 <= len(sent) <= 3.0 * 32000
    assert pcm("command.wav").find(sent[:16000]) == 0
    assert await harness.stop() == 0


async def test_a_brush_of_the_button_sends_nothing(harness):
    url = await harness.home_assistant()
    harness.credentials(url)
    await harness.start()
    remote = await Remote.connect()
    try:
        await remote.execute("prepare")
        await remote.execute("activate", source="remote", mode="hold")
        assert (await remote.execute("finish"))["result"] == {"finished": "too_short"}
    finally:
        remote.close()
    state = await harness.until(lambda state: state["state"] == "idle", what="idle")
    assert state["last_outcome"] == "cancelled"
    await asyncio.sleep(0.5)
    assert harness.fake().get("runs", []) == []
    assert await harness.stop() == 0


async def test_the_holding_program_going_away_sends_what_was_heard(harness):
    url = await harness.home_assistant(vad_bytes=8000)
    harness.credentials(url)
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    harness.env["STUB_SPEED"] = "1"
    await harness.start()
    remote = await Remote.connect()
    await remote.execute("activate", source="remote", mode="hold")
    await asyncio.sleep(1.0)
    remote.close()  # the remote's program stopped while the button was down
    await harness.until(lambda state: state["last_outcome"] == "done", what="the answer")
    fake = harness.fake()
    (run,) = fake["runs"]
    assert fake["ended"] == {str(run["id"]): 1}
    assert await harness.stop() == 0


async def test_a_press_toggles(harness):
    # Home Assistant never hears the end of speech and never answers: only the presses end it.
    url = await harness.home_assistant(hold=True, vad_bytes=10**9)
    harness.credentials(url)
    await harness.start()
    remote = await Remote.connect()
    try:
        assert (await remote.execute("toggle", source="remote"))["result"] == {"action": "activate"}
        await harness.until(lambda state: state["state"] == "listening", what="a turn")
        # Pressed again while it listens: what was heard is sent.
        assert (await remote.execute("toggle", source="remote"))["result"] == {"action": "send"}
        await harness.until(lambda state: state["state"] == "processing", what="thinking")
        # And again while Home Assistant thinks: that turn stops and a new one listens at once,
        # from a microphone opened afresh.
        assert (await remote.execute("toggle", source="remote"))["result"] == {"action": "restart"}
        state = await harness.until(lambda state: state["state"] == "listening", what="a new turn")
        assert state["last_outcome"] == "cancelled"
        await harness.until(lambda state: len(harness.stubs("pw-record")) == 2, what="a new recording")
        assert len(harness.fake()["runs"]) == 2
        assert "conversation_id" not in harness.fake()["runs"][1]
        await remote.execute("cancel")
    finally:
        remote.close()
    await harness.until(lambda state: state["state"] == "idle", what="idle")
    assert await harness.stop() == 0


async def test_a_question_asked_back_is_answered_with_a_second_press(harness):
    url = await harness.home_assistant(vad_bytes=16000, continue_conversation=True, answer="Which room?")
    harness.credentials(url)
    harness.settings(follow_up="press")
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    await harness.start()
    remote = await Remote.connect()
    try:
        await remote.execute("prepare")
        assert (await remote.execute("toggle", source="remote"))["result"] == {"action": "activate"}
        state = await harness.until(lambda state: state["awaiting_reply"], what="the question asked back")
        assert (state["state"], state["conversation"]) == ("idle", True)
        # The microphone was closed after the first command, and only that once.
        assert len(harness.stubs("pw-record")) == 1
        await remote.execute("prepare")
        assert (await remote.execute("toggle", source="remote"))["result"] == {"action": "activate"}
        await harness.until(
            lambda state: len(harness.fake()["runs"]) == 2 and state["awaiting_reply"], what="the reply"
        )
    finally:
        remote.close()
    first, second = harness.fake()["runs"]
    assert "conversation_id" not in first
    assert second["conversation_id"] == f"01conversation{first['id']}"
    # A fresh microphone for the reply: a second recording, from the start of what it hears.
    assert len(harness.stubs("pw-record")) == 2
    assert harness.run_audio(second["id"])[:16000] == pcm("command.wav")[:16000]
    assert await harness.stop() == 0


async def test_a_question_asked_back_is_listened_for_once_from_a_fresh_microphone(harness):
    url = await harness.home_assistant(
        vad_bytes=16000, continue_conversation=True, ask_back_runs=1, answer="How long?"
    )
    harness.credentials(url)
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    await harness.start()
    remote = await Remote.connect()
    try:
        assert (await remote.execute("toggle", source="remote"))["result"] == {"action": "activate"}
        # No second press: the follow-up turn opens by itself once the question has been spoken.
        await harness.until(lambda state: len(harness.fake()["runs"]) == 2, what="the follow-up turn")
    finally:
        remote.close()
    state = await harness.until(
        lambda state: state["state"] == "idle" and harness.fake()["tts_fetches"] == 2, what="the end"
    )
    assert state["awaiting_reply"] is False
    first, second = harness.fake()["runs"]
    assert second["conversation_id"] == f"01conversation{first['id']}"
    # The first stream was closed before the second opened; the second answer asked nothing back,
    # so there is no third.
    assert len(harness.stubs("pw-record")) == 2
    assert harness.fake()["tts_fetches"] == 2
    assert harness.run_audio(second["id"])[:16000] == pcm("command.wav")[:16000]
    await asyncio.sleep(1.0)
    assert len(harness.fake()["runs"]) == 2 and len(harness.stubs("pw-record")) == 2
    assert await harness.stop() == 0


async def asked_back(harness) -> None:
    """A turn whose answer asks a question back, ending in the prompt."""
    url = await harness.home_assistant(vad_bytes=16000, continue_conversation=True, answer="Which room?")
    harness.credentials(url)
    harness.settings(follow_up="press")
    harness.env["STUB_AUDIO"] = str(AUDIO / "command.wav")
    await harness.start()
    code, _, _ = await harness.command("toggle")
    assert code == 0
    await harness.until(lambda state: state["awaiting_reply"], what="the question asked back")


async def test_music_stays_paused_while_a_question_waits_and_plays_when_it_is_dismissed(harness):
    from tests.fake_mpris import serve

    music_bus, music = await serve("Sendspin.integration")
    try:
        await asked_back(harness)
        await asyncio.sleep(0.5)
        assert music.called == ["Pause"]  # still paused while "Tap to answer" shows
        code, out, _ = await harness.command("cancel")
        assert (code, json.loads(out)) == (0, {"action": "dismissed"})
        for _ in range(50):
            if music.called == ["Pause", "Play"]:
                break
            await asyncio.sleep(0.1)
        assert music.called == ["Pause", "Play"]
        state = await harness.state()
        assert (state["awaiting_reply"], state["conversation"]) == (False, False)
        assert await harness.stop() == 0
    finally:
        music_bus.disconnect()


async def test_music_paused_for_a_waiting_question_plays_after_a_crash(harness):
    from tests.fake_mpris import serve

    music_bus, music = await serve("Sendspin.integration")
    try:
        await asked_back(harness)
        assert music.called == ["Pause"]
        harness.service.kill()  # dies while the question waits
        await harness.service.wait()
        await harness.start()
        for _ in range(50):
            if music.called == ["Pause", "Play"]:
                break
            await asyncio.sleep(0.1)
        assert music.called == ["Pause", "Play"]
        assert await harness.stop() == 0
    finally:
        music_bus.disconnect()
