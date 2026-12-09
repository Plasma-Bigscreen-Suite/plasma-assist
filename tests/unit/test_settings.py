import pytest

from plasma_assist.core.settings import DEFAULT_COLORS, RULES, Settings, from_mapping


def test_defaults_without_a_file():
    settings = from_mapping({})
    assert settings == Settings()
    assert settings.problems == ()
    assert settings.colors == DEFAULT_COLORS
    assert settings.preroll_ms == 1500
    assert settings.wake_word_enabled is False
    assert settings.wake_word == {"enabled": False, "mode": "off", "phrases": []}


def test_every_setting_has_a_rule_and_round_trips():
    mapping = Settings().to_mapping()
    assert set(mapping) == set(RULES)
    assert mapping["colors"] == list(DEFAULT_COLORS)
    assert from_mapping(mapping) == Settings()


def test_good_values_are_taken():
    settings = from_mapping(
        {
            "colors": ["#000000", "#FFFFFF"],
            "intensity": 0,
            "motion": "reduced",
            "pipeline": "Kitchen",
            "microphone": None,
            "preroll_ms": 2000,
            "wake_word_enabled": True,
            "wake_word_model": "hey_jarvis",
        }
    )
    assert settings.problems == ()
    assert settings.colors == ("#000000", "#FFFFFF")
    assert settings.intensity == 0
    assert settings.pipeline == "Kitchen"
    assert settings.wake_word == {"enabled": True, "mode": "local", "phrases": ["Hey Jarvis"]}


def test_bad_values_become_defaults_and_are_reported():
    settings = from_mapping(
        {
            "colors": ["#12345"],
            "intensity": True,
            "text_scale": 3,
            "motion": "fast",
            "pipeline": "",
            "preroll_ms": 1500.0,
            "tts": "yes",
            "surprise": 1,
            1: 2,
        }
    )
    assert settings == Settings()
    assert len(settings.problems) == 9
    assert "surprise: unknown setting, ignored" in settings.problems
    assert "1: unknown setting, ignored" in settings.problems
    assert any(problem.startswith("colors: must be a list of 2 to 6") for problem in settings.problems)
    assert "preroll_ms: must be a whole number from 200 to 5000; using the default" in settings.problems
    assert "pipeline: must be text of 1 to 128 characters, or null; using the default" in settings.problems


def test_not_an_object():
    settings = from_mapping([1, 2])
    assert settings == Settings()
    assert settings.problems == ("the settings are not a JSON object; using the defaults",)


def test_with_wake_word_and_appearance():
    settings = Settings().with_wake_word(True, "home_assistant")
    assert settings.wake_word["mode"] == "home_assistant"
    assert settings.with_wake_word(False, None).wake_word_mode == "home_assistant"
    assert Settings().appearance() == {
        "colors": list(DEFAULT_COLORS),
        "intensity": 0.8,
        "text_scale": 1.0,
        "motion": "full",
        "overscan": 0.05,
    }


def test_the_first_release_file_still_loads():
    """Settings files outlive releases: never rename a key, only add new ones with defaults."""
    import json
    from pathlib import Path

    frozen = Path(__file__).parent.parent / "fixtures" / "settings-0.1.0.json"
    loaded = from_mapping(json.loads(frozen.read_text()))
    assert loaded.problems == ()
    assert loaded == Settings()


def test_pausing_what_plays_is_on_by_default_and_takes_only_true_or_false():
    from plasma_assist.core.settings import Refused, changed

    assert Settings().pause_playback is True
    assert from_mapping({"pause_playback": False}).pause_playback is False
    settings = from_mapping({"pause_playback": "no"})
    assert settings.pause_playback is True
    assert settings.problems == ("pause_playback: must be true or false; using the default",)
    assert changed(Settings(), {"pause_playback": False}).pause_playback is False
    with pytest.raises(Refused, match=r"^pause_playback: must be true or false$"):
        changed(Settings(), {"pause_playback": 0})


def test_a_question_asked_back_is_listened_for_by_default():
    assert (Settings().follow_up, Settings().reply_window) == ("auto", 30.0)
    # A file an earlier release wrote keeps its meaning.
    settings = from_mapping({"follow_up": "press", "reply_window": 120})
    assert (settings.follow_up, settings.reply_window, settings.problems) == ("press", 120, ())
    settings = from_mapping({"follow_up": "never", "reply_window": 4})
    assert (settings.follow_up, settings.reply_window) == ("auto", 30.0)
    assert settings.problems == (
        "follow_up: must be one of: press, auto; using the default",
        "reply_window: must be a number from 5 to 300; using the default",
    )
