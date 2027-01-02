"""Every setting of the settings file has a row in the settings window (overlay/src/core/
settingsmodel.cpp), so all of them can be changed with the remote; the window's numbers have the
file's limits and its choices the file's values."""

import re
from pathlib import Path

from plasma_assist.core import settings

SOURCE = (Path(__file__).parents[2] / "overlay" / "src" / "core" / "settingsmodel.cpp").read_text()
ROWS = re.findall(r'\{\d, "([a-z_]+)", "[^"]+", "([a-z]+)",', SOURCE)
NUMBER = re.compile(r'\{"([a-z_]+)", ([\d.]+), ([\d.]+), [\d.]+, (?:true|false), Unit::')
NUMBERS = {key: (float(low), float(high)) for key, low, high in NUMBER.findall(SOURCE)}
# One row for the two wake word settings: off, on this TV, or Home Assistant.
JOINED = {"wake_word": ("wake_word_enabled", "wake_word_mode")}


def test_every_setting_has_a_row():
    keys = set()
    for key, _ in ROWS:
        keys.update(JOINED.get(key, (key,)))
    assert set(settings.RULES) <= keys


def test_numbers_have_the_files_limits():
    numbers = [key for key, kind in ROWS if kind == "number"]
    assert numbers
    for key in numbers:
        low, high = NUMBERS[key]
        check, _ = settings.RULES[key]
        whole = key.endswith("_ms")
        as_value = int if whole else float
        assert check(as_value(low)) and check(as_value(high)), key
        assert not check(as_value(low) - 1) and not check(as_value(high) + 1), key


def test_choices_are_the_files_values():
    for name in settings.WAKE_WORD_MODELS:
        assert f'u"{name}"_s' in SOURCE
    for name in settings.MOTION:
        assert f'u"{name}"_s' in SOURCE
    for name in settings.WAKE_WORD_MODES:
        assert f'u"{name}"_s' in SOURCE
    for name in settings.FOLLOW_UP:
        assert f'u"{name}"_s' in SOURCE


def test_every_reason_an_update_is_not_installed_has_its_words():
    """The same kinds in the updater, the window and docs/settings.md, with the same words in the last two."""
    root = Path(__file__).parents[2]
    updater = (root / "src" / "plasma_assist" / "update.py").read_text()
    listed = updater.split('"problem": None, or the newer release', 1)[1].split('"""', 1)[0]
    kinds = set(re.findall(r'"([a-z-]+)" \(|"(download)"', listed))
    words = dict(re.findall(r'\{u"([a-z-]+)"_s, u"(it[^"]+|what[^"]+|the[^"]+)"_s\}', SOURCE))
    table = (root / "docs" / "settings.md").read_text().split('was not installed: …" |', 1)[1]
    documented = {kind: text for text, kind in re.findall(r"\| ([^|]+) \| `([a-z-]+)` \|", table[:900])}
    assert words == documented
    assert {one or other for one, other in kinds} == set(words)
