"""Event payloads as Home Assistant's assist_pipeline sends them (run.py, default_pipeline.py)."""

import pytest

from plasma_assist.core import events
from plasma_assist.core.events import (
    Failed,
    IntentDone,
    ResponseDelta,
    RunEnded,
    RunStarted,
    SpeechEnded,
    SpeechReady,
    SpeechStarted,
    Transcript,
    WakeWordDetected,
    interpret,
    message_for,
)


def test_run_start():
    data = {
        "pipeline": "01h",
        "language": "en",
        "conversation_id": "01JC",
        "runner_data": {"stt_binary_handler_id": 1, "timeout": 300},
        "tts_output": {"token": "t.mp3", "url": "/api/tts_proxy/t.mp3", "mime_type": "audio/mpeg"},
    }
    assert interpret("run-start", data) == RunStarted(1, "01JC")
    assert interpret("run-start", {"runner_data": {"stt_binary_handler_id": None}}) == RunStarted(None, None)
    assert interpret("run-start", {"runner_data": {"stt_binary_handler_id": 256}}).handler_id is None
    assert interpret("run-start", {"runner_data": {"stt_binary_handler_id": True}}).handler_id is None
    assert interpret("run-start", None) == RunStarted(None, None)


def test_wake_word_end():
    output = {"wake_word_id": "okay_nabu", "wake_word_phrase": "Okay Nabu", "timestamp": 1200}
    assert interpret("wake_word-end", {"wake_word_output": output}) == WakeWordDetected("Okay Nabu")
    assert interpret("wake_word-end", {"wake_word_output": {"wake_word_id": "x"}}) == WakeWordDetected("x")
    assert interpret("wake_word-end", {"wake_word_output": {}}) is None
    assert interpret("wake_word-end", {}) is None


def test_speech_to_text():
    assert interpret("stt-vad-end", {"timestamp": 1500}) == SpeechEnded()
    assert interpret("stt-end", {"stt_output": {"text": "turn on the lights"}}) == Transcript(
        "turn on the lights"
    )
    assert interpret("stt-end", {"stt_output": {"text": 5}}) == Transcript("")
    assert interpret("stt-end", {"stt_output": {"text": "x" * 5000}}).text == "x" * 4000


def test_intent_progress():
    assert interpret("intent-progress", {"chat_log_delta": {"role": "assistant"}}) is None
    assert interpret("intent-progress", {"chat_log_delta": {"content": "Turning"}}) == ResponseDelta(
        "Turning"
    )
    assert interpret(
        "intent-progress", {"chat_log_delta": {"role": "assistant", "content": "On"}}
    ) == ResponseDelta("On")
    assert interpret("intent-progress", {"chat_log_delta": {"role": "tool_result", "content": "{}"}}) is None
    assert interpret("intent-progress", {"tts_start_streaming": True}) is None


def test_intent_end():
    output = {
        "response": {
            "speech": {"plain": {"speech": "Turned on the lights", "extra_data": None}},
            "card": {},
            "language": "en",
            "response_type": "action_done",
            "data": {"targets": [], "success": [], "failed": []},
        },
        "conversation_id": "01JC",
        "continue_conversation": False,
    }
    assert interpret("intent-end", {"processed_locally": True, "intent_output": output}) == IntentDone(
        "Turned on the lights", True, "01JC", False
    )
    output["response"]["response_type"] = "query_answer"
    output["continue_conversation"] = True
    done = interpret("intent-end", {"intent_output": output})
    assert (done.action, done.continue_conversation) == (False, True)
    assert interpret("intent-end", {}) == IntentDone("", False, None, False)


@pytest.mark.parametrize("value", ["false", "true", 1, "yes", [True], None])
def test_only_true_itself_continues_the_conversation(value):
    """The microphone opens on it, so nothing that merely counts as true will do."""
    output = {"conversation_id": "01JC", "continue_conversation": value}
    done = interpret("intent-end", {"intent_output": output})
    assert done.continue_conversation is False


def test_intent_end_names_the_entities_the_answer_is_about():
    # HassGetWeather (homeassistant/components/weather/intent.py): one entity target, no forecast.
    weather = {"type": "entity", "name": "Home", "id": "weather.home"}
    area = {"type": "area", "name": "Kitchen", "id": "kitchen"}
    odd = [{"type": "entity", "id": "Weather Home"}, {"type": "entity", "id": 5}, "weather.x", None]
    output = {
        "response": {
            "speech": {"plain": {"speech": "It is 4 °C and cloudy"}},
            "response_type": "query_answer",
            "data": {"success": [area, weather, *odd], "failed": []},
        }
    }
    done = interpret("intent-end", {"intent_output": output})
    assert done.targets == ("weather.home",)
    many = [{"type": "entity", "id": f"light.l{n}"} for n in range(40)]
    output["response"]["data"]["success"] = many
    assert len(interpret("intent-end", {"intent_output": output}).targets) == 16
    output["response"]["data"] = {"code": "no_valid_targets"}
    assert interpret("intent-end", {"intent_output": output}).targets == ()


def test_tts_end_run_end_error_and_others():
    assert interpret("tts-end", {"tts_output": {"url": "/api/tts_proxy/abc.mp3"}}) == SpeechReady(
        "/api/tts_proxy/abc.mp3"
    )
    assert interpret("tts-end", {"tts_output": {"url": ""}}) is None
    assert interpret("run-end", None) == RunEnded()
    assert interpret("error", {"code": "stt-no-text-recognized", "message": "No text recognized"}) == Failed(
        "stt-no-text-recognized", "No text recognized"
    )
    assert interpret("error", {}) == Failed("unknown", "")
    assert interpret("stt-vad-start", {"timestamp": 120}) == SpeechStarted()
    for kind in ("stt-start", "intent-start", "tts-start", "wake_word-start", 5):
        assert interpret(kind, {}) is None


@pytest.mark.parametrize(
    ("code", "text"),
    [("stt-no-text-recognized", "I didn't catch that."), ("whatever", events.DEFAULT_MESSAGE)],
)
def test_messages(code, text):
    assert message_for(code) == text


def test_wake_word_rejected_is_ignored():
    rejected = {
        "wake_word_output": {"wake_word_phrase": "Okay Nabu", "wake_word_audio_ms": 900, "reason": "x"}
    }
    assert interpret("wake_word-rejected", rejected) is None
    assert message_for("duplicate_wake_up_detected") == ""
