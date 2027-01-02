"""What the settings window asks of the service: changes checked like the file and applied at once,
resets, the microphone test and opening the window."""

import pytest

from plasma_assist.core import settings as rules
from plasma_assist.core.protocol import Refusal
from plasma_assist.core.settings import Settings
from plasma_assist.service import MICROPHONE_TEST_HOLD
from tests.fakes import World, settle


def test_changed_checks_each_value_like_the_file():
    current = Settings()
    assert rules.changed(current, {"colors": ["#000000", "#ffffff"], "tts": False}) == Settings(
        colors=("#000000", "#ffffff"), tts=False
    )
    for bad, message in [
        ({}, "at least one"),
        ([], "at least one"),
        ({"nope": 1}, "nope: unknown setting"),
        ({"intensity": 2}, "intensity: must be a number from 0 to 1"),
        ({"tts": 1}, "tts: must be true or false"),
    ]:
        with pytest.raises(rules.Refused, match=message):
            rules.changed(current, bad)


def test_reset_puts_back_the_defaults():
    current = Settings(intensity=0.1, tts=False)
    assert rules.reset(current, ["intensity"]) == Settings(tts=False)
    with pytest.raises(rules.Refused, match="JSON list"):
        rules.reset(current, "intensity")
    with pytest.raises(rules.Refused, match="JSON list"):
        rules.reset(current, [1])
    with pytest.raises(rules.Refused, match="nope: unknown"):
        rules.reset(current, ["nope"])


async def test_configure_saves_and_applies_without_a_restart():
    w = World()
    await w.start()
    changes = w.publisher.changes
    result = await w.service.configure({"text_scale": 1.5, "colors": ["#111111", "#222222"]})
    assert result["text_scale"] == 1.5 and result["colors"] == ["#111111", "#222222"]
    assert w.store.saved[-1].text_scale == 1.5
    # The overlay is started again with the new look.
    assert w.overlay.appearance["text_scale"] == 1.5
    # get_state did not change, so StateChanged is not sent.
    assert w.publisher.changes == changes
    await w.service.configure({"pipeline": "p1"})
    assert w.publisher.changes == changes + 1


async def test_configure_refuses_bad_values_and_changes_nothing():
    w = World()
    await w.start()
    for values, message in [
        ({"overscan": 0.5}, "overscan: must be"),
        ({"muted": True}, "set_muted"),
        ("text", "at least one"),
    ]:
        with pytest.raises(Refusal, match=message) as refused:
            await w.service.configure(values)
        assert refused.value.code == "invalid_request"
    assert w.store.saved == []


async def test_reset_all_keeps_the_microphone_muted():
    w = World(Settings(muted=True, intensity=0.2, wake_word_enabled=True))
    await w.start()
    result = await w.service.reset_settings([])
    assert result == {**Settings().to_mapping(), "muted": True}
    with pytest.raises(Refusal, match="set_muted"):
        await w.service.reset_settings(["muted"])
    with pytest.raises(Refusal, match="unknown"):
        await w.service.reset_settings(["nope"])


async def test_turning_the_local_wake_word_on_needs_the_detector():
    w = World(detector=False)
    await w.start()
    with pytest.raises(Refusal) as refused:
        await w.service.configure({"wake_word_enabled": True})
    assert refused.value.code == "unsupported"
    # Choosing another model while it is off needs nothing.
    await w.service.configure({"wake_word_model": "alexa"})


async def test_home_assistant_wake_word_is_tried_again_after_a_change():
    w = World()
    await w.start()
    w.service._ha_wake_unsupported = True
    await w.service.configure({"wake_word_enabled": True, "wake_word_mode": "home_assistant"})
    assert w.service._ha_wake_unsupported is False
    await settle()
    assert w.ha.requests[-1]["start"] == "wake_word"
    # A new pipeline: the wake run starts again with it.
    first = w.ha.runs[-1]
    await w.service.configure({"pipeline": "p1"})
    await settle()
    assert first.cancelled
    assert w.ha.requests[-1]["pipeline"] == "p1"


async def test_preroll_and_microphone_apply_at_once():
    w = World(Settings(wake_word_enabled=True))
    await w.start()
    assert w.capture.running and w.capture.starts == 1
    await w.service.configure({"preroll_ms": 500})
    assert w.service._ring.capacity == 16000
    await w.service.configure({"microphone": "usb-mic"})
    assert w.capture.target == "usb-mic"
    await settle()
    assert w.capture.running and w.capture.starts == 2
    # A turn that records from the old microphone ends.
    await w.execute("activate")
    assert w.state == "wake"
    w.microphone = False
    await w.service.configure({"microphone": None})
    assert w.state == "idle"
    assert w.service.get_state()["microphone"]["available"] is False


async def test_microphone_change_waits_for_a_start_in_progress():
    w = World(Settings(wake_word_enabled=True))
    w.service.started = True
    w.service._reconcile()  # starts the capture in a task, not yet done
    assert w.service._capturing is not None
    World.started.append(w)
    await w.service.configure({"microphone": "usb-mic"})
    await settle()
    # The start in progress finished, was stopped, and the microphone opened again from usb-mic.
    assert w.capture.running and w.capture.starts == 2 and w.capture.target == "usb-mic"


async def test_the_microphone_test_opens_the_microphone_and_sends_the_level():
    w = World()
    await w.start()
    assert not w.capture.running
    assert w.service.test_microphone(True) == {"testing": True}
    await settle()
    assert w.capture.running
    w.capture.emit(b"\x00\x40" * 320)
    await settle()
    assert w.publisher.levels and w.publisher.levels[-1][1] > 0
    # Nothing goes to Home Assistant.
    assert w.ha.requests == []
    # Held: asked again within the hold, it keeps going.
    await w.clock.advance(MICROPHONE_TEST_HOLD - 0.5)
    w.service.test_microphone(True)
    await w.clock.advance(MICROPHONE_TEST_HOLD - 0.5)
    assert w.service.testing
    # Let go of: it ends by itself.
    await w.clock.advance(1.0)
    assert not w.service.testing and not w.capture.running


async def test_the_microphone_test_ends_when_asked_and_on_lock():
    w = World()
    await w.start()
    w.service.test_microphone(True)
    assert w.service.test_microphone(False) == {"testing": False}
    await settle()
    assert not w.capture.running
    w.service.test_microphone(True)
    await w.lock.set(True)
    await settle()
    assert not w.service.testing and not w.capture.running


@pytest.mark.parametrize(
    ("settings", "microphone", "locked", "code"),
    [
        (Settings(muted=True), True, False, "unavailable"),
        (Settings(), False, False, "unavailable"),
        (Settings(), True, True, "locked"),
    ],
)
async def test_the_microphone_test_is_refused(settings, microphone, locked, code):
    w = World(settings, microphone=microphone)
    w.lock.locked = locked
    await w.start()
    with pytest.raises(Refusal) as refused:
        w.service.test_microphone(True)
    assert refused.value.code == code


async def test_the_test_stops_with_the_service():
    w = World()
    await w.start()
    w.service.test_microphone(True)
    await w.service.stop()
    World.started.remove(w)
    assert w.window.closes == 1


async def test_open_settings_once_then_raise():
    w = World()
    await w.start()
    await w.service.open_settings()
    await w.service.open_settings()
    assert (w.window.opens, w.window.raises) == (1, 1)
    # The lock closes it, and it does not open while locked.
    await w.lock.set(True)
    assert w.window.closes == 1 and not w.window.running
    with pytest.raises(Refusal) as refused:
        await w.service.open_settings()
    assert refused.value.code == "locked"


async def test_open_settings_without_the_window_installed():
    w = World()
    await w.start()
    w.window.missing = True
    with pytest.raises(Refusal, match="cannot be started") as refused:
        await w.service.open_settings()
    assert refused.value.code == "unavailable"


async def test_open_settings_says_why_the_window_does_not_fit_this_system():
    w = World()
    await w.start()

    async def refuses():
        raise OSError("it is for aarch64 and this system runs x86_64")

    w.window.open = refuses
    with pytest.raises(Refusal, match="runs x86_64"):
        await w.service.open_settings()
